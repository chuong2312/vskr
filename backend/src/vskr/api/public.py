"""Route cho app người học (PWA), khách, đăng nhập người học và phần đăng nhập admin tối giản.

Quyền của từng route nằm ở dependency: ``optional_learner_or_admin`` (ai cũng gọi được, khách chỉ
thấy phần dùng chung), ``require_learner_or_guest`` (người học hoặc khách, không phải admin),
``require_user`` (người học đã đăng nhập). Bảng quyền đầy đủ: ``docs/ACCESS_MATRIX.md``.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from ..access import accounts, audit, auth
from ..access.visibility import owned_by, owner_of
from ..config import ROOT, data_dir, load_config, role_limit
from ..util import is_youtube_host, read_json, write_json
from . import handlers
from .limits import check_ask_rate, check_feedback_rate, enter_ask_slot, leave_ask_slot, rollback_ask_rate
from ..pipeline.url_safety import UnsafeUrlError, validate_learner_ingest_url

router = APIRouter()


class PublicAskRequest(BaseModel):
    """Câu hỏi từ app người học: nội dung, cuộc trò chuyện (nếu có) và phạm vi nguồn."""
    question: str
    conversation_id: str | None = Field(default=None, max_length=64)
    source_id: str | None = Field(default=None, max_length=256)
    source_type: str = Field(default="library", max_length=16)
    scope_type: str | None = Field(default=None, max_length=16)
    project_id: str | None = Field(default=None, max_length=64)
    time_from: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    time_to: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    intent: Literal["overview"] | None = None  # nút "Tóm tắt video"; giá trị khác bị từ chối (422)


class CreateConversationRequest(BaseModel):
    """Dữ liệu tạo cuộc trò chuyện mới."""
    title: str = Field(default="Cuộc trò chuyện mới", max_length=72)
    source_id: str | None = Field(default=None, max_length=256)
    source_type: str = Field(default="library", max_length=16)
    scope_type: str | None = Field(default=None, max_length=16)
    project_id: str | None = Field(default=None, max_length=64)


class FeedbackRequest(BaseModel):
    """Đánh giá một câu trả lời: 1 là 👍, -1 là 👎, 0 là bỏ chọn."""
    turn_id: str = Field(min_length=1, max_length=64)
    rating: Literal[-1, 0, 1]


class RenameConversationRequest(BaseModel):
    """Tên mới của cuộc trò chuyện (1–72 ký tự)."""
    title: str = Field(min_length=1, max_length=72)


class VisibilityPayload(BaseModel):
    """Trạng thái quyền xem muốn đặt cho một học liệu."""
    visibility: str


class CreateProjectRequest(BaseModel):
    """Tên project mới (1–120 ký tự)."""
    name: str = Field(min_length=1, max_length=120)


class LoginRequest(BaseModel):
    """Thông tin đăng nhập hoặc đăng ký: tên đăng nhập hoặc email, và mật khẩu."""
    username: str | None = Field(default=None, min_length=1, max_length=256)
    email: str | None = Field(default=None, min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=1024)

    @property
    def identifier(self):
        """Tên đăng nhập hoặc email đã chuẩn hoá (bỏ khoảng trắng, viết thường)."""
        return (self.email or self.username or "").strip().lower()


def _form_upload(form, name: str, *, required: bool = False):
    item = form.get(name)
    if item is None:
        if required:
            raise HTTPException(422, "Hãy chọn một tệp để tải lên.")
        return None
    if not hasattr(item, "read") or not hasattr(item, "filename"):
        raise HTTPException(400, "Trường tải lên cần là một tệp.")
    return item


def _file_response(root: Path, relative_path: str, not_found: str):
    base = root.resolve()
    path = (base / relative_path).resolve()
    if not path.is_relative_to(base) or not path.is_file():
        raise HTTPException(404, not_found)
    return FileResponse(path)


def _safe_source_link(source: dict) -> str | None:
    if source.get("source_type") == "document" and source.get("document_id") and source.get("section"):
        return f"/api/documents/{quote(str(source['document_id']), safe='')}/sections/{int(source['section'])}"
    link = source.get("link") or ""
    video_id = str(source.get("video_id") or "")
    start = max(0, int(source.get("start") or 0))
    if link.startswith("/api/videos/") and video_id:
        return f"/api/videos/{quote(video_id, safe='')}/file#t={start}"
    try:
        parsed = urlsplit(link)
        host = (parsed.hostname or "").lower()
    except ValueError:
        return None
    youtube_id = str(source.get("youtube_id") or video_id)
    if video_id and is_youtube_host(host):
        if host == "youtu.be" and not source.get("youtube_id"):
            youtube_id = parsed.path.strip("/").split("/")[0]
        elif not source.get("youtube_id"):
            youtube_id = video_id
        return f"https://www.youtube.com/watch?v={quote(youtube_id, safe='')}&t={start}s"
    return handlers.library._safe_source_url(link)


def _rate_limit_new_guest_identity(request: Request, user: dict, *, guest_write: bool = False) -> None:
    if user.get("guest") and (guest_write or getattr(request.state, "new_guest_token", None)):
        accounts.check_guest_identity_rate(auth.client_ip(request))


@router.get("/")
def user_home():
    """Trang app người học."""
    return FileResponse(ROOT / "web" / "user" / "index.html", headers={"Cache-Control": "no-cache"})


@router.get("/login")
def user_login_page():
    """Trang đăng nhập người học (không cho máy tìm kiếm lập chỉ mục)."""
    return FileResponse(
        ROOT / "web" / "user" / "login.html",
        headers={"X-Robots-Tag": "noindex, nofollow", "Cache-Control": "no-store"},
    )


@router.get("/register")
def user_register_page():
    """Trang đăng ký người học (dùng chung file với trang đăng nhập)."""
    return FileResponse(
        ROOT / "web" / "user" / "login.html",
        headers={"X-Robots-Tag": "noindex, nofollow", "Cache-Control": "no-store"},
    )


@router.get("/favicon.ico", include_in_schema=False)
def favicon():
    """Biểu tượng của trang."""
    return FileResponse(
        ROOT / "web" / "user" / "icons" / "icon.svg",
        media_type="image/svg+xml",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get("/api/user/auth/config")
def user_auth_config():
    """Cấu hình đăng nhập cho giao diện; hiện luôn cho phép tự đăng ký."""
    return {"registration_enabled": True}


@router.post("/api/user/auth/register")
@router.post("/api/user/register")
def user_register(payload: LoginRequest, request: Request):
    """Đăng ký tài khoản người học rồi đăng nhập luôn; kiểm tra cùng origin và giới hạn theo IP."""
    if not auth._secure_cookie_request(request) or not auth._same_origin(request):
        raise HTTPException(403, "Yêu cầu đăng ký không hợp lệ.")
    ip = auth.client_ip(request)
    accounts.check_registration_rate(ip)
    identifier = payload.identifier
    retry = auth.login_retry_after(ip, identifier, scope="learner")
    if retry:
        raise HTTPException(429, "Thử lại đăng ký sau.", headers={"Retry-After": str(retry)})
    user = accounts.register(identifier, payload.password)
    auth._clear_login_failures(ip, identifier, scope="learner")
    token, session = accounts.create_session(identifier, payload.password)
    response = JSONResponse({"user": {"user_id": user["user_id"], "username": user["username"]}, "csrf_token": session["csrf_token"]})
    accounts.set_cookie(response, token)
    return response


@router.post("/api/user/auth/login")
@router.post("/api/user/login")
def user_login(payload: LoginRequest, request: Request):
    """Đăng nhập người học; sai nhiều lần thì bị khoá tạm theo IP và theo tài khoản."""
    if not auth._secure_cookie_request(request) or not auth._same_origin(request):
        raise HTTPException(403, "Yêu cầu đăng nhập không hợp lệ.")
    ip = auth.client_ip(request)
    identifier = payload.identifier
    retry = auth.login_retry_after(ip, identifier, scope="learner")
    if retry:
        raise HTTPException(429, "Sai tên đăng nhập hoặc mật khẩu.", headers={"Retry-After": str(retry)})
    try:
        token, session = accounts.create_session(identifier, payload.password)
    except HTTPException as exc:
        if exc.status_code == 401:
            auth._record_login_failure(ip, identifier, scope="learner")
        raise
    auth._clear_login_failures(ip, identifier, scope="learner")
    response = JSONResponse({"user": {"user_id": session["user_id"], "username": session["username"]}, "csrf_token": session["csrf_token"]})
    accounts.set_cookie(response, token)
    return response


@router.post("/api/user/auth/logout")
@router.post("/api/user/logout")
def user_logout(request: Request, user=Depends(accounts.require_user)):
    """Đăng xuất người học: xoá phiên và cookie."""
    accounts.revoke_session(request.cookies.get(accounts.COOKIE_NAME))
    response = JSONResponse({"ok": True})
    accounts.clear_cookie(response)
    return response


def _display_limits(role):
    """Hạn mức hiển thị trên giao diện cho ``role`` ("guest" hoặc "user"), khớp giá trị server đang thực thi."""
    cfg = load_config()
    role_limits = cfg["limits"][role]
    return {
        "max_upload_mb": role_limit(role_limits, cfg["ingest"], "max_upload_bytes") // (1024 * 1024),
        "max_duration_min": role_limit(role_limits, cfg["ingest"], "max_duration_s") // 60,
        "max_active_jobs": int(role_limits["max_active_jobs"]),
        "max_question_chars": int(handlers.ask.MAX_QUESTION_CHARS),
    }


def _ui_features():
    """Cờ tính năng cho giao diện người học (ẩn nút khi cờ phía máy chủ đang tắt)."""
    cfg = load_config()
    return {
        "overview_route": bool(cfg.get("retrieval", {}).get("overview_route", False)),
    }


@router.get("/api/user/auth/me")
def user_me(user=Depends(accounts.require_user)):
    """Thông tin người học đang đăng nhập, token CSRF, hạn mức và cờ tính năng hiển thị trên giao diện."""
    return {"user": {"id": user["user_id"], "email": user["username"],
                     "display_name": user["username"]},
            "user_id": user["user_id"], "username": user["username"],
            "csrf_token": user["csrf_token"],
            "limits": _display_limits("user"),
            "features": _ui_features()}


@router.get("/api/user/me")
def user_me_contract(request: Request):
    """Như ``user_me`` nhưng không bắt đăng nhập: khách nhận ``user: null``, hạn mức của khách và cờ tính năng."""
    token = request.cookies.get(accounts.COOKIE_NAME)
    user = accounts.get_session(token)
    if not user:
        return {"user": None, "csrf_token": None, "limits": _display_limits("guest"), "features": _ui_features()}
    return user_me(user)


@router.get("/user/assets/{asset_path:path}")
def user_asset(asset_path: str):
    """File tĩnh của app người học (``web/user``)."""
    response = _file_response(ROOT / "web" / "user", asset_path, "Không tìm thấy tài nguyên.")
    response.headers["Cache-Control"] = "no-cache"
    return response


@router.get("/shared/{asset_path:path}")
def shared_asset(asset_path: str):
    """File tĩnh dùng chung (``web/shared``)."""
    return _file_response(ROOT / "web" / "shared", asset_path, "Không tìm thấy tài nguyên.")


@router.get("/manifest.webmanifest")
def user_manifest():
    """Manifest PWA của app người học."""
    path = ROOT / "web" / "user" / "manifest.webmanifest"
    if not path.is_file():
        raise HTTPException(404, "Không tìm thấy tài nguyên.")
    return FileResponse(path, media_type="application/manifest+json")


@router.get("/sw.js")
def user_service_worker():
    """Service worker của app người học (chỉ cache file tĩnh, không cache API)."""
    path = ROOT / "web" / "user" / "sw.js"
    if not path.is_file():
        raise HTTPException(404, "Không tìm thấy tài nguyên.")
    return FileResponse(path, media_type="application/javascript", headers={
        "Service-Worker-Allowed": "/",
        "Cache-Control": "no-cache",
    })


@router.get("/admin/login")
def admin_login_page():
    """Trang đăng nhập admin."""
    return FileResponse(ROOT / "web" / "admin" / "login.html", headers={"X-Robots-Tag": "noindex, nofollow"})


@router.get("/admin/login/assets/{asset_path:path}")
def admin_login_asset(asset_path: str):
    """File tĩnh của trang đăng nhập admin."""
    return _file_response(ROOT / "web" / "admin" / "login-assets", asset_path, "Không tìm thấy tài nguyên.")


@router.get("/api/videos")
def public_videos(user=Depends(accounts.optional_learner_or_admin)):
    """Danh sách video người gọi được xem; khách chỉ thấy phần dùng chung."""
    return handlers.library.public_videos(owner_id=user.get("owner") or user.get("user_id"),
                                  shared_only=bool(user.get("guest")), admin=bool(user.get("admin")))


@router.get("/api/projects")
def list_projects(request: Request, user=Depends(accounts.require_learner_or_guest)):
    """Các project của người học/khách; khách mới được cấp cookie."""
    _rate_limit_new_guest_identity(request, user)
    owner_id = user.get("owner") or user.get("user_id")
    result = accounts.list_projects(owner_id)
    response = JSONResponse(result)
    if user.get("guest_token"):
        accounts.set_guest_cookie(response, user["guest_token"])
    return response


@router.post("/api/projects")
def create_project(payload: CreateProjectRequest, request: Request,
                   user=Depends(accounts.require_learner_or_guest)):
    """Tạo project mới cho người học/khách."""
    _rate_limit_new_guest_identity(request, user, guest_write=True)
    response = JSONResponse(accounts.create_project(user.get("owner") or user.get("user_id"), payload.name))
    if user.get("guest_token"):
        accounts.set_guest_cookie(response, user["guest_token"])
    return response


@router.get("/api/catalog")
def public_catalog(scope: str | None = Query(default=None),
                   project_id: str | None = Query(default=None, max_length=64),
                   user=Depends(accounts.optional_learner_or_admin)):
    """Thư viện video và tài liệu người gọi được xem; ``scope=mine`` chỉ lấy nội dung của mình, ``project_id`` lọc theo project."""
    owner_id = user.get("owner") or user.get("user_id")
    if project_id:
        accounts.get_project(owner_id, project_id)
    if scope == "mine":
        if not user.get("user_id"):
            return {"videos": [], "documents": []}
        return handlers.library.public_catalog(owner_id=user["user_id"], owned_only=True, project_id=project_id)
    if scope == "public":
        return handlers.library.public_catalog(owner_id=owner_id, shared_only=True, project_id=project_id)
    if scope is not None:
        raise HTTPException(422, "Phạm vi thư viện không hợp lệ.")
    return handlers.library.public_catalog(owner_id=owner_id, shared_only=bool(user.get("guest")),
                                   project_id=project_id, admin=bool(user.get("admin")))


@router.post("/api/ingest", status_code=202)
async def public_ingest(request: Request, user=Depends(accounts.require_learner_or_guest)):
    """Nạp video từ URL hoặc file tải lên vào một project (người học/khách); trả 202 kèm ``job_id``.

    Khách chỉ được nạp URL khi đã bật ``ingest.guest_url_ingest_enabled`` và xác nhận firewall. Người học nạp URL
    cũng cần xác nhận firewall (OWASP SSRF: phòng thủ cả lớp ứng dụng lẫn lớp mạng; đăng ký tài khoản đang mở nên
    người học không đáng tin hơn khách), trừ khi chủ dự án bật ``ingest.learner_url_ingest_without_firewall``
    (chấp nhận rủi ro, SECURITY-REVIEW #7). Upload file không bị cổng này chặn.
    """
    _rate_limit_new_guest_identity(request, user, guest_write=True)
    owner_id = user.get("owner") or user.get("user_id")
    async with request.form(max_files=1, max_fields=2, max_part_size=64 * 1024) as form:
        project = accounts.get_project(owner_id, form.get("project_id"))
        file = _form_upload(form, "file")
        url = form.get("url")
        if url is not None and not isinstance(url, str):
            raise HTTPException(400, "Trường URL không hợp lệ.")
        if url:
            cfg = load_config()
            if user.get("guest") and (
                not cfg.get("ingest", {}).get("guest_url_ingest_enabled", False)
                or not auth.egress_firewall_confirmed()
            ):
                raise HTTPException(
                    403,
                    "Khách chưa được phép ingest URL; cần bật guest_url_ingest_enabled "
                    "và xác nhận egress firewall trước.",
                )
            if (
                not user.get("guest")
                and not auth.egress_firewall_confirmed()
                and not cfg.get("ingest", {}).get("learner_url_ingest_without_firewall", False)
            ):
                raise HTTPException(
                    403,
                    "Máy chủ chưa bật tường lửa chặn kết nối ra mạng nội bộ nên tạm chưa nhận link video. "
                    "Bạn hãy tải tệp video lên thay thế. Quản trị viên cần bật tường lửa egress "
                    "(scripts/ops/egress-firewall.sh, kiểm bằng vskr doctor --egress) để mở lại tính năng này.",
                )
            try:
                url = validate_learner_ingest_url(
                    url, allowed_domains=cfg.get("ingest", {}).get("allowed_domains")
                )
            except UnsafeUrlError as exc:
                raise HTTPException(400, str(exc)) from exc
        result = await handlers.jobs.start_ingest(url=url, file=file,
                                             owner_id=owner_id, project_id=project["project_id"])
    audit.write_event("ingest.start", target_id=result.get("job_id"), kind="upload" if file else "url")
    response = JSONResponse(result, status_code=202)
    if user.get("guest_token"):
        accounts.set_guest_cookie(response, user["guest_token"])
    return response


@router.post("/api/documents", status_code=202)
async def public_upload_document(request: Request, user=Depends(accounts.require_learner_or_guest)):
    """Tải tài liệu lên một project (người học/khách); trả 202 kèm ``job_id``."""
    _rate_limit_new_guest_identity(request, user, guest_write=True)
    owner_id = user.get("owner") or user.get("user_id")
    async with request.form(max_files=1, max_fields=2, max_part_size=64 * 1024) as form:
        project = accounts.get_project(owner_id, form.get("project_id"))
        file = _form_upload(form, "file", required=True)
        result = await handlers.jobs.upload_document(file=file,
                                                owner_id=owner_id, project_id=project["project_id"])
    audit.write_event("document.upload", target_id=result.get("job_id"), kind="document")
    response = JSONResponse(result, status_code=202)
    if user.get("guest_token"):
        accounts.set_guest_cookie(response, user["guest_token"])
    return response


@router.get("/api/jobs/{job_id}")
def public_job_status(job_id: str, user=Depends(accounts.optional_learner_or_admin)):
    """Trạng thái tác vụ; ngoài chủ sở hữu và admin, người khác nhận 404."""
    job = handlers.jobs.get_job(job_id)
    owner_id = user.get("owner") or user.get("user_id")
    if not user.get("admin") and job.get("owner_id") != owner_id:
        raise HTTPException(404, "Không tìm thấy tác vụ.")
    if user.get("admin"):
        return job
    return {key: job[key] for key in ("job_id", "status", "phase", "message", "title") if key in job}


@router.get("/api/documents/{document_id}/sections/{section}")
def public_document_section(document_id: str, section: int, user=Depends(accounts.optional_learner_or_admin)):
    """Nội dung một mục tài liệu, nếu người gọi được phép xem."""
    owner_id = user.get("user_id")
    shared_only = user.get("guest", False)
    admin = bool(user.get("admin"))
    if not handlers.library.indexed_and_visible("document", document_id, owner_id=owner_id, shared_only=shared_only,
                                                admin=admin):
        raise HTTPException(404, "Không tìm thấy mục tài liệu.")
    return handlers.library.document_section(document_id, section, owner_id=owner_id, shared_only=shared_only,
                                             admin=admin)


@router.get("/api/videos/{video_id}/file")
def public_video_file(video_id: str, user=Depends(accounts.optional_learner_or_admin)):
    """Phát file video đã tải lên, nếu người gọi được phép xem."""
    owner_id = user.get("user_id")
    shared_only = user.get("guest", False)
    admin = bool(user.get("admin"))
    if not handlers.library.indexed_and_visible("video", video_id, owner_id=owner_id, shared_only=shared_only,
                                                admin=admin):
        raise HTTPException(404, "Không tìm thấy video.")
    return handlers.library.uploaded_video_file(video_id, owner_id=owner_id, shared_only=shared_only, admin=admin)


@router.get("/api/videos/{video_id}/outline")
def public_video_outline(video_id: str, user=Depends(accounts.optional_learner_or_admin)):
    """Chương, lời giảng và chữ trên màn hình của một video (tab ở khung video), nếu người gọi được phép xem."""
    owner_id = user.get("user_id")
    shared_only = user.get("guest", False)
    admin = bool(user.get("admin"))
    if not handlers.library.indexed_and_visible("video", video_id, owner_id=owner_id, shared_only=shared_only,
                                                admin=admin):
        raise HTTPException(404, "Không tìm thấy video.")
    return handlers.library.video_outline(video_id, owner_id=owner_id, shared_only=shared_only, admin=admin)


@router.get("/api/status")
def public_status(user=Depends(accounts.optional_learner_or_admin)):
    """Chỉ mục đã sẵn sàng để hỏi đáp chưa."""
    return {"ready": handlers.runtime.state["service"] is not None}


@router.get("/api/conversations")
def list_conversations(project_id: str | None = Query(default=None, max_length=64),
                        user=Depends(accounts.require_user)):
    """Các cuộc trò chuyện của người học (lọc theo project nếu có)."""
    if project_id:
        accounts.get_project(user["user_id"], project_id)
    return accounts.list_conversations(user["user_id"], project_id)


@router.post("/api/conversations")
def create_conversation(payload: CreateConversationRequest, user=Depends(accounts.require_user)):
    """Tạo cuộc trò chuyện mới cho người học, gắn với cả thư viện hoặc một nguồn."""
    scope_type = payload.scope_type or ("library" if payload.source_type == "library" else "source")
    if scope_type not in {"source", "library"}:
        raise HTTPException(422, "Phạm vi cuộc trò chuyện không hợp lệ.")
    if payload.source_type not in {"video", "document", "library"}:
        raise HTTPException(422, "Loại nguồn không hợp lệ.")
    source_type = payload.source_type if scope_type == "source" else "library"
    source_id = payload.source_id if scope_type == "source" else None
    if scope_type == "source" and not handlers.library.source_is_visible(source_type, source_id, user["user_id"]):
        raise HTTPException(404, "Không tìm thấy nguồn.")
    project = (accounts.get_project(user["user_id"], payload.project_id)
               if payload.project_id else accounts.get_or_create_default_project(user["user_id"]))
    return accounts.create_conversation(user["user_id"], payload.title, source_id,
                                       source_type, project["project_id"], scope_type)


@router.get("/api/conversations/{conversation_id}")
def get_conversation(conversation_id: str, user=Depends(accounts.require_user)):
    """Một cuộc trò chuyện kèm các lượt hỏi đáp; ``source_deleted`` cho biết nguồn còn xem được không."""
    conversation = accounts.get_conversation(user["user_id"], conversation_id)
    conversation["source_deleted"] = (
        conversation["scope_type"] == "source"
        and not handlers.library.source_is_visible(
            conversation["source_type"], conversation["source_id"], user["user_id"]
        )
    )
    return conversation


@router.put("/api/feedback")
def put_feedback(payload: FeedbackRequest, user=Depends(accounts.require_user)):
    """Người học đã đăng nhập đánh giá 👍/👎 một câu trả lời của mình (0 là bỏ chọn).

    Hạn mức ``limits.user.feedback_per_hour`` theo tài khoản (429 kèm Retry-After); lượt của người khác trả 404.
    """
    check_feedback_rate(user["user_id"])
    rating = accounts.set_feedback(user["user_id"], payload.turn_id, payload.rating)
    return {"turn_id": payload.turn_id, "rating": rating}


@router.patch("/api/conversations/{conversation_id}")
def rename_conversation(conversation_id: str, payload: RenameConversationRequest,
                        user=Depends(accounts.require_user)):
    """Đổi tên cuộc trò chuyện của người học."""
    return accounts.rename_conversation(user["user_id"], conversation_id, payload.title)


@router.delete("/api/conversations/{conversation_id}")
def delete_conversation(conversation_id: str, user=Depends(accounts.require_user)):
    """Xoá cuộc trò chuyện của người học."""
    accounts.delete_conversation(user["user_id"], conversation_id)
    return {"deleted": True}


@router.get("/api/my/jobs")
def my_jobs(user=Depends(accounts.require_learner_or_guest)):
    """Các tác vụ của chính người gọi (người học/khách), kể cả tác vụ trước lần khởi động lại server."""
    owner = user.get("owner") or user.get("user_id")
    if not owner:
        return []
    fields = ("job_id", "status", "phase", "message", "title", "video_id", "document_id", "project_id")
    return [
        {key: job[key] for key in fields if key in job}
        for job in handlers.jobs.list_jobs(100, owner_id=owner)
        if job.get("owner_id") == owner
    ]


@router.delete("/api/my/content/{kind}/{item_id}")
def delete_my_content(kind: str, item_id: str, user=Depends(accounts.require_learner_or_guest)):
    """Xoá video/tài liệu do chính người gọi tạo; nội dung của người khác trả 404.

    "Chủ" theo cùng luật với quyền xem (``visibility.owned_by``, nhận cả chủ dạng cũ ``u:<id>``; kế hoạch 07, D4).
    """
    cfg = load_config()
    root = data_dir(cfg) / ("videos" if kind == "video" else "documents")
    meta_path = root / item_id / "meta.json"
    if kind not in {"video", "document"} or not meta_path.is_file():
        raise HTTPException(404, "Không tìm thấy nội dung.")
    meta = read_json(meta_path)
    owner = user.get("owner") or user.get("user_id")
    if not owned_by(owner_of(meta), owner):
        raise HTTPException(404, "Không tìm thấy nội dung.")
    return handlers.library.delete_video(item_id) if kind == "video" else handlers.library.delete_document(item_id)


@router.post("/api/my/content/{kind}/{item_id}/visibility")
def request_visibility(kind: str, item_id: str, payload: VisibilityPayload,
                       user=Depends(accounts.require_learner_or_guest)):
    """Chủ sở hữu đặt học liệu về ``private`` hoặc đề nghị công khai (``pending``); chỉ admin mới duyệt thành ``public``.

    "Chủ" theo cùng luật với quyền xem (``visibility.owned_by``; kế hoạch 07, D4).
    """
    if payload.visibility not in {"private", "pending"}:
        raise HTTPException(422, "Chỉ có thể đặt private hoặc pending.")
    cfg = load_config()
    root = data_dir(cfg) / ("videos" if kind == "video" else "documents")
    meta_path = root / item_id / "meta.json"
    if kind not in {"video", "document"} or not meta_path.is_file():
        raise HTTPException(404, "Không tìm thấy nội dung.")
    meta = read_json(meta_path)
    if not owned_by(owner_of(meta), user.get("owner") or user.get("user_id")):
        raise HTTPException(404, "Không tìm thấy nội dung.")
    meta["visibility"] = payload.visibility
    meta["visibility_set_by"] = "owner"
    if payload.visibility == "pending":  # lúc gửi duyệt, để hàng chờ của admin ghi "Gửi … trước"
        meta["submitted_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    else:
        meta.pop("submitted_at", None)
    # Chủ gửi lại hoặc tự rút về riêng tư: lý do trả lại lần trước không còn áp dụng.
    for key in handlers.library.REVIEW_NOTE_KEYS:
        meta.pop(key, None)
    write_json(meta_path, meta)
    handlers.library.sync_service_meta(kind, item_id, meta)
    return {"id": item_id, "visibility": payload.visibility}


@router.post("/api/ask")
def ask(request: Request, payload: PublicAskRequest, user=Depends(accounts.optional_learner_or_admin)):
    """Hỏi đáp cho người học, khách và admin, chỉ trên phần người gọi được phép xem.

    Độ dài câu hỏi tối đa theo ``limits.max_question_chars``; giới hạn số câu theo IP và số câu xử lý đồng thời. Người học đã đăng
    nhập được lưu lịch sử hội thoại.
    """
    question = payload.question
    if not question.strip():
        raise HTTPException(422, "Câu hỏi không được để trống.")
    time_max_s = float(load_config()["retrieval"]["time_max_s"])
    if payload.time_to is not None and payload.time_from is None:
        raise HTTPException(422, "time_to cần đi kèm time_from.")
    if payload.time_from is not None and (
            payload.time_from > time_max_s or (payload.time_to is not None and (
                payload.time_to > time_max_s or payload.time_to < payload.time_from))):
        raise HTTPException(422, f"Mốc thời gian không hợp lệ (0 đến {int(time_max_s)} giây, time_to không nhỏ hơn time_from).")
    if len(question) > handlers.ask.MAX_QUESTION_CHARS:
        raise HTTPException(422, f"Câu hỏi tối đa {handlers.ask.MAX_QUESTION_CHARS} ký tự.")
    enter_ask_slot()
    client_ip = auth.client_ip(request)
    attempt_id = None
    try:
        attempt_id = check_ask_rate(client_ip)
        scope_type = payload.scope_type or ("library" if payload.source_type == "library" else "source")
        source_id = payload.source_id
        source_type = payload.source_type
        if payload.conversation_id and user.get("user_id"):
            conversation = accounts.get_conversation(user["user_id"], payload.conversation_id)
            source_id = conversation["source_id"]
            source_type = conversation["source_type"]
            scope_type = conversation["scope_type"]
            project_id = conversation["project_id"]
        else:
            project_id = payload.project_id
        if project_id and user.get("user_id"):
            accounts.get_project(user["user_id"], project_id)
        if scope_type not in {"source", "library"}:
            raise HTTPException(422, "Phạm vi cuộc trò chuyện không hợp lệ.")
        if source_type not in {"video", "document", "library"}:
            raise HTTPException(422, "Loại nguồn không hợp lệ.")
        owner_id = user.get("owner") or user.get("user_id")
        shared_only = False
        if scope_type == "source" and not handlers.library.source_is_visible(
                source_type, source_id, owner_id, shared_only=shared_only):
            if payload.conversation_id and user.get("user_id"):
                raise HTTPException(410, detail={
                    "message": "Nguồn của cuộc trò chuyện đã bị xoá.",
                    "source_deleted": True,
                })
            raise HTTPException(404, "Không tìm thấy nguồn.")
        allowed_sources = {source_id} if scope_type == "source" else None
        result = handlers.ask.ask(
            handlers.ask.AskRequest(question=question, intent=payload.intent), use_request_mode=False, mode_override="hybrid",
            owner_id=owner_id, shared_only=shared_only, allowed_sources=allowed_sources,
            project_id=None,
            time_video_id=source_id if scope_type == "source" and source_type == "video" else None,
            time_from=payload.time_from, time_to=payload.time_to, guest=bool(user.get("guest")),
        )
        sources = []
        for source in result.get("sources", []):
            item = {
                key: source[key]
                for key in ("n", "source_type", "video_id", "youtube_id", "document_id", "section", "title", "label", "start", "end", "text", "cited")
                if key in source
            }
            item["link"] = _safe_source_link(source)
            sources.append(item)
        no_sources = result.get("no_sources")
        response = {
            "answer": "Nội dung này không có trong nguồn đang chọn" if no_sources else result["answer"],
            "found": result["found"], "cited": False if no_sources else result["cited"],
            "sources": [] if no_sources else sources,
        }
        if result.get("answered_by") == "gemini" and not no_sources:
            response["answered_by"] = "gemini"  # giao diện ghi chú "do Gemini trả lời"; chi tiết Gemini chỉ admin thấy
        elif result.get("answered_by") not in (None, "local") and not no_sources:
            response["answered_by"] = "external"  # bên phụ (kế hoạch 09): người học chỉ biết "dịch vụ ngoài máy"
        if not no_sources and result.get("part_summaries"):
            part_summaries = []
            for part in result["part_summaries"]:
                item = {
                    key: part[key]
                    for key in ("n", "source_type", "video_id", "youtube_id", "title", "start", "end", "label", "text")
                    if key in part
                }
                item["link"] = _safe_source_link(part)
                part_summaries.append(item)
            response["part_summaries"] = part_summaries
        if no_sources is not None:
            response["no_sources"] = bool(no_sources)
        if result.get("notice"):
            # Lời nhắc của hệ thống (vd. khoảng quá dài), không phải "không tìm thấy": giao diện không thêm ghi chú thiếu nguồn.
            response["notice"] = True
        if user.get("user_id"):
            try:
                saved = accounts.save_exchange(
                    user["user_id"], payload.conversation_id, question, response,
                    source_id=source_id, source_type=source_type, scope_type=scope_type, project_id=project_id,
                )
                response["conversation_id"] = saved["conversation_id"]
                response["turn_id"] = saved["turn_id"]
                response["history_saved"] = True
            except sqlite3.Error:
                logging.exception("Could not save learner conversation history")
                response["history_saved"] = False
                response["history_message"] = "Câu trả lời đã có, nhưng chưa lưu được lịch sử. Hãy thử lại sau."
        return response
    except HTTPException as exc:
        if exc.status_code >= 500:
            rollback_ask_rate(client_ip, attempt_id)
        else:
            logging.info("Public ask returned status %s", exc.status_code)
        raise
    except Exception:
        rollback_ask_rate(client_ip, attempt_id)
        raise
    finally:
        leave_ask_slot()


@router.get("/api/auth/me")
def auth_me(request: Request):
    """Trạng thái đăng nhập admin (cho trang đăng nhập admin)."""
    token = request.cookies.get(auth.COOKIE_NAME)
    session = auth.get_session(token)
    if session is None or not auth.admin_is_configured():
        return {"admin": False}
    return {"admin": True, "csrf_token": session["csrf"], "admin_url": "/admin"}


@router.post("/api/auth/login")
def auth_login(request: Request, payload: LoginRequest):
    """Đăng nhập admin; mọi lần thất bại đều được ghi audit."""
    if not auth._same_origin(request):
        audit.write_event("auth.login.failure", result="origin_rejected")
        raise HTTPException(403, "Yêu cầu đăng nhập không hợp lệ.")
    username = (payload.username or "").strip()
    if not username:
        audit.write_event("auth.login.failure", result="invalid_request")
        raise HTTPException(422, "Hãy nhập tên đăng nhập quản trị.")
    try:
        created = auth.login(request, payload.username, payload.password)
    except HTTPException as exc:
        audit.write_event("auth.login.failure", result="throttled" if exc.status_code == 429 else "disabled_or_rejected")
        raise
    if created is None:
        audit.write_event("auth.login.failure", result="invalid_credentials")
        raise HTTPException(401, "Sai tên đăng nhập hoặc mật khẩu")
    token, session = created
    response = JSONResponse({"admin": True, "csrf_token": session["csrf"]})
    auth.set_session_cookie(response, token)
    audit.write_event("auth.login.success")
    return response


@router.post("/api/auth/logout")
async def auth_logout(request: Request):
    """Đăng xuất admin và ghi audit."""
    auth.validate_admin_request(request)
    auth.revoke_session(request.cookies.get(auth.COOKIE_NAME))
    response = JSONResponse({"logged_out": True})
    auth.clear_session_cookie(response)
    audit.write_event("auth.logout", result="success")
    return response
