"""Đăng nhập admin: phiên lưu trong SQLite, chống CSRF, giới hạn đăng nhập sai, đọc IP thật qua proxy tin cậy.

Admin được cấu hình bằng ``VSKR_ADMIN_USER`` và ``VSKR_ADMIN_PASSWORD_HASH`` (Argon2id); thiếu thì
khu admin bị tắt và trả 404. Phiên nằm trong ``<data_dir>/admin_sessions.sqlite3`` (chỉ lưu băm SHA-256
của token) nên còn dùng được sau khi khởi động lại server; ``_sessions`` chỉ là bộ nhớ đệm, nguồn đúng
là DB. Bộ đếm đăng nhập sai vẫn nằm trong RAM.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import os
import secrets
import sqlite3
import threading
import time
from collections import OrderedDict, deque
from urllib.parse import urlsplit

from fastapi import HTTPException, Request

COOKIE_NAME = "vskr_admin"
ABSOLUTE_TTL = 8 * 60 * 60
IDLE_TTL = 60 * 60
# Chỉ ghi last_seen xuống DB khi đã trôi quá chừng này giây, để không ghi DB ở mọi request admin.
LAST_SEEN_WRITE_INTERVAL = 60
LOGIN_WINDOW = 15 * 60
LOGIN_FAILURES = 5
LOGIN_IP_FAILURES = 30
_sessions: dict[str, dict] = {}  # bộ nhớ đệm, khoá là băm của token
_sessions_lock = threading.RLock()
_failures: OrderedDict[tuple[str, str], deque[float]] = OrderedDict()
_failures_lock = threading.Lock()


def _password_hasher():
    try:
        from argon2 import PasswordHasher, Type
    except ImportError:
        return None
    return PasswordHasher(type=Type.ID)


def admin_credentials():
    """``(tên đăng nhập, hash)`` của admin nếu cấu hình hợp lệ (hash Argon2id đọc được), không thì None."""
    username = os.environ.get("VSKR_ADMIN_USER", "").strip()
    password_hash = os.environ.get("VSKR_ADMIN_PASSWORD_HASH", "").strip()
    if not username or not password_hash or not password_hash.startswith("$argon2id$"):
        return None
    hasher = _password_hasher()
    if hasher is None:
        return None
    from argon2 import extract_parameters
    from argon2.exceptions import InvalidHashError

    try:
        params = extract_parameters(password_hash)
    except (InvalidHashError, ValueError):
        return None
    from argon2 import Type

    if params.type is not Type.ID:
        return None
    return username, password_hash


def admin_is_configured() -> bool:
    """Admin đã được cấu hình hợp lệ chưa."""
    return admin_credentials() is not None


def cookie_secure() -> bool:
    """Cookie có bật cờ Secure không (``VSKR_COOKIE_SECURE``, mặc định bật; chỉ nên tắt khi chạy http://localhost)."""
    value = os.environ.get("VSKR_COOKIE_SECURE", "true").strip().lower()
    return value not in {"false", "0", "no", "off"}


def egress_firewall_confirmed() -> bool:
    """Người vận hành đã xác nhận có firewall chặn kết nối ra mạng nội bộ chưa (``VSKR_EGRESS_FIREWALL_CONFIRMED``).

    Chưa xác nhận thì khách không được nạp video từ URL; người học cũng vậy, trừ khi bật
    ``ingest.learner_url_ingest_without_firewall`` (chấp nhận rủi ro).
    """
    value = os.environ.get("VSKR_EGRESS_FIREWALL_CONFIRMED", "").strip().lower()
    return value in {"true", "1", "yes", "on"}


def warn_if_unconfigured(host: str | None = None) -> None:
    """Ghi cảnh báo khi admin chưa cấu hình (nhất là khi mở server ra 0.0.0.0) hoặc firewall chưa được xác nhận."""
    if not admin_is_configured():
        logging.warning(
            "VSKR admin is disabled: set VSKR_ADMIN_USER and an argon2id "
            "VSKR_ADMIN_PASSWORD_HASH before enabling the admin app."
        )
    if host == "0.0.0.0" and not admin_is_configured():
        logging.warning("VSKR is bound to 0.0.0.0 with admin authentication unconfigured.")
    if not egress_firewall_confirmed():
        logging.warning(
            "Egress firewall is not confirmed; guest URL ingest remains disabled, and learner URL ingest too "
            "unless ingest.learner_url_ingest_without_firewall is true. "
            "Configure VSKR_EGRESS_FIREWALL_CONFIRMED=true only after enforcing "
            "non-public IPv4 and IPv6 egress restrictions."
        )


def _is_local_host(value: str | None) -> bool:
    if not value:
        return False
    try:
        hostname = urlsplit("//" + value).hostname
    except ValueError:
        return False
    return bool(hostname and hostname.lower() in {"localhost", "127.0.0.1", "::1"})


def _trusted_proxy_networks():
    """Các dải IP proxy tin cậy trong ``VSKR_TRUSTED_PROXIES`` (phân tách bằng dấu phẩy).

    Đọc lại ở mỗi request để đổi biến môi trường là có hiệu lực ngay. Ném ``ValueError`` nếu có giá trị
    không phải dải IP; nơi gọi coi trường hợp đó là không tin proxy nào.
    """
    value = os.environ.get("VSKR_TRUSTED_PROXIES", "")
    return [ipaddress.ip_network(item.strip(), strict=False) for item in value.split(",") if item.strip()]


def _trusted_forwarded_request(request: Request) -> tuple[str | None, str | None]:
    peer = request.client.host if request.client else ""
    try:
        peer_ip = ipaddress.ip_address(peer.split("%", 1)[0])
        trusted_ranges = _trusted_proxy_networks()
        if not trusted_ranges or not any(peer_ip in network for network in trusted_ranges):
            return None, None
        proto_values = [value.strip().lower() for value in request.headers.get("x-forwarded-proto", "").split(",")]
        host_values = [value.strip() for value in request.headers.get("x-forwarded-host", "").split(",")]
        if len(proto_values) != 1 or len(host_values) != 1 or proto_values[0] not in {"http", "https"}:
            return None, None
        forwarded_host = host_values[0]
        parsed_host = urlsplit("//" + forwarded_host)
        if (not parsed_host.hostname or parsed_host.username is not None or parsed_host.password is not None
                or parsed_host.path or parsed_host.query or parsed_host.fragment):
            return None, None
        return proto_values[0], forwarded_host
    except ValueError:
        return None, None


def _secure_cookie_request(request: Request) -> bool:
    origin = request.headers.get("origin")
    try:
        parsed_origin = urlsplit(origin) if origin else None
        local_origin = bool(parsed_origin and _is_local_host(parsed_origin.netloc))
    except ValueError:
        return False
    forwarded_scheme, forwarded_host = _trusted_forwarded_request(request)
    local_host = _is_local_host(forwarded_host or request.headers.get("host"))
    if cookie_secure():
        return local_origin or local_host or forwarded_scheme == "https" or request.url.scheme == "https"
    return local_host and (not parsed_origin or local_origin)


def _same_origin(request: Request) -> bool:
    origin = request.headers.get("origin")
    host = request.headers.get("host", "")
    if not origin or not host:
        return False
    try:
        parsed = urlsplit(origin)
        return (
            parsed.scheme in {"http", "https"}
            and bool(parsed.netloc)
            and parsed.username is None
            and parsed.password is None
            and not parsed.path
            and not parsed.query
            and not parsed.fragment
            and hmac.compare_digest(parsed.netloc.lower(), host.lower())
        )
    except ValueError:
        return False


def client_ip(request: Request) -> str:
    """IP thật của người gửi request.

    Chỉ đọc ``X-Forwarded-For`` khi request đến từ proxy trong ``VSKR_TRUSTED_PROXIES``, và đi ngược
    chuỗi proxy tới địa chỉ đầu tiên không được tin cậy.
    """
    peer = request.client.host if request.client else "unknown"
    try:
        trusted_ranges = _trusted_proxy_networks()
        if not trusted_ranges:
            return peer
        peer_ip = ipaddress.ip_address(peer)
        if not any(peer_ip in network for network in trusted_ranges):
            return peer
        forwarded = [item.strip() for item in request.headers.get("x-forwarded-for", "").split(",") if item.strip()]
        chain = [ipaddress.ip_address(item.split("%", 1)[0]) for item in forwarded]
        current = peer_ip
        for candidate in reversed(chain):
            if not any(current in network for network in trusted_ranges):
                break
            current = candidate
        return str(current)
    except ValueError:
        return peer


def _prune_failures(now: float) -> None:
    for key in list(_failures):
        attempts = _failures[key]
        while attempts and now - attempts[0] >= LOGIN_WINDOW:
            attempts.popleft()
        if not attempts:
            _failures.pop(key, None)
    while len(_failures) > 10_000:
        _failures.popitem(last=False)


def _login_keys(ip: str, username: str, scope: str = "admin"):
    normalized_username = username.strip().casefold()
    return ("pair", scope, f"{ip}\0{normalized_username}"), ("ip", scope, ip)


def _login_failure_limit(key: tuple[str, ...]) -> int:
    return LOGIN_IP_FAILURES if key[0] == "ip" else LOGIN_FAILURES


def login_retry_after(ip: str, username: str, now: float | None = None, *,
                      scope: str = "admin") -> int | None:
    """Số giây phải chờ trước khi được thử đăng nhập lại, hoặc None nếu chưa bị khoá.

    Lần sai được đếm theo cặp (IP, tên đăng nhập) và theo riêng IP trong cửa sổ ``LOGIN_WINDOW``.
    """
    now = time.time() if now is None else now
    with _failures_lock:
        _prune_failures(now)
        attempts = [
            (list(_failures.get(key, ())), _login_failure_limit(key))
            for key in _login_keys(ip, username, scope)
        ]
    retry = [values[0] + LOGIN_WINDOW - now for values, limit in attempts if len(values) >= limit]
    return max(1, int(max(retry) + 0.999)) if retry else None


def _record_login_failure(ip: str, username: str, now: float | None = None, *,
                          scope: str = "admin") -> None:
    now = time.time() if now is None else now
    with _failures_lock:
        _prune_failures(now)
        for key in _login_keys(ip, username, scope):
            _failures.setdefault(key, deque()).append(now)
            _failures.move_to_end(key)
        _prune_failures(now)


def _clear_login_failures(ip: str, username: str, *, scope: str = "admin") -> None:
    with _failures_lock:
        # Đăng nhập đúng thì xoá khoá theo cặp (IP, tài khoản), nhưng giữ bộ đếm theo IP để việc thử nhiều
        # tên đăng nhập khác nhau vẫn bị tính.
        pair_key = _login_keys(ip, username, scope)[0]
        _failures.pop(pair_key, None)


def verify_login(username: str, password: str) -> bool:
    """So tên đăng nhập và mật khẩu admin (Argon2id).

    So sánh trong thời gian hằng và luôn kiểm tra cả hai, để thời gian phản hồi không lộ phần nào sai.
    """
    credentials = admin_credentials()
    hasher = _password_hasher()
    if credentials is None or hasher is None:
        return False
    configured_user, password_hash = credentials
    from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

    try:
        password_ok = hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError, ValueError):
        password_ok = False
    username_ok = hmac.compare_digest(username.encode("utf-8"), configured_user.encode("utf-8"))
    return bool(password_ok & username_ok)


def _token_hash(token: str) -> str:
    """Băm SHA-256 của token phiên; DB và bộ đệm chỉ giữ giá trị này, không bao giờ giữ token thô."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _credential_fingerprint() -> str:
    """Dấu của cấu hình admin hiện tại (tên đăng nhập + hash mật khẩu): đổi mật khẩu thì mọi phiên cũ mất hiệu lực."""
    username = os.environ.get("VSKR_ADMIN_USER", "").strip()
    password_hash = os.environ.get("VSKR_ADMIN_PASSWORD_HASH", "").strip()
    return hashlib.sha256(f"{username}\0{password_hash}".encode("utf-8")).hexdigest()


def _sessions_db() -> sqlite3.Connection:
    """Mở kết nối tới DB phiên admin (file riêng trong data_dir, quyền 0600), tạo bảng nếu chưa có."""
    from ..config import data_dir, load_config

    root = data_dir(load_config())
    root.mkdir(parents=True, exist_ok=True)
    path = root / "admin_sessions.sqlite3"
    if not path.exists():
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
    conn = sqlite3.connect(path, timeout=10)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS admin_sessions ("
        "token_hash TEXT PRIMARY KEY, csrf TEXT NOT NULL, created REAL NOT NULL, last_seen REAL NOT NULL, "
        "cred_fp TEXT NOT NULL)"
    )
    return conn


def _expired(session: dict, now: float) -> bool:
    return now - session["created"] >= ABSOLUTE_TTL or now - session["last_seen"] >= IDLE_TTL


def _public(session: dict) -> dict:
    """Bản sao phiên trả cho nơi gọi: chỉ token CSRF và các mốc thời gian, không có trường nội bộ."""
    return {key: session[key] for key in ("created", "last_seen", "csrf")}


def create_session() -> tuple[str, dict]:
    """Tạo phiên admin mới, ghi vào DB (chỉ lưu băm token, kèm dấu cấu hình admin); trả về (token, bản sao phiên)."""
    token = secrets.token_urlsafe(32)
    now = time.time()
    session = {"created": now, "last_seen": now, "csrf": secrets.token_urlsafe(32),
               "cred_fp": _credential_fingerprint(), "saved_seen": now}
    key = _token_hash(token)
    with _sessions_lock:
        conn = _sessions_db()
        try:
            with conn:
                # Dọn luôn các phiên đã quá hạn để bảng không phình ra.
                conn.execute("DELETE FROM admin_sessions WHERE ? - created >= ? OR ? - last_seen >= ?",
                             (now, ABSOLUTE_TTL, now, IDLE_TTL))
                conn.execute("INSERT INTO admin_sessions VALUES (?, ?, ?, ?, ?)",
                             (key, session["csrf"], now, now, session["cred_fp"]))
        finally:
            conn.close()
        _sessions[key] = session
    return token, _public(session)


def revoke_session(token: str | None) -> None:
    """Xoá phiên admin (đăng xuất): xoá trong DB trước, rồi mới bỏ khỏi bộ đệm (kể cả khi DB lỗi)."""
    if token:
        key = _token_hash(token)
        with _sessions_lock:
            try:
                conn = _sessions_db()
                try:
                    with conn:
                        conn.execute("DELETE FROM admin_sessions WHERE token_hash = ?", (key,))
                finally:
                    conn.close()
            except sqlite3.Error:
                logging.exception("Không xoá được phiên admin trong DB")
            finally:
                _sessions.pop(key, None)


def get_session(token: str | None, *, touch: bool = True, now: float | None = None):
    """Phiên admin còn hiệu lực ứng với token, hoặc None nếu quá hạn tuyệt đối (8 giờ), bỏ không quá 1 giờ,
    hay cấu hình admin (tên đăng nhập, hash mật khẩu) đã đổi từ khi tạo phiên.

    Đọc từ bộ đệm, không có thì đọc DB (sau khi server khởi động lại). ``touch`` cập nhật thời điểm dùng gần
    nhất trong bộ đệm; DB chỉ được ghi khi đã trôi quá ``LAST_SEEN_WRITE_INTERVAL`` giây, nên sau khi khởi động
    lại, hạn không hoạt động có thể tính sớm hơn tối đa chừng đó. DB lỗi thì từ chối phiên.
    """
    if not token:
        return None
    now = time.time() if now is None else now
    key = _token_hash(token)
    fingerprint = _credential_fingerprint()
    with _sessions_lock:
        try:
            session = _sessions.get(key)
            if session is None:
                conn = _sessions_db()
                try:
                    row = conn.execute(
                        "SELECT csrf, created, last_seen, cred_fp FROM admin_sessions WHERE token_hash = ?", (key,)
                    ).fetchone()
                finally:
                    conn.close()
                if row is None:
                    return None
                session = {"csrf": row[0], "created": row[1], "last_seen": row[2], "cred_fp": row[3],
                           "saved_seen": row[2]}
            if session.get("cred_fp") != fingerprint or _expired(session, now):
                _sessions.pop(key, None)
                conn = _sessions_db()
                try:
                    with conn:
                        conn.execute("DELETE FROM admin_sessions WHERE token_hash = ?", (key,))
                finally:
                    conn.close()
                return None
            if touch:
                session["last_seen"] = now
                if now - session.get("saved_seen", 0) >= LAST_SEEN_WRITE_INTERVAL:
                    conn = _sessions_db()
                    try:
                        with conn:
                            conn.execute("UPDATE admin_sessions SET last_seen = ? WHERE token_hash = ?", (now, key))
                    finally:
                        conn.close()
                    session["saved_seen"] = now
            _sessions[key] = session
            return _public(session)
        except sqlite3.Error:
            logging.exception("Không đọc/ghi được DB phiên admin; từ chối phiên")
            return None


def validate_admin_request(request: Request):
    """Kiểm tra một request admin; lỗi thì ném ``HTTPException``.

    Admin chưa cấu hình thì 404; cookie không an toàn thì 403; không có phiên hợp lệ thì 401; request
    ghi (không phải GET/HEAD) phải cùng origin và có đúng token CSRF, không thì 403.
    """
    if not admin_is_configured():
        raise HTTPException(404, "Not found")
    if not _secure_cookie_request(request):
        raise HTTPException(403, "Secure cookie chỉ có thể tắt khi truy cập localhost.")
    token = request.cookies.get(COOKIE_NAME)
    session = get_session(token)
    if session is None:
        raise HTTPException(401, "Cần đăng nhập quản trị.")
    if request.method.upper() not in {"GET", "HEAD"}:
        csrf = request.headers.get("x-csrf-token", "")
        if not _same_origin(request) or not csrf or not hmac.compare_digest(csrf, session["csrf"]):
            raise HTTPException(403, "Yêu cầu CSRF không hợp lệ.")
    request.state.admin_session = session
    return session


async def require_admin(request: Request):
    """Dependency FastAPI cho route admin; xem ``validate_admin_request``."""
    return validate_admin_request(request)


def set_session_cookie(response, token: str, *, secure: bool | None = None) -> None:
    """Đặt cookie phiên admin: HttpOnly, SameSite=Strict, Secure theo ``cookie_secure()``."""
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=ABSOLUTE_TTL,
        httponly=True,
        secure=cookie_secure() if secure is None else secure,
        samesite="strict",
        path="/",
    )


def clear_session_cookie(response) -> None:
    """Xoá cookie phiên admin."""
    response.delete_cookie(COOKIE_NAME, path="/", httponly=True, secure=cookie_secure(), samesite="strict")


def hash_password(password: str) -> str:
    """Băm mật khẩu bằng Argon2id; dùng cho ``vskr admin hash-password`` và tài khoản người học."""
    if not password:
        raise ValueError("Mật khẩu không được để trống.")
    if len(password) > 1024:
        raise ValueError("Mật khẩu quá dài.")
    hasher = _password_hasher()
    if hasher is None:
        raise RuntimeError("argon2-cffi chưa được cài; cài các dependency của VSKR trước.")
    return hasher.hash(password)


def login(request: Request, username: str, password: str):
    """Kiểm tra đăng nhập admin; đúng thì trả về (token phiên, token CSRF)."""
    if admin_credentials() is None:
        raise HTTPException(
            503,
            "Quản trị chưa được cấu hình. Hãy đặt VSKR_ADMIN_USER và VSKR_ADMIN_PASSWORD_HASH (argon2id).",
        )
    if not _secure_cookie_request(request):
        raise HTTPException(403, "Cookie Secure chỉ có thể tắt khi truy cập localhost.")
    ip = client_ip(request)
    retry_after = login_retry_after(ip, username)
    if retry_after is not None:
        raise HTTPException(429, "Quá nhiều lần đăng nhập thất bại.", headers={"Retry-After": str(retry_after)})
    old_token = request.cookies.get(COOKIE_NAME)
    valid = verify_login(username, password)
    if not valid:
        revoke_session(old_token)
        _record_login_failure(ip, username)
        return None
    _clear_login_failures(ip, username)
    revoke_session(old_token)
    return create_session()
