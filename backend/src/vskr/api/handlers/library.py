"""Thư viện học liệu: liệt kê, xoá, mở file và kiểm tra quyền xem video/tài liệu.

Quy tắc quyền xem duy nhất nằm ở :func:`vskr.access.visibility.is_visible`; các hàm ở đây chỉ áp
quy tắc đó lên metadata của từng học liệu.
"""
import logging
import mimetypes
import os
import re
import shutil
import uuid
from urllib.parse import urlsplit, urlunsplit

from fastapi import HTTPException
from fastapi.responses import FileResponse

from ...config import data_dir, index_dir, load_config, video_dir, videos_dir
from ...retrieval.index import load_meta, screen_sources
from ...pipeline.chapters import chapters_path
from ...pipeline.ingest import resolve_source
from ...time_range import SummaryCache
from ...util import is_youtube_host, read_json
from ...access import audit
from ...access.visibility import is_visible
from .runtime import _index_build_lock, _init_service, _jobs, _jobs_lock, state
from .jobs import _forget_jobs, _rebuild_index, error_message

log = logging.getLogger(__name__)


def videos():
    """Danh sách video kèm trạng thái xử lý, cho admin."""
    cfg = load_config()
    metadata = state["service"].meta if state["service"] is not None else load_meta(cfg)
    return [
        {
            "video_id": meta["video_id"],
            "title": meta.get("title"),
            "duration": meta.get("duration"),
            "url": _safe_source_url(meta.get("url")),
            "source_type": meta.get("source_type", "url"),
            "status": _video_status(meta),
            "job_id": _video_status(meta).get("job_id"),
            "file_url": (
                f"/api/videos/{meta['video_id']}/file"
                if meta.get("source_type") == "upload" and meta.get("has_video_file")
                else None
            ),
        }
        for meta in metadata.values()
    ]


def _safe_source_url(raw_url):
    if not raw_url:
        return None
    try:
        parsed = urlsplit(raw_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
            return None
        netloc = f"[{parsed.hostname}]" if ":" in parsed.hostname else parsed.hostname
        if parsed.port:
            netloc = f"{netloc}:{parsed.port}"
        return urlunsplit((parsed.scheme, netloc, parsed.path, "", ""))
    except ValueError:
        return None


def _video_status(meta):
    vid = meta["video_id"]
    with _jobs_lock:
        jobs = list(_jobs.values())
    for job in reversed(jobs):
        if job.get("video_id") == vid and job.get("status") in ("queued", "running", "error"):
            label = error_message(job) if job["status"] == "error" else job.get("message") or job["status"]
            return {"state": job["status"], "label": label, "job_id": job["job_id"]}
    cfg = load_config()
    transcript_exists = (video_dir(cfg, vid) / "transcript.json").is_file()
    indexed = bool(state["service"] and any(c.get("video_id") == vid for c in state["service"].index.chunks))
    if indexed:
        return {"state": "ready", "label": "Đã lập chỉ mục"}
    if not transcript_exists:
        return {"state": "error", "label": "Chưa có transcript"}
    return {"state": "processing", "label": "Chưa lập chỉ mục"}


def library():
    """Thư viện cho admin: video và tài liệu (kèm số mục), có trạng thái xử lý."""
    cfg = load_config()
    video_items = []
    for item in videos():
        video_items.append({"id": item["video_id"], "kind": "video", "title": item.get("title") or item["video_id"],
                            "status": item["status"], "source_type": item["source_type"], "duration": item.get("duration"),
                            "file_url": item.get("file_url"), "url": item.get("url"), "job_id": item.get("job_id")})
    from ...pipeline.documents import list_documents
    doc_items = []
    for item in list_documents(cfg):
        section_file = data_dir(cfg) / "documents" / item["document_id"] / "sections.json"
        count = len(read_json(section_file).get("chunks", [])) if section_file.is_file() else 0
        with _jobs_lock:
            doc_job = next((job for job in reversed(list(_jobs.values())) if job.get("document_id") == item["document_id"] and job.get("status") in ("queued", "running", "error")), None)
        indexed = bool(state["service"] and any(c.get("document_id") == item["document_id"] for c in state["service"].index.chunks))
        label = error_message(doc_job) if doc_job and doc_job["status"] == "error" else (doc_job.get("message") if doc_job else None)
        status_info = ({"state": doc_job["status"], "label": label, "job_id": doc_job["job_id"]}
                       if doc_job else {"state": "ready" if indexed else "processing", "label": "Đã chia mục" if indexed else "Đang lập chỉ mục"})
        doc_items.append({"id": item["document_id"], "kind": "document", "title": item.get("title") or item.get("filename"),
                          "filename": item.get("filename"), "sections": count,
                          "status": status_info, "job_id": status_info.get("job_id")})
    with _jobs_lock:
        jobs = [dict(job) for job in _jobs.values() if job.get("status") in ("queued", "running", "error")]
    known = {(item["kind"], item["id"]) for item in video_items + doc_items}
    for job in jobs:
        kind = "document" if job.get("_source", {}).get("kind") == "document" else "video"
        item_id = job.get("document_id") if kind == "document" else job.get("video_id")
        if item_id and (kind, item_id) in known:
            continue
        video_items.append({"id": f"job:{job['job_id']}", "kind": kind,
                            "title": job.get("title") or "Nội dung đang xử lý", "status": {
                                "state": job["status"], "label": job.get("message") or job["status"]},
                            "job_id": job["job_id"]})
    return video_items + doc_items


def _rebuild_or_clear():
    """Dựng lại chỉ mục sau khi xoá; không còn nội dung nào thì xoá hẳn chỉ mục. Sau đó nạp lại service.

    Trả ``None`` nếu nạp lại thành công, hoặc câu cảnh báo tiếng Việt nếu chỉ mục đã dựng trên đĩa nhưng chưa nạp
    được (nội dung đã xoá rồi nên không coi là lỗi xoá).
    """
    try:
        _rebuild_index()
    except RuntimeError as exc:
        if "Không có nội dung để lập chỉ mục" not in str(exc):
            raise
        shutil.rmtree(index_dir(load_config()), ignore_errors=True)
    if _init_service(force=True):
        return None
    logging.error("Đã xoá nội dung nhưng chưa nạp lại được chỉ mục: %s", state["error"])
    return "Đã xoá, nhưng chưa nạp lại được chỉ mục mới; admin hãy xem nhật ký máy chủ, sửa lỗi rồi khởi động lại server."


def _invalidate_video_summaries(cfg, video_id: str) -> None:
    """Xoá bản tóm tắt theo khoảng của ``video_id`` khỏi bộ đệm RAM và SQLite; lỗi chỉ ghi cảnh báo."""
    try:
        service = state.get("service")
        cache = getattr(service, "summary_cache", None) if service is not None else None
        invalidate = getattr(cache, "invalidate_video", None)
        db_file = data_dir(cfg) / "summary_cache.sqlite3"
        if callable(invalidate):
            invalidate(video_id)
            if getattr(cache, "db_path", None) is None and db_file.exists():
                SummaryCache(0, db_path=db_file).invalidate_video(video_id)
        elif db_file.exists():
            SummaryCache(0, db_path=db_file).invalidate_video(video_id)
    except Exception as exc:
        log.warning("Không xoá được bộ đệm tóm tắt của video %s: %s", video_id, exc)


def delete_video(video_id: str):
    """Xoá thư mục dữ liệu của một video rồi dựng lại chỉ mục; video đang xử lý thì 409."""
    cfg = load_config()
    root = videos_dir(cfg).resolve()
    target = video_dir(cfg, video_id).resolve()
    if target == root or not target.is_relative_to(root):
        raise HTTPException(404, "Không tìm thấy video.")
    with _index_build_lock:
        if not target.is_dir():
            return {"deleted": video_id, "already_absent": True, "ready": state["service"] is not None}
        with _jobs_lock:
            if any(job.get("video_id") == video_id and job.get("status") in ("queued", "running") for job in _jobs.values()):
                raise HTTPException(409, "Video đang được xử lý; hãy chờ tác vụ kết thúc trước khi xóa.")
        trash = data_dir(cfg) / ".trash"
        trash.mkdir(parents=True, exist_ok=True)
        tombstone = trash / f"video-{uuid.uuid4().hex}"
        os.replace(target, tombstone)
        try:
            reload_warning = _rebuild_or_clear()
        except Exception as exc:
            logging.exception("Failed to remove video %s", video_id)
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(tombstone, target)
            raise HTTPException(500, "Chưa xóa được video; dữ liệu gốc đã được giữ lại. Hãy kiểm tra nhật ký máy chủ.") from exc
        shutil.rmtree(tombstone, ignore_errors=True)
        _forget_jobs("video", video_id)
        _invalidate_video_summaries(cfg, video_id)
    return {"deleted": video_id, "already_absent": False, "ready": state["service"] is not None,
            "reload_warning": reload_warning}


def delete_document(document_id: str):
    """Xoá một tài liệu rồi dựng lại chỉ mục; tài liệu đang xử lý thì 409."""
    cfg = load_config()
    root = (data_dir(cfg) / "documents").resolve()
    target = (root / document_id).resolve()
    if target == root or not target.is_relative_to(root):
        raise HTTPException(404, "Không tìm thấy tài liệu.")
    with _index_build_lock:
        if not (target / "meta.json").is_file():
            return {"deleted": document_id, "already_absent": True, "ready": state["service"] is not None}
        with _jobs_lock:
            if any(job.get("document_id") == document_id and job.get("status") in ("queued", "running") for job in _jobs.values()):
                raise HTTPException(409, "Tài liệu đang được xử lý; hãy chờ tác vụ kết thúc trước khi xóa.")
        trash = data_dir(cfg) / ".trash"
        trash.mkdir(parents=True, exist_ok=True)
        tombstone = trash / f"document-{uuid.uuid4().hex}"
        os.replace(target, tombstone)
        try:
            reload_warning = _rebuild_or_clear()
        except Exception as exc:
            logging.exception("Failed to remove document %s", document_id)
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(tombstone, target)
            raise HTTPException(500, "Chưa xóa được tài liệu; dữ liệu gốc đã được giữ lại. Hãy kiểm tra nhật ký máy chủ.") from exc
        shutil.rmtree(tombstone, ignore_errors=True)
        _forget_jobs("document", document_id)
    return {"deleted": document_id, "already_absent": False, "ready": state["service"] is not None,
            "reload_warning": reload_warning}


def _log_admin_view(cfg, meta, kind: str, item_id: str, admin: bool) -> None:
    """Admin mở học liệu chưa công khai (riêng tư hoặc chờ duyệt) thì ghi ``content.view`` vào audit.

    Một video được phát bằng nhiều request Range, nên mỗi mục chỉ ghi một lần trong ``audit.view_window_s`` giây.
    """
    if admin and not is_visible(meta, None):
        audit.write_event_once("content.view", window_s=float(cfg["audit"]["view_window_s"]),
                               target_id=item_id, kind=kind)


def document_section(document_id: str, section: int, owner_id=None, *, shared_only=False, admin=False):
    """Nội dung một mục tài liệu nếu người xem được phép thấy (admin thấy hết); không thì 404, không tiết lộ tài liệu có tồn tại hay không."""
    cfg = load_config()
    root = (data_dir(cfg) / "documents").resolve()
    doc_dir = (root / document_id).resolve()
    if not doc_dir.is_relative_to(root):
        raise HTTPException(404, "Không tìm thấy tài liệu.")
    meta_path, sections_path = doc_dir / "meta.json", doc_dir / "sections.json"
    if not meta_path.is_file() or not sections_path.is_file():
        raise HTTPException(404, "Không tìm thấy tài liệu.")
    meta = read_json(meta_path)
    if not _meta_is_visible(meta, owner_id, shared_only=shared_only, admin=admin):
        raise HTTPException(404, "Không tìm thấy mục tài liệu.")
    chunks = read_json(sections_path).get("chunks", [])
    match = next((c for c in chunks if c.get("section") == section), None)
    if match is None:
        raise HTTPException(404, "Không tìm thấy mục tài liệu.")
    _log_admin_view(cfg, meta, "document", document_id, admin)
    return {"document_id": document_id, "title": meta.get("title"), "section": section, "text": match["text"]}


def _seconds(value):
    """Số giây hợp lệ (số thực không âm), không thì ``None``."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value or value < 0:
        return None
    return round(float(value), 2)


_broken_chapter_files = set()


def _file_type(filename):
    """Nhãn loại file cho thẻ tài liệu: đuôi tên file viết hoa ("PDF", "DOCX"). Đuôi lạ (dài, có dấu cách hay ký tự
    khác chữ/số) thì trả None, để nhãn ở góc ảnh nhỏ không thành một chuỗi dài; tên file không bao giờ được trả về."""
    suffix = os.path.splitext(str(filename or ""))[1].lstrip(".")
    return suffix.upper() if re.fullmatch(r"[A-Za-z0-9]{1,5}", suffix) else None


def _outline_chapters(vdir):
    """Các chương trong ``chapters.json`` (do ``vskr chapters`` ghi); bỏ mục sai định dạng. File hỏng thì coi như chưa
    có chương, để thư viện và khung video không lỗi theo."""
    path = chapters_path(vdir)
    if not path.is_file():
        return []
    try:
        data = read_json(path)
    except (OSError, ValueError):
        # Catalog đọc file này mỗi lần mở Thư viện: chỉ ghi cảnh báo một lần cho mỗi file.
        if str(path) not in _broken_chapter_files:
            _broken_chapter_files.add(str(path))
            logging.warning("Không đọc được %s; coi như video chưa có chương", path)
        return []
    items = data if isinstance(data, list) else data.get("chapters", []) if isinstance(data, dict) else []
    chapters = []
    for item in items:
        start = _seconds(item.get("start")) if isinstance(item, dict) else None
        title = str(item.get("title") or "").strip() if start is not None else ""
        if title:
            chapters.append({"start": start, "end": _seconds(item.get("end")), "title": title})
    return sorted(chapters, key=lambda c: c["start"])


def _outline_transcript(vdir):
    """Lời giảng theo từng câu của ``transcript.json``."""
    path = vdir / "transcript.json"
    if not path.is_file():
        return []
    rows = []
    for seg in read_json(path).get("segments", []):
        start, text = _seconds(seg.get("start")), str(seg.get("text") or "").strip()
        if start is not None and text:
            rows.append({"start": start, "end": _seconds(seg.get("end")), "text": text})
    return rows


def _outline_screen_text(cfg, vdir, video_id):
    """Chữ trên màn hình đúng như chỉ mục dùng (``screen_sources``): dòng OCR cùng lúc hiện ra gộp thành một khối,
    xếp từ trên xuống, trái sang phải; chữ Qwen chép màn hình code là một khối riêng. Mô tả hình của VLM không có ở
    đây vì không phải chữ trên màn hình."""
    screen = screen_sources(cfg["chunk"], vdir, video_id)
    groups = {}
    for row in screen["ocr"]:
        start, text = _seconds(row.get("start")), str(row.get("text") or "").strip()
        if start is None or not text:
            continue
        end = _seconds(row.get("end"))
        group = groups.setdefault(round(start, 1), {"start": start, "end": end, "lines": []})
        if end is not None and (group["end"] is None or end > group["end"]):
            group["end"] = end
        box = row.get("box") or [[0, 0]]
        try:
            top_left = (min(float(point[1]) for point in box), min(float(point[0]) for point in box))
        except (TypeError, ValueError, IndexError):
            top_left = (0.0, 0.0)
        group["lines"].append((top_left, text))
    blocks = [{"start": g["start"], "end": g["end"], "kind": "slide",
               "text": "\n".join(text for _, text in sorted(g["lines"], key=lambda line: line[0]))}
              for g in groups.values()]
    for row in screen["code"]:
        start = _seconds(row.get("start"))
        if start is not None:
            blocks.append({"start": start, "end": _seconds(row.get("end")), "kind": "code", "text": str(row["text"]).strip()})
    blocks.sort(key=lambda b: (b["start"], b["kind"]))
    # Bỏ khối giống hệt khối ngay trước (chữ hiện lại sau khi màn hình chớp qua cảnh khác).
    return [b for i, b in enumerate(blocks) if not i or b["text"] != blocks[i - 1]["text"]]


def video_outline(video_id: str, owner_id=None, *, shared_only=False, admin=False):
    """Chương, lời giảng và chữ trên màn hình của một video, nếu người xem được phép thấy (admin thấy hết); không thì
    404, không tiết lộ video có tồn tại hay không. Admin mở video chưa công khai thì ghi ``content.view`` như khi phát
    file, vì lời giảng và chữ màn hình cũng là nội dung của video."""
    cfg = load_config()
    video_root = videos_dir(cfg).resolve()
    vdir = video_dir(cfg, video_id)
    if not vdir.resolve().is_relative_to(video_root):
        raise HTTPException(404, "Không tìm thấy video.")
    meta_path = vdir / "meta.json"
    if not meta_path.is_file():
        raise HTTPException(404, "Không tìm thấy video.")
    meta = read_json(meta_path)
    if not _meta_is_visible(meta, owner_id, shared_only=shared_only, admin=admin):
        raise HTTPException(404, "Không tìm thấy video.")
    outline = {
        "video_id": video_id,
        "chapters": _outline_chapters(vdir),
        "transcript": _outline_transcript(vdir),
        "screen_text": _outline_screen_text(cfg, vdir, video_id),
    }
    _log_admin_view(cfg, meta, "video", video_id, admin)
    return outline


def uploaded_video_file(video_id: str, owner_id=None, *, shared_only=False, admin=False):
    """File video đã tải lên nếu người xem được phép thấy (admin thấy hết); không thì 404."""
    cfg = load_config()
    video_root = videos_dir(cfg).resolve()
    vdir = video_dir(cfg, video_id)
    if not vdir.resolve().is_relative_to(video_root):
        raise HTTPException(404, "Không tìm thấy video.")
    meta_path = vdir / "meta.json"
    if not meta_path.is_file():
        raise HTTPException(404, "Không tìm thấy video.")
    meta = read_json(meta_path)
    if not _meta_is_visible(meta, owner_id, shared_only=shared_only, admin=admin):
        raise HTTPException(404, "Không tìm thấy video.")
    if meta.get("source_type") != "upload" or not meta.get("has_video_file"):
        raise HTTPException(404, "Video này không có file upload để phát trực tiếp.")
    source_path = resolve_source(vdir, meta)
    if source_path is None or not source_path.resolve().is_relative_to(vdir.resolve()):
        raise HTTPException(404, "File video không còn trên máy.")
    _log_admin_view(cfg, meta, "video", video_id, admin)
    media_type = mimetypes.guess_type(source_path.name)[0] or "application/octet-stream"
    return FileResponse(source_path, media_type=media_type)


def _meta_is_visible(meta, owner_id=None, *, shared_only=False, admin=False):
    return is_visible(meta, owner_id, shared_only=shared_only, admin=admin)


def indexed_and_visible(kind: str, source_id: str, owner_id=None, *, shared_only=False, admin=False) -> bool:
    """Học liệu (``kind`` là "video" hoặc "document") đã có trong chỉ mục và người xem được phép thấy (admin thấy hết).

    Metadata cũ chưa ghi chủ sở hữu thì lấy ``owner_id`` từ đoạn đã lập chỉ mục.
    """
    service = state["service"]
    if not service:
        return False
    id_key = "video_id" if kind == "video" else "document_id"
    item = (service.meta if kind == "video" else service.document_meta).get(source_id, {})
    has_owner = bool(item.get("owner") or item.get("owner_id"))
    return any(
        chunk.get(id_key) == source_id
        and _meta_is_visible(item if has_owner else {**item, "owner_id": chunk.get("owner_id")},
                             owner_id, shared_only=shared_only, admin=admin)
        for chunk in service.index.chunks
    )


def source_is_visible(source_type: str, source_id: str | None, owner_id=None, *, shared_only=False) -> bool:
    """Nguồn của câu hỏi/cuộc trò chuyện còn xem được không: cả thư viện luôn được; video/tài liệu phải được phép xem và có trong chỉ mục."""
    if source_type == "library":
        return True
    if not source_id or source_type not in {"video", "document"}:
        return False
    if source_type == "video":
        meta = (state["service"].meta if state["service"] else {}).get(source_id)
        return bool(meta and _meta_is_visible(meta, owner_id, shared_only=shared_only)
                    and indexed_and_visible("video", source_id, owner_id, shared_only=shared_only))
    from ...pipeline.documents import list_documents
    item = next((entry for entry in list_documents(load_config())
                 if entry.get("document_id") == source_id), None)
    return bool(item and _meta_is_visible(item, owner_id, shared_only=shared_only)
                and indexed_and_visible("document", source_id, owner_id, shared_only=shared_only))


REVIEW_NOTE_KEYS = ("review_note", "review_note_at")


def sync_service_meta(kind: str, item_id: str, meta: dict) -> None:
    """Chép metadata vừa ghi file vào bản trong bộ nhớ của service; khoá lý do trả lại đã xoá trên file thì xoá theo."""
    service = state.get("service")
    if service is None:
        return
    target = service.meta if kind == "video" else service.document_meta
    updated = {**target.get(item_id, {}), **meta}
    for key in REVIEW_NOTE_KEYS:
        if key not in meta:
            updated.pop(key, None)
    target[item_id] = updated


def _owner_review_fields(meta: dict, item_owner, owner_id) -> dict:
    """Trạng thái duyệt chỉ trả cho chủ sở hữu: quyền xem hiện tại và lý do admin trả lại (nếu có)."""
    if not owner_id or item_owner not in {owner_id, f"u:{owner_id}"}:
        return {}
    fields = {"visibility": meta.get("visibility", "private")}
    if meta.get("review_note"):
        fields["review_note"] = str(meta["review_note"])
    return fields


def public_videos(owner_id=None, *, shared_only=False, owned_only=False, project_id=None, admin=False):
    """Video người xem được thấy (admin thấy hết), kèm link phát (file tải lên, YouTube hoặc URL gốc đã làm sạch); lọc theo chủ sở hữu hoặc project nếu cần."""
    if state["service"] is None:
        _init_service()
    service = state["service"]
    if service is None:
        return []
    video_owners = {}
    for chunk in service.index.chunks:
        video_id = chunk.get("video_id")
        if video_id:
            video_owners.setdefault(video_id, set()).add(chunk.get("owner_id"))
    result = []
    cfg = load_config()
    for meta in service.meta.values():
        video_id = meta.get("video_id")
        owners = video_owners.get(video_id, set())
        item_owner = meta.get("owner") or meta.get("owner_id") or next(
            (owner for owner in owners if owner), None
        )
        visibility_meta = meta if (meta.get("owner") or meta.get("owner_id")) else {
            **meta, "owner_id": item_owner,
        }
        if not _meta_is_visible(visibility_meta, owner_id, shared_only=shared_only, admin=admin):
            continue
        item_project = meta.get("project_id")
        if project_id and item_owner and item_project != project_id:
            continue
        if owned_only and (not owner_id or not owners or
                           any(item_owner not in {owner_id, f"u:{owner_id}"} for item_owner in owners)):
            continue
        if not owners:
            continue
        is_upload = meta.get("source_type") == "upload" and bool(meta.get("has_video_file"))
        host = (urlsplit(meta.get("url") or "").hostname or "").lower()
        playback_url = f"/api/videos/{video_id}/file" if is_upload else None
        if not playback_url and is_youtube_host(host):
            playback_url = f"https://www.youtube.com/watch?v={meta.get('youtube_id') or video_id}"
        if not playback_url:
            playback_url = _safe_source_url(meta.get("url"))
        result.append({
            "video_id": video_id,
            "title": meta.get("title") or video_id,
            "duration": meta.get("duration"),
            "playback_url": playback_url,
            "project_id": item_project,
            # Số chương (``chapters.json`` của ``vskr chapters``) cho dòng "Video · N chương" ở trang Thư viện.
            "chapter_count": len(_outline_chapters(video_dir(cfg, video_id))),
            **_owner_review_fields(meta, item_owner, owner_id),
        })
    return result


def public_catalog(owner_id=None, *, shared_only=False, owned_only=False, project_id=None, admin=False):
    """Thư viện cho app người học: video và tài liệu người xem được thấy, cùng bộ lọc như ``public_videos``."""
    videos = public_videos(owner_id=owner_id, shared_only=shared_only, owned_only=owned_only,
                           project_id=project_id, admin=admin)
    cfg = load_config()
    from ...pipeline.documents import list_documents

    documents = []
    service = state["service"]
    document_owners = {}
    if service:
        for chunk in service.index.chunks:
            document_id = chunk.get("document_id")
            if document_id:
                document_owners.setdefault(document_id, set()).add(chunk.get("owner_id"))
    for item in list_documents(cfg):
        document_id = item.get("document_id")
        owners = document_owners.get(document_id, set())
        item_owner = item.get("owner") or item.get("owner_id") or next(
            (owner for owner in owners if owner), None
        )
        visibility_meta = item if (item.get("owner") or item.get("owner_id")) else {
            **item, "owner_id": item_owner,
        }
        if not _meta_is_visible(visibility_meta, owner_id, shared_only=shared_only, admin=admin):
            continue
        item_project = item.get("project_id")
        if project_id and item_owner and item_project != project_id:
            continue
        if owned_only and (not owner_id or not owners or
                           any(item_owner not in {owner_id, f"u:{owner_id}"} for item_owner in owners)):
            continue
        if not owners:
            continue
        section_file = data_dir(cfg) / "documents" / document_id / "sections.json"
        count = len(read_json(section_file).get("chunks", [])) if section_file.is_file() else 0
        documents.append({
            "document_id": document_id,
            "title": item.get("title") or item.get("filename") or document_id,
            "sections": count,
            # Loại file (PDF, DOCX, …) cho nhãn ở ảnh nhỏ của thẻ tài liệu; không có tên file thì None.
            "file_type": _file_type(item.get("filename")),
            "project_id": item_project,
            **_owner_review_fields(visibility_meta, item_owner, owner_id),
        })
    return {"videos": videos, "documents": documents}
