"""Ứng dụng FastAPI: ghép router công khai và router admin, thêm middleware giới hạn upload và header bảo mật.

Trang tài liệu API tự sinh (``/docs``, ``/openapi.json``) bị tắt.
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from ..access.auth import warn_if_unconfigured
from . import admin, handlers, public


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Khi server khởi động: cảnh báo cấu hình còn thiếu, khôi phục job từ DB và nạp service dùng chung."""
    warn_if_unconfigured()
    handlers.jobs.restore_jobs()
    handlers.runtime._init_service()
    yield


app = FastAPI(
    title="VSKR",
    lifespan=lifespan,
    openapi_url=None,
    docs_url=None,
    redoc_url=None,
)
app.include_router(public.router)
app.include_router(admin.auth_pages)
app.include_router(admin.router)


class UploadPayloadTooLarge(Exception):
    """Body của request vượt giới hạn trong lúc đang nhận."""
    pass


class UploadBodyLimitMiddleware:
    """Giới hạn dung lượng body multipart trước khi Starlette ghi file upload ra file tạm.

    Giới hạn tuỳ đường dẫn và vai trò (khách hay người học), lấy từ ``limits`` trong models.yaml. Route không
    phải upload dùng chung ``limits.max_json_body_bytes`` và không tra phiên.
    Route upload chỉ đọc form sau khi xác thực, nên request chưa xác thực bị từ chối trước khi body
    được đọc.
    """

    OVERHEAD_BYTES = 1024 * 1024
    UPLOAD_PATHS = frozenset({"/api/ingest", "/api/documents", "/api/eval/questions/import"})

    def __init__(self, app, *, limits=None):
        self.app = app
        self._test_limits = limits

    @staticmethod
    def _cookie(scope, name):
        from http.cookies import SimpleCookie

        cookie = SimpleCookie()
        cookie.load(dict((key.decode().lower(), value.decode()) for key, value in scope.get("headers", [])).get("cookie", ""))
        return cookie[name].value if name in cookie else None

    def _limit_for_scope(self, scope) -> int | None:
        path = scope.get("path", "")
        if self._test_limits is not None:
            return self._test_limits.get(path)
        from ..config import load_config, role_limit

        cfg = load_config()
        limits = cfg.get("limits", {})
        if path not in self.UPLOAD_PATHS:
            # Route không phải upload: giới hạn chung, không tra phiên (tránh ghi SQLite và chặn event loop).
            return int(limits["max_json_body_bytes"])
        from ..access import accounts

        learner = bool(self._cookie(scope, accounts.COOKIE_NAME)
                       and accounts.get_session(self._cookie(scope, accounts.COOKIE_NAME)))
        role = limits.get("user" if learner else "guest", {})
        overhead = UploadBodyLimitMiddleware.OVERHEAD_BYTES
        if path == "/api/ingest":
            return role_limit(role, cfg["ingest"], "max_upload_bytes") + overhead
        if path == "/api/documents":
            return int(role["max_document_bytes"]) + overhead
        return int(limits["eval_import_bytes"]) + overhead

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        limit = self._limit_for_scope(scope)
        if limit is None:
            await self.app(scope, receive, send)
            return

        headers = {key.lower(): value for key, value in scope.get("headers", [])}
        raw_length = headers.get(b"content-length")
        if raw_length is not None:
            try:
                declared_length = int(raw_length)
            except ValueError:
                response = JSONResponse({"detail": "Content-Length không hợp lệ."}, status_code=400)
                await response(scope, receive, send)
                return
            if declared_length < 0 or declared_length > limit:
                response = JSONResponse({"detail": "Request vượt giới hạn dung lượng cho phép."}, status_code=413)
                await response(scope, receive, send)
                return

        received = 0
        exceeded = False
        replied = False

        async def send_413_if_exceeded(message):
            """Body vượt giới hạn mà route (vd. parse JSON của FastAPI) đã nuốt lỗi và trả 400: đổi thành 413."""
            nonlocal replied
            if not exceeded:
                await send(message)
            elif message["type"] == "http.response.start" and not replied:
                replied = True
                payload = '{"detail":"Request vượt giới hạn dung lượng cho phép."}'.encode()
                await send({"type": "http.response.start", "status": 413,
                            "headers": [(b"content-type", b"application/json"),
                                        (b"content-length", str(len(payload)).encode())]})
                await send({"type": "http.response.body", "body": payload})

        async def receive_with_limit():
            """Đếm số byte đã nhận; vượt giới hạn thì dừng ngay."""
            nonlocal received, exceeded
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    exceeded = True
                    raise UploadPayloadTooLarge
            return message

        try:
            await self.app(scope, receive_with_limit, send_413_if_exceeded)
        except UploadPayloadTooLarge:
            if not replied:
                response = JSONResponse({"detail": "Request vượt giới hạn dung lượng cho phép."}, status_code=413)
                await response(scope, receive, send)


class SecurityHeadersMiddleware:
    """Middleware ASGI thuần, thêm header bảo mật (CSP, nosniff, Referrer-Policy...) vào mọi response."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        csp = (
            "default-src 'self'; "
            "script-src 'self' https://www.youtube.com https://s.ytimg.com; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: https://i.ytimg.com https://img.youtube.com; "
            "frame-src https://www.youtube.com https://www.youtube-nocookie.com; "
            "connect-src 'self' https://www.youtube.com https://youtubei.googleapis.com; "
            "media-src 'self' https://*.googlevideo.com; "
            "object-src 'none'; base-uri 'self'; form-action 'self'; "
            "manifest-src 'self'; worker-src 'self'; frame-ancestors 'none'"
        )

        async def send_with_headers(message):
            """Thêm các header bảo mật còn thiếu vào phần mở đầu response."""
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                existing = {key.lower() for key, _value in headers}
                additions = [
                    (b"x-content-type-options", b"nosniff"),
                    (b"referrer-policy", b"strict-origin-when-cross-origin"),
                    (b"content-security-policy", csp.encode("ascii")),
                ]
                if path.startswith("/admin"):
                    additions.extend([
                        (b"x-robots-tag", b"noindex, nofollow"),
                        (b"cache-control", b"no-store"),
                    ])
                if path.startswith("/api/"):
                    additions.append((b"cache-control", b"no-store"))
                for key, value in additions:
                    if key not in existing:
                        headers.append((key, value))
                        existing.add(key)
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_with_headers)


app.add_middleware(UploadBodyLimitMiddleware)
app.add_middleware(SecurityHeadersMiddleware)

