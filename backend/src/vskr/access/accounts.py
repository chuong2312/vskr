"""Tài khoản người học, phiên đăng nhập, project và lịch sử hội thoại, lưu trong SQLite (``data/accounts.sqlite3``).

Khách không có tài khoản được nhận diện bằng cookie. Id khách lưu trên đĩa là HMAC của token cookie
(``g:h:<hex>``), nên đọc dữ liệu không suy ra được cookie. Mọi giới hạn tần suất đều tính phía server.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time
import uuid
from collections import OrderedDict, deque
from contextlib import contextmanager
from pathlib import Path

from fastapi import HTTPException, Request

from . import auth
from .auth import _same_origin, _secure_cookie_request, hash_password
from ..config import data_dir, index_dir, load_config
from ..util import read_json, write_json

COOKIE_NAME = "vskr_user"
GUEST_COOKIE_NAME = "vskr_guest"
SESSION_TTL = 14 * 24 * 60 * 60
SESSION_IDLE_TTL = 7 * 24 * 60 * 60
# Hạn của danh tính khách: dùng cho cả Max-Age của cookie lẫn kiểm hạn phía server (một con số duy nhất).
GUEST_COOKIE_MAX_AGE = 30 * 24 * 60 * 60
GUEST_TOKEN_MAX_LEN = 128
GUEST_IDENTITY_MIGRATION = "guest-identities-v1"
# Chỉ có khi lúc tạo bảng guest_identities, DB đã có dữ liệu của khách cũ: token cũ được ân hạn một hạn.
GUEST_GRACE_MIGRATION = "guest-identities-grace-v1"
REGISTRATION_WINDOW = 60 * 60
REGISTRATION_LIMIT = 5
GUEST_IDENTITY_WINDOW = 60 * 60
GUEST_IDENTITY_LIMIT = 10
PROJECTS_PER_OWNER_LIMIT = 20
_registration_attempts: OrderedDict[str, deque[float]] = OrderedDict()
_registration_lock = threading.Lock()
_guest_identity_attempts: OrderedDict[str, deque[float]] = OrderedDict()
_guest_identity_lock = threading.Lock()
_guest_owner_migration_lock = threading.Lock()
_guest_owner_migrated_roots: set[str] = set()
# Tăng số này khi đổi lược đồ trong _init_schema; DB có user_version thấp hơn sẽ chạy lại khối khởi tạo (idempotent).
SCHEMA_VERSION = 1
_schema_lock = threading.Lock()
# Chỉ ghi last_seen của phiên người học khi đã trôi quá khoảng này (giống phiên admin).
LAST_SEEN_WRITE_INTERVAL = auth.LAST_SEEN_WRITE_INTERVAL


def _database_path() -> Path:
    return data_dir(load_config()) / "accounts.sqlite3"


def _init_schema(connection) -> None:
    """Tạo bảng, thêm cột còn thiếu và sửa dữ liệu cũ; chỉ chạy khi ``PRAGMA user_version`` < ``SCHEMA_VERSION``."""
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("""CREATE TABLE IF NOT EXISTS users (
        user_id TEXT PRIMARY KEY,
        username TEXT NOT NULL UNIQUE COLLATE NOCASE,
        password_hash TEXT NOT NULL,
        created_at INTEGER NOT NULL,
        disabled INTEGER NOT NULL DEFAULT 0
    )""")
    connection.execute("""CREATE TABLE IF NOT EXISTS user_sessions (
        token_hash TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
        csrf_token TEXT NOT NULL,
        created_at INTEGER NOT NULL,
        last_seen INTEGER NOT NULL
    )""")
    connection.execute("""CREATE TABLE IF NOT EXISTS conversations (
        conversation_id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
        title TEXT NOT NULL,
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL,
        source_id TEXT,
        source_type TEXT NOT NULL DEFAULT 'library'
    )""")
    columns = {row["name"] for row in connection.execute("PRAGMA table_info(conversations)")}
    if "source_id" not in columns:
        connection.execute("ALTER TABLE conversations ADD COLUMN source_id TEXT")
    if "source_type" not in columns:
        connection.execute("ALTER TABLE conversations ADD COLUMN source_type TEXT NOT NULL DEFAULT 'library'")
    if "project_id" not in columns:
        connection.execute("ALTER TABLE conversations ADD COLUMN project_id TEXT")
    if "scope_type" not in columns:
        connection.execute("ALTER TABLE conversations ADD COLUMN scope_type TEXT NOT NULL DEFAULT 'library'")
    connection.execute("""UPDATE conversations
                          SET scope_type = CASE
                            WHEN source_id IS NULL OR source_type = 'library' THEN 'library'
                            ELSE 'source'
                          END
                          WHERE scope_type IS NULL OR scope_type = ''
                             OR (source_id IS NOT NULL AND source_type != 'library'
                                 AND scope_type = 'library')""")
    connection.execute("""CREATE TABLE IF NOT EXISTS conversation_turns (
        turn_id TEXT PRIMARY KEY,
        conversation_id TEXT NOT NULL REFERENCES conversations(conversation_id) ON DELETE CASCADE,
        question TEXT NOT NULL,
        answer TEXT NOT NULL,
        found INTEGER NOT NULL,
        cited INTEGER NOT NULL,
        sources_json TEXT NOT NULL,
        created_at INTEGER NOT NULL
    )""")
    # Cờ "lời nhắc của hệ thống" (vd. khoảng quá dài) để mở lại hội thoại không thêm ghi chú "không tìm thấy".
    # Cột nullable nên cơ sở dữ liệu cũ vẫn mở được; dòng cũ có NULL, đọc ra là False.
    turn_columns = {row["name"] for row in connection.execute("PRAGMA table_info(conversation_turns)")}
    if "notice" not in turn_columns:
        connection.execute("ALTER TABLE conversation_turns ADD COLUMN notice INTEGER")
    # Danh sách diễn biến từng phần (JSON) của câu hỏi theo khoảng thời gian; nullable để DB cũ vẫn mở được.
    if "part_summaries_json" not in turn_columns:
        connection.execute("ALTER TABLE conversation_turns ADD COLUMN part_summaries_json TEXT")
    # Đánh giá 👍/👎 của người học cho từng lượt trả lời. Không lưu IP hay ghi chú; xoá theo lượt (và theo
    # hội thoại) nhờ ON DELETE CASCADE. Mỗi lượt chỉ giữ lựa chọn cuối cùng.
    connection.execute("""CREATE TABLE IF NOT EXISTS answer_feedback (
        turn_id TEXT PRIMARY KEY REFERENCES conversation_turns(turn_id) ON DELETE CASCADE,
        rating INTEGER NOT NULL CHECK (rating IN (-1, 1)),
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL
    )""")
    connection.execute("""CREATE TABLE IF NOT EXISTS projects (
        project_id TEXT PRIMARY KEY,
        owner_id TEXT NOT NULL,
        name TEXT NOT NULL,
        created_at INTEGER NOT NULL
    )""")
    connection.execute("""CREATE TABLE IF NOT EXISTS ingest_usage (
        usage_id INTEGER PRIMARY KEY AUTOINCREMENT,
        owner_id TEXT NOT NULL,
        created_at INTEGER NOT NULL
    )""")
    connection.execute("""CREATE TABLE IF NOT EXISTS guest_identities (
        owner_id TEXT PRIMARY KEY,
        first_seen INTEGER NOT NULL,
        last_seen INTEGER NOT NULL
    )""")
    connection.execute("""CREATE TABLE IF NOT EXISTS schema_migrations (
        version TEXT PRIMARY KEY,
        applied_at INTEGER NOT NULL
    )""")
    # Mốc bắt đầu kiểm hạn danh tính khách, ghi một lần. Token phát trước mốc chỉ được ân hạn (tới mốc + một
    # hạn) khi DB đã có dữ liệu của khách cũ; DB cài mới không có token cũ nên không cần ân hạn.
    if connection.execute("SELECT 1 FROM schema_migrations WHERE version = ?",
                          (GUEST_IDENTITY_MIGRATION,)).fetchone() is None:
        started = int(time.time())
        legacy = connection.execute(
            "SELECT 1 FROM projects WHERE owner_id LIKE 'g:%' UNION SELECT 1 FROM ingest_usage WHERE owner_id LIKE 'g:%' LIMIT 1"
        ).fetchone()
        connection.execute("INSERT OR IGNORE INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                           (GUEST_IDENTITY_MIGRATION, started))
        if legacy is not None:
            connection.execute("INSERT OR IGNORE INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                               (GUEST_GRACE_MIGRATION, started))
    connection.execute(f"PRAGMA user_version = {int(SCHEMA_VERSION)}")
    connection.commit()


@contextmanager
def _connect():
    path = _database_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=10)
    connection.row_factory = sqlite3.Row
    try:
        # Thiết lập theo từng kết nối nên chạy mỗi lần mở.
        connection.execute("PRAGMA foreign_keys=ON")
        if connection.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_VERSION:
            with _schema_lock:
                if connection.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_VERSION:
                    _init_schema(connection)
        connection.commit()
        yield connection
        connection.commit()
    finally:
        connection.close()


def check_registration_rate(ip: str, now: float | None = None) -> None:
    """Giới hạn số lần đăng ký từ một IP trong ``REGISTRATION_WINDOW``; vượt thì báo 429 kèm Retry-After."""
    now = time.time() if now is None else now
    with _registration_lock:
        attempts = _registration_attempts.setdefault(ip, deque())
        _registration_attempts.move_to_end(ip)
        while attempts and now - attempts[0] >= REGISTRATION_WINDOW:
            attempts.popleft()
        if len(attempts) >= REGISTRATION_LIMIT:
            retry_after = max(1, int(attempts[0] + REGISTRATION_WINDOW - now + 0.999))
            raise HTTPException(429, "Đã tạo quá nhiều yêu cầu đăng ký. Hãy thử lại sau.",
                                headers={"Retry-After": str(retry_after)})
        attempts.append(now)
        while len(_registration_attempts) > 10_000:
            _registration_attempts.popitem(last=False)


def check_guest_identity_rate(ip: str, now: float | None = None) -> None:
    """Giới hạn số danh tính khách mới tạo từ một IP; vượt thì báo 429 kèm Retry-After."""
    now = time.time() if now is None else now
    with _guest_identity_lock:
        attempts = _guest_identity_attempts.setdefault(ip, deque())
        _guest_identity_attempts.move_to_end(ip)
        while attempts and now - attempts[0] >= GUEST_IDENTITY_WINDOW:
            attempts.popleft()
        if len(attempts) >= GUEST_IDENTITY_LIMIT:
            retry_after = max(1, int(attempts[0] + GUEST_IDENTITY_WINDOW - now + 0.999))
            raise HTTPException(429, "Đã tạo quá nhiều danh tính khách. Hãy thử lại sau.",
                                headers={"Retry-After": str(retry_after)})
        attempts.append(now)
        while len(_guest_identity_attempts) > 10_000:
            _guest_identity_attempts.popitem(last=False)


def reserve_ingest_job(owner_id: str, max_jobs_per_day: int, now: int | None = None) -> int:
    """Giữ một suất trong hạn mức tác vụ mỗi ngày (24 giờ trượt) của chủ sở hữu; hết suất thì báo 429.

    Trả về id suất, để hoàn lại bằng ``release_ingest_job`` nếu tác vụ không được tạo.
    """
    now = int(time.time()) if now is None else int(now)
    cutoff = now - 24 * 60 * 60
    with _connect() as db:
        db.execute("DELETE FROM ingest_usage WHERE created_at < ?", (cutoff,))
        count = db.execute(
            "SELECT COUNT(*) FROM ingest_usage WHERE owner_id = ? AND created_at >= ?",
            (owner_id, cutoff),
        ).fetchone()[0]
        if count >= max_jobs_per_day:
            raise HTTPException(429, "Bạn đã đạt giới hạn số tác vụ trong ngày.")
        cursor = db.execute(
            "INSERT INTO ingest_usage(owner_id, created_at) VALUES (?, ?)",
            (owner_id, now),
        )
        return int(cursor.lastrowid)


def release_ingest_job(owner_id: str, usage_id: int) -> bool:
    """Hoàn lại một suất đã giữ bằng ``reserve_ingest_job``; trả về True nếu có xoá."""
    with _connect() as db:
        cursor = db.execute(
            "DELETE FROM ingest_usage WHERE usage_id = ? AND owner_id = ?",
            (usage_id, owner_id),
        )
    return bool(cursor.rowcount)


def register(username: str, password: str):
    """Tạo tài khoản người học: tên đăng nhập hoặc email, mật khẩu ít nhất 8 ký tự, băm bằng Argon2id."""
    username = username.strip()
    if "@" in username:
        if len(username) > 254 or username.count("@") != 1 or username.startswith("@"):
            raise HTTPException(422, "Email không hợp lệ.")
    elif not 3 <= len(username) <= 64 or not all(ch.isalnum() or ch in "._-" for ch in username):
        raise HTTPException(422, "Tên tài khoản không hợp lệ.")
    if len(password) < 8 or len(password) > 1024:
        raise HTTPException(422, "Mật khẩu cần ít nhất 8 ký tự.")
    user_id = uuid.uuid4().hex
    try:
        with _connect() as db:
            db.execute("INSERT INTO users(user_id, username, password_hash, created_at) VALUES (?, ?, ?, ?)",
                       (user_id, username, hash_password(password), int(time.time())))
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409, "Tên tài khoản đã được dùng.") from exc
    return {"user_id": user_id, "username": username}


def create_session(username: str, password: str):
    """Đăng nhập người học; trả về (token phiên, thông tin người dùng kèm token CSRF).

    Sai tên và sai mật khẩu nhận cùng một thông báo lỗi. Trong DB chỉ lưu hash của token.
    """
    with _connect() as db:
        row = db.execute("SELECT * FROM users WHERE username = ? COLLATE NOCASE", (username.strip(),)).fetchone()
        # Chỉ kiểm tra Argon2 với tài khoản có thật; tên không tồn tại vẫn nhận cùng một thông báo lỗi.
        valid = False
        if row is not None:
            from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
            from .auth import _password_hasher
            try:
                valid = _password_hasher().verify(row["password_hash"], password)
            except (VerifyMismatchError, VerificationError, InvalidHashError, ValueError):
                valid = False
        if not row or not valid or row["disabled"]:
            raise HTTPException(401, "Sai tên đăng nhập hoặc mật khẩu.")
        token = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)
        now = int(time.time())
        db.execute("INSERT INTO user_sessions VALUES (?, ?, ?, ?, ?)",
                   (_token_hash(token), row["user_id"], csrf, now, now))
        return token, {"user_id": row["user_id"], "username": row["username"], "csrf_token": csrf}


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _guest_owner_key(root: Path) -> bytes:
    path = root / ".guest-owner-key"
    root.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        key = path.read_bytes()
    else:
        key = secrets.token_bytes(32)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(key)
            handle.flush()
            os.fsync(handle.fileno())
    if len(key) != 32:
        raise RuntimeError(f"Invalid guest owner key at {path}")
    return key


def _hashed_guest_owner(owner_id: str, key: bytes) -> str:
    if not owner_id.startswith("g:") or owner_id.startswith("g:h:"):
        return owner_id
    digest = hmac.new(key, owner_id[2:].encode("utf-8"), hashlib.sha256).hexdigest()
    return f"g:h:{digest}"


def _migrate_owner_fields(path: Path, key: bytes) -> None:
    if not path.is_file():
        return
    value = read_json(path)
    changed = False
    records = value if isinstance(value, list) else [value]
    for record in records:
        if not isinstance(record, dict):
            continue
        for field in ("owner", "owner_id"):
            owner_id = record.get(field)
            if isinstance(owner_id, str):
                replacement = _hashed_guest_owner(owner_id, key)
                if replacement != owner_id:
                    record[field] = replacement
                    changed = True
    if changed:
        write_json(path, value)


def _migrate_legacy_visibility(path: Path, legacy_owners_by_id: dict[str, set[str]]) -> None:
    if not path.is_file():
        return
    meta = read_json(path)
    if not isinstance(meta, dict) or "visibility" in meta:
        return
    source_id = meta.get("video_id") or meta.get("document_id") or path.parent.name
    owners = legacy_owners_by_id.get(source_id, set())
    owner = meta.get("owner") or meta.get("owner_id")
    if not owner and len(owners) == 1:
        meta["owner_id"] = next(iter(owners))
        owner = meta["owner_id"]
    meta["visibility"] = "private" if owner or owners else "public"
    write_json(path, meta)


def migrate_legacy_guest_owners() -> None:
    """Chạy một lần cho mỗi thư mục dữ liệu: đặt quyền xem cho học liệu cũ và băm HMAC các id khách cũ.

    Cập nhật ``meta.json`` của video/tài liệu, ``chunks.json`` và các bảng projects/ingest_usage
    (``g:...`` thành ``g:h:...``). Mỗi bước được ghi vào ``schema_migrations`` để không chạy lại.
    """
    root = data_dir(load_config())
    root_key = str(root.resolve())
    with _guest_owner_migration_lock:
        if root_key in _guest_owner_migrated_roots:
            return
        key = _guest_owner_key(root)
        with _connect() as db:
            applied = db.execute(
                "SELECT 1 FROM schema_migrations WHERE version = 'guest-owner-hmac-v1'"
            ).fetchone()
            visibility_applied = db.execute(
                "SELECT 1 FROM schema_migrations WHERE version = 'legacy-visibility-v1'"
            ).fetchone()
        if not visibility_applied:
            chunks_path = index_dir(load_config()) / "chunks.json"
            chunks = read_json(chunks_path) if chunks_path.is_file() else []
            legacy_owners_by_id = {}
            for chunk in chunks if isinstance(chunks, list) else []:
                if not isinstance(chunk, dict):
                    continue
                source_id = chunk.get("video_id") or chunk.get("document_id")
                owner_id = chunk.get("owner_id")
                if isinstance(source_id, str) and isinstance(owner_id, str) and owner_id:
                    legacy_owners_by_id.setdefault(source_id, set()).add(owner_id)
            for pattern in ("videos/*/meta.json", "documents/*/meta.json"):
                for path in root.glob(pattern):
                    _migrate_legacy_visibility(path, legacy_owners_by_id)
            with _connect() as db:
                db.execute(
                    "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                    ("legacy-visibility-v1", int(time.time())),
                )
        if applied:
            _guest_owner_migrated_roots.add(root_key)
            return

        for pattern in ("videos/*/meta.json", "documents/*/meta.json"):
            for path in root.glob(pattern):
                _migrate_owner_fields(path, key)
        _migrate_owner_fields(index_dir(load_config()) / "chunks.json", key)

        with _connect() as db:
            for table in ("projects", "ingest_usage"):
                owners = [row[0] for row in db.execute(f"SELECT DISTINCT owner_id FROM {table}")]
                for owner_id in owners:
                    replacement = _hashed_guest_owner(owner_id, key)
                    if replacement != owner_id:
                        db.execute(f"UPDATE {table} SET owner_id = ? WHERE owner_id = ?",
                                   (replacement, owner_id))
            db.execute(
                "INSERT INTO schema_migrations(version, applied_at) VALUES (?, ?)",
                ("guest-owner-hmac-v1", int(time.time())),
            )
        _guest_owner_migrated_roots.add(root_key)


def guest_owner_id(token: str) -> str:
    """Id chủ sở hữu của khách: HMAC-SHA256 của token cookie (``g:h:<hex>``), nên dữ liệu trên đĩa không chứa token."""
    migrate_legacy_guest_owners()
    root = data_dir(load_config())
    digest = hmac.new(_guest_owner_key(root), token.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"g:h:{digest}"


def guest_identity_status(token: str, now: float | None = None) -> str | None:
    """Trạng thái phía server của danh tính khách: ``"known"``, ``"grace"`` hoặc ``None`` (quá hạn, không hợp lệ). Chỉ đọc.

    Hạn **trượt**, khớp với trình duyệt: route khách nào đặt lại cookie (``set_guest_cookie``) cũng đặt
    ``Max-Age = GUEST_COOKIE_MAX_AGE`` và gọi ``register_guest_identity`` để cập nhật ``last_seen``. Vì vậy server
    coi token hết hạn khi quá ``GUEST_COOKIE_MAX_AGE`` giây kể từ lần cookie được đặt lại gần nhất, đúng lúc
    trình duyệt bỏ cookie. Route chỉ đọc không gia hạn.

    ``"grace"``: token chưa có bản ghi nhưng còn trong thời gian ân hạn. Chỉ có khi lúc tạo bảng, DB đã có dữ liệu của
    khách cũ (``GUEST_GRACE_MIGRATION``), và kéo dài tới mốc đó cộng một hạn. Nơi gọi coi token loại này như danh tính
    mới (tính vào giới hạn tạo danh tính theo IP), nên token tự chọn không ghi được bản ghi không giới hạn. Sau mốc
    đó, token lạ là ``None``: token cũ bị sao chép không dùng được mãi. Chỉ so owner id (HMAC), không lưu token thô.
    """
    if not token or len(token) > GUEST_TOKEN_MAX_LEN:
        return None
    now = int(time.time() if now is None else now)
    owner = guest_owner_id(token)  # tính trước khi mở kết nối: hàm này có thể tự mở kết nối khác để chạy migration
    with _connect() as db:
        row = db.execute("SELECT last_seen FROM guest_identities WHERE owner_id = ?", (owner,)).fetchone()
        if row is not None:
            return "known" if now - int(row["last_seen"]) <= GUEST_COOKIE_MAX_AGE else None
        grace = db.execute("SELECT applied_at FROM schema_migrations WHERE version = ?",
                           (GUEST_GRACE_MIGRATION,)).fetchone()
        return "grace" if grace is not None and now <= int(grace["applied_at"]) + GUEST_COOKIE_MAX_AGE else None


def guest_identity_valid(token: str, now: float | None = None) -> bool:
    """Danh tính khách còn dùng được không (đã biết và còn hạn, hoặc còn ân hạn); xem ``guest_identity_status``."""
    return guest_identity_status(token, now) is not None


def register_guest_identity(token: str, now: float | None = None) -> None:
    """Ghi hoặc gia hạn danh tính khách khi cookie được phát hay đặt lại; dọn luôn các bản ghi đã quá hạn.

    Chỉ gọi từ ``set_guest_cookie``. Route chỉ đọc và token lạ không tạo bản ghi nên bảng không phình theo số request.
    """
    now = int(time.time() if now is None else now)
    owner = guest_owner_id(token)  # tính trước khi mở kết nối (xem guest_identity_valid)
    with _connect() as db:
        db.execute("DELETE FROM guest_identities WHERE last_seen < ?", (now - GUEST_COOKIE_MAX_AGE,))
        db.execute("""INSERT INTO guest_identities (owner_id, first_seen, last_seen) VALUES (?, ?, ?)
                      ON CONFLICT(owner_id) DO UPDATE SET last_seen = excluded.last_seen
                      WHERE excluded.last_seen > guest_identities.last_seen""", (owner, now, now))


def get_session(token: str | None, *, touch=True):
    """Phiên người học còn hiệu lực ứng với token, hoặc None nếu tài khoản bị khoá hay phiên đã hết hạn."""
    if not token:
        return None
    now = int(time.time())
    with _connect() as db:
        row = db.execute("""SELECT s.*, u.username, u.disabled FROM user_sessions s
                          JOIN users u USING(user_id) WHERE s.token_hash = ?""", (_token_hash(token),)).fetchone()
        if not row:
            return None
        if (row["disabled"] or now - row["created_at"] >= SESSION_TTL
                or now - row["last_seen"] >= SESSION_IDLE_TTL):
            db.execute("DELETE FROM user_sessions WHERE token_hash = ?", (_token_hash(token),))
            return None
        if touch and now - row["last_seen"] >= LAST_SEEN_WRITE_INTERVAL:
            db.execute("UPDATE user_sessions SET last_seen = ? WHERE token_hash = ?", (now, _token_hash(token)))
        return {"user_id": row["user_id"], "username": row["username"], "csrf_token": row["csrf_token"]}


def list_users():
    """Danh sách tài khoản người học cho admin, mới nhất trước."""
    with _connect() as db:
        return [dict(row) for row in db.execute(
            "SELECT user_id, username, created_at, disabled FROM users ORDER BY created_at DESC"
        )]


def _project_row(row):
    return {"project_id": row["project_id"], "name": row["name"],
            "created_at": row["created_at"]}


def list_projects(owner_id: str):
    """Các project của một chủ sở hữu, theo thứ tự tạo."""
    with _connect() as db:
        rows = db.execute(
            "SELECT project_id, name, owner_id, created_at FROM projects "
            "WHERE owner_id = ? ORDER BY created_at, project_id", (owner_id,)
        ).fetchall()
    return [_project_row(row) for row in rows]


def create_project(owner_id: str, name: str):
    """Tạo project mới (tên 1–120 ký tự); vượt ``PROJECTS_PER_OWNER_LIMIT`` thì báo 429."""
    name = " ".join(str(name or "").split())
    if not name or len(name) > 120:
        raise HTTPException(422, "Tên project cần từ 1 đến 120 ký tự.")
    project_id = uuid.uuid4().hex
    created_at = int(time.time())
    with _connect() as db:
        db.execute("BEGIN IMMEDIATE")
        count = db.execute("SELECT COUNT(*) FROM projects WHERE owner_id = ?", (owner_id,)).fetchone()[0]
        if count >= PROJECTS_PER_OWNER_LIMIT:
            raise HTTPException(429, "Bạn đã đạt giới hạn số project.")
        db.execute("INSERT INTO projects(project_id, owner_id, name, created_at) VALUES (?, ?, ?, ?)",
                   (project_id, owner_id, name, created_at))
    return {"project_id": project_id, "name": name, "created_at": created_at}


def get_project(owner_id: str, project_id: str | None):
    """Project của đúng chủ sở hữu; thiếu id thì 422, không tìm thấy hoặc của người khác thì 404."""
    if not project_id:
        raise HTTPException(422, "project_id là bắt buộc.")
    with _connect() as db:
        row = db.execute(
            "SELECT project_id, name, owner_id, created_at FROM projects "
            "WHERE project_id = ? AND owner_id = ?", (project_id, owner_id)
        ).fetchone()
    if not row:
        raise HTTPException(404, "Không tìm thấy project.")
    return _project_row(row)


def get_or_create_default_project(owner_id: str):
    """Project đầu tiên của chủ sở hữu; tạo mới nếu chưa có."""
    with _connect() as db:
        row = db.execute(
            "SELECT project_id, name, owner_id, created_at FROM projects "
            "WHERE owner_id = ? ORDER BY created_at, project_id LIMIT 1", (owner_id,)
        ).fetchone()
        if row:
            return _project_row(row)
        project_id = uuid.uuid4().hex
        created_at = int(time.time())
        db.execute("INSERT INTO projects(project_id, owner_id, name, created_at) VALUES (?, ?, ?, ?)",
                   (project_id, owner_id, "Mặc định", created_at))
        return {"project_id": project_id, "name": "Mặc định", "created_at": created_at}


def set_user_disabled(user_id: str, disabled: bool):
    """Khoá hoặc mở khoá tài khoản; khoá thì xoá luôn mọi phiên của tài khoản đó."""
    with _connect() as db:
        cursor = db.execute("UPDATE users SET disabled = ? WHERE user_id = ?", (int(disabled), user_id))
        if not cursor.rowcount:
            raise HTTPException(404, "Không tìm thấy tài khoản.")
        if disabled:
            db.execute("DELETE FROM user_sessions WHERE user_id = ?", (user_id,))


def _conversation_scope(source_id: str | None, source_type: str, scope_type: str | None = None):
    scope_type = scope_type or ("library" if source_type == "library" else "source")
    if scope_type not in {"source", "library"}:
        raise HTTPException(422, "Phạm vi cuộc trò chuyện không hợp lệ.")
    if scope_type == "library":
        return scope_type, None
    if not source_id or source_type == "library":
        raise HTTPException(422, "Hội thoại theo nguồn cần source_id.")
    return scope_type, source_id


def create_conversation(user_id: str, title: str, source_id: str | None, source_type: str,
                        project_id: str | None = None, scope_type: str | None = None):
    """Tạo cuộc trò chuyện mới gắn với một nguồn: video, tài liệu hoặc cả thư viện."""
    if source_type not in {"video", "document", "library"}:
        raise HTTPException(422, "Loại nguồn không hợp lệ.")
    scope_type, source_id = _conversation_scope(source_id, source_type, scope_type)
    now = int(time.time())
    conversation_id = uuid.uuid4().hex
    title = " ".join(title.split())[:72] or "Cuộc trò chuyện mới"
    with _connect() as db:
        db.execute("""INSERT INTO conversations
                   (conversation_id, user_id, title, created_at, updated_at, source_id, source_type, scope_type, project_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                   (conversation_id, user_id, title, now, now, source_id, source_type, scope_type, project_id))
    return {"conversation_id": conversation_id, "title": title, "source_id": source_id,
            "source_type": source_type, "scope_type": scope_type, "project_id": project_id}


def save_exchange(user_id: str, conversation_id: str | None, question: str, result: dict,
                  *, source_id: str | None = None, source_type: str = "library",
                  project_id: str | None = None, scope_type: str | None = None):
    """Lưu một lượt hỏi đáp; chưa có cuộc trò chuyện thì tạo mới, tiêu đề lấy từ câu hỏi.

    Không cho đổi nguồn của cuộc trò chuyện đã có (409). Trả về ``{"conversation_id", "turn_id"}``.
    """
    now = int(time.time())
    scope_type, source_id = _conversation_scope(source_id, source_type, scope_type)
    with _connect() as db:
        if conversation_id:
            row = db.execute("SELECT source_id, source_type, scope_type, project_id FROM conversations WHERE conversation_id = ? AND user_id = ?",
                             (conversation_id, user_id)).fetchone()
            if not row:
                raise HTTPException(404, "Không tìm thấy cuộc trò chuyện.")
            if (row["source_id"] != source_id or row["source_type"] != source_type
                    or row["scope_type"] != scope_type):
                raise HTTPException(409, "Nguồn của cuộc trò chuyện không thể thay đổi.")
            project_id = row["project_id"]
        else:
            conversation_id = uuid.uuid4().hex
            title = " ".join(question.split())[:72] or "Cuộc trò chuyện mới"
            db.execute("""INSERT INTO conversations
                       (conversation_id, user_id, title, created_at, updated_at, source_id, source_type, scope_type, project_id)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                       (conversation_id, user_id, title, now, now, source_id, source_type, scope_type, project_id))
        turn_id = uuid.uuid4().hex
        part_summaries = result.get("part_summaries")
        part_summaries_json = json.dumps(part_summaries, ensure_ascii=False) if part_summaries else None
        db.execute("""INSERT INTO conversation_turns
                   (turn_id, conversation_id, question, answer, found, cited, sources_json, created_at, notice, part_summaries_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                   (turn_id, conversation_id, question, result["answer"],
                    int(bool(result.get("found"))), int(bool(result.get("cited"))),
                    json.dumps(result.get("sources", []), ensure_ascii=False), now,
                    1 if result.get("notice") else None, part_summaries_json))
        db.execute("UPDATE conversations SET updated_at = ? WHERE conversation_id = ?", (now, conversation_id))
    return {"conversation_id": conversation_id, "turn_id": turn_id}


def list_conversations(user_id: str, project_id: str | None = None):
    """Các cuộc trò chuyện của người dùng (lọc theo project nếu có), mới cập nhật trước, kèm số lượt."""
    with _connect() as db:
        query = """SELECT c.conversation_id, c.title, c.created_at,
                   c.updated_at, c.source_id, c.source_type, c.scope_type, c.project_id, COUNT(t.turn_id) AS turn_count
                   FROM conversations c LEFT JOIN conversation_turns t USING(conversation_id)
                   WHERE c.user_id = ?"""
        params: list[str] = [user_id]
        if project_id:
            query += " AND c.project_id = ?"
            params.append(project_id)
        query += " GROUP BY c.conversation_id ORDER BY c.updated_at DESC"
        return [dict(row) for row in db.execute(query, params)]


def get_conversation(user_id: str, conversation_id: str):
    """Một cuộc trò chuyện của đúng người dùng, kèm các lượt hỏi đáp; không có thì 404."""
    with _connect() as db:
        conversation = db.execute("""SELECT conversation_id, title, created_at, updated_at, source_id, source_type, scope_type, project_id
                                   FROM conversations
                                   WHERE conversation_id = ? AND user_id = ?""",
                                  (conversation_id, user_id)).fetchone()
        if not conversation:
            raise HTTPException(404, "Không tìm thấy cuộc trò chuyện.")
        turns = db.execute("""SELECT t.turn_id, t.question, t.answer, t.found, t.cited, t.sources_json, t.created_at,
                                    t.notice, t.part_summaries_json, f.rating
                            FROM conversation_turns t LEFT JOIN answer_feedback f USING(turn_id)
                            WHERE t.conversation_id = ? ORDER BY t.created_at, t.rowid""",
                           (conversation_id,)).fetchall()
        return {**dict(conversation), "source_deleted": False, "turns": [
            {"turn_id": row["turn_id"], "rating": row["rating"] or 0,
             "question": row["question"], "answer": row["answer"], "found": bool(row["found"]),
             "cited": bool(row["cited"]), "sources": json.loads(row["sources_json"]), "created_at": row["created_at"],
             **({"notice": True} if row["notice"] else {}),
             **({"part_summaries": json.loads(row["part_summaries_json"])}
                if row["part_summaries_json"] is not None else {})}
            for row in turns
        ]}


def set_feedback(user_id: str, turn_id: str, rating: int) -> int:
    """Đặt đánh giá 👍 (1) / 👎 (-1) cho một lượt của chính người dùng; 0 là bỏ chọn (xoá dòng).

    Lượt không tồn tại hoặc của người khác thì 404 (cùng thông báo, không lộ lượt có tồn tại hay không).
    Mỗi lượt chỉ giữ một dòng, lần chọn sau ghi đè lần trước. Trả về rating đang lưu (0 nếu không có).
    """
    if rating not in (-1, 0, 1):
        raise HTTPException(422, "Đánh giá không hợp lệ.")
    now = int(time.time())
    with _connect() as db:
        owned = db.execute("""SELECT 1 FROM conversation_turns t JOIN conversations c USING(conversation_id)
                            WHERE t.turn_id = ? AND c.user_id = ?""", (turn_id, user_id)).fetchone()
        if not owned:
            raise HTTPException(404, "Không tìm thấy câu trả lời.")
        if rating == 0:
            db.execute("DELETE FROM answer_feedback WHERE turn_id = ?", (turn_id,))
        else:
            db.execute("""INSERT INTO answer_feedback (turn_id, rating, created_at, updated_at)
                       VALUES (?, ?, ?, ?)
                       ON CONFLICT(turn_id) DO UPDATE SET rating = excluded.rating, updated_at = excluded.updated_at""",
                       (turn_id, rating, now, now))
    return rating


def list_feedback(rating: int, limit: int | None = 50, offset: int = 0) -> dict:
    """Các lượt bị đánh giá ``rating`` (1 hoặc -1) cho trang admin và script xuất nháp, mới nhất trước.

    Chỉ trả câu hỏi, câu trả lời, nguồn rút gọn và ngày đánh giá; cố ý KHÔNG trả user_id, conversation_id hay
    turn_id để admin không biết ai đã bấm. Thời điểm chỉ lấy tới ngày (``rated_on``, giờ máy chủ), vì giờ phút
    giây có thể đối chiếu với lúc một người học đang dùng mà đoán ra người bấm. ``limit=None`` là lấy hết.
    """
    if rating not in (-1, 1):
        raise HTTPException(422, "Đánh giá không hợp lệ.")
    with _connect() as db:
        total = db.execute("SELECT COUNT(*) FROM answer_feedback WHERE rating = ?", (rating,)).fetchone()[0]
        query = """SELECT t.question, t.answer, t.found, t.sources_json, f.rating, f.updated_at
                   FROM answer_feedback f JOIN conversation_turns t USING(turn_id)
                   WHERE f.rating = ? ORDER BY f.updated_at DESC, f.rowid DESC"""
        params: list[int] = [rating]
        if limit is not None:
            query += " LIMIT ? OFFSET ?"
            params += [limit, offset]
        rows = db.execute(query, params).fetchall()
    items = []
    for row in rows:
        sources = [{key: source[key] for key in ("n", "source_type", "title", "label") if key in source}
                   for source in json.loads(row["sources_json"])]
        items.append({"question": row["question"], "answer": row["answer"], "found": bool(row["found"]),
                      "sources": sources, "rating": row["rating"],
                      "rated_on": time.strftime("%Y-%m-%d", time.localtime(row["updated_at"]))})
    return {"total": total, "items": items}


def rename_conversation(user_id: str, conversation_id: str, title: str):
    """Đổi tên cuộc trò chuyện (tối đa 72 ký tự)."""
    title = " ".join(title.split())
    if not title:
        raise HTTPException(422, "Tên cuộc trò chuyện không được để trống.")
    if len(title) > 72:
        raise HTTPException(422, "Tên cuộc trò chuyện tối đa 72 ký tự.")
    with _connect() as db:
        cursor = db.execute(
            "UPDATE conversations SET title = ?, updated_at = ? WHERE conversation_id = ? AND user_id = ?",
            (title, int(time.time()), conversation_id, user_id),
        )
        if not cursor.rowcount:
            raise HTTPException(404, "Không tìm thấy cuộc trò chuyện.")
    return {"conversation_id": conversation_id, "title": title}


def delete_conversation(user_id: str, conversation_id: str):
    """Xoá cuộc trò chuyện của người dùng; không có thì 404."""
    with _connect() as db:
        cursor = db.execute("DELETE FROM conversations WHERE conversation_id = ? AND user_id = ?",
                            (conversation_id, user_id))
        if not cursor.rowcount:
            raise HTTPException(404, "Không tìm thấy cuộc trò chuyện.")


def require_user(request: Request):
    """Dependency yêu cầu người học đã đăng nhập.

    Cookie phải an toàn (403), phiên phải hợp lệ (401); request ghi phải cùng origin và có đúng token
    CSRF (403).
    """
    if not _secure_cookie_request(request):
        raise HTTPException(403, "Cookie bảo mật chỉ có thể tắt khi truy cập localhost.")
    session = get_session(request.cookies.get(COOKIE_NAME))
    if not session:
        raise HTTPException(401, "Cần đăng nhập người học.")
    if request.method.upper() not in {"GET", "HEAD"}:
        csrf = request.headers.get("x-csrf-token", "")
        if not _same_origin(request) or not csrf or not hmac.compare_digest(csrf, session["csrf_token"]):
            raise HTTPException(403, "Yêu cầu CSRF không hợp lệ.")
    request.state.user = session
    return session


def optional_learner_or_admin(request: Request):
    """Người học hoặc admin đã đăng nhập; không có thì trả về khách, chỉ xem được phần dùng chung.

    Khách chưa có cookie được cấp token mới, lưu tạm ở ``request.state.new_guest_token`` để route đặt cookie.
    """
    user_token = request.cookies.get(COOKIE_NAME)
    if user_token and get_session(user_token) is not None:
        # Phiên tài khoản hợp lệ vẫn phải qua kiểm tra CSRF và cookie an toàn.
        return require_user(request)

    admin_token = request.cookies.get(auth.COOKIE_NAME)
    if admin_token and auth.get_session(admin_token) is not None:
        try:
            return {"admin": True, **auth.validate_admin_request(request)}
        except HTTPException as exc:
            if exc.status_code not in (401, 404):
                raise

    guest = request.cookies.get(GUEST_COOKIE_NAME)
    status = guest_identity_status(guest) if guest else None
    if status is None:
        # Không có cookie, cookie sai định dạng hoặc quá hạn phía server: coi như khách mới. Token mới chỉ được
        # ghi vào DB khi route thật sự phát cookie (set_guest_cookie), nên request chỉ đọc không để lại bản ghi.
        guest = secrets.token_urlsafe(32)
        request.state.new_guest_token = guest
    elif status == "grace":
        # Token cũ trong thời gian ân hạn: giữ nguyên token nhưng tính như danh tính mới (giới hạn theo IP).
        request.state.new_guest_token = guest
    return {"guest": True, "user_id": None, "owner": guest_owner_id(guest), "guest_token": guest}


def require_learner_or_guest(request: Request):
    """Người học hoặc khách (dùng cho route thêm nội dung); admin bị từ chối với 403."""
    user = optional_learner_or_admin(request)
    if user.get("admin"):
        raise HTTPException(403, "Tài khoản quản trị không thể thêm nội dung.")
    return user


def revoke_session(token: str | None):
    """Xoá phiên người học (đăng xuất)."""
    if token:
        with _connect() as db:
            db.execute("DELETE FROM user_sessions WHERE token_hash = ?", (_token_hash(token),))


def set_cookie(response, token: str):
    """Đặt cookie phiên người học: HttpOnly, SameSite=Strict, Secure theo cấu hình."""
    from .auth import cookie_secure
    response.set_cookie(COOKIE_NAME, token, max_age=SESSION_TTL, httponly=True,
                        secure=cookie_secure(), samesite="strict", path="/")


def set_guest_cookie(response, token: str):
    """Đặt cookie khách (``GUEST_COOKIE_MAX_AGE``, trượt theo mỗi lần gọi): HttpOnly, SameSite=Strict, Secure theo cấu hình."""
    from .auth import cookie_secure
    register_guest_identity(token)  # server gia hạn đúng lúc trình duyệt được đặt lại Max-Age
    response.set_cookie(GUEST_COOKIE_NAME, token, max_age=GUEST_COOKIE_MAX_AGE,
                        httponly=True, secure=cookie_secure(), samesite="strict", path="/")


def clear_cookie(response):
    """Xoá cookie phiên người học."""
    from .auth import cookie_secure
    response.delete_cookie(COOKIE_NAME, path="/", httponly=True,
                           secure=cookie_secure(), samesite="strict")
