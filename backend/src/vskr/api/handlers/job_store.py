"""Lưu trạng thái job vào SQLite (``<data_dir>/jobs.sqlite3``) để không mất khi khởi động lại server.

``runtime._jobs`` vẫn là bộ nhớ đệm đang dùng; mỗi lần job đổi trạng thái thì module này ghi lại cả bản
ghi (kể cả các trường nội bộ bắt đầu bằng ``_``). Mỗi thao tác mở kết nối riêng và đóng ngay, không lồng
nhau. Khi server khởi động, job đang chờ hoặc đang chạy được đổi sang lỗi (không chạy tiếp job dở); job đang
xoá dở cũng thành lỗi nhưng không được thử lại (thử lại sẽ tải lại thứ admin đang muốn xoá), chỉ xoá lại được.
File DB có quyền 0600 vì chứa URL và đường dẫn nguồn.
"""
import json
import logging
import os
import sqlite3

from ...config import data_dir, load_config

RESTART_ERROR = "ServerRestarted"
RESTART_MESSAGE = "Server đã khởi động lại khi job đang chạy; bấm Thử lại."
DELETE_INTERRUPTED_ERROR = "DeleteInterrupted"
DELETE_INTERRUPTED_MESSAGE = "Server đã khởi động lại khi đang xoá tác vụ này; bấm Xoá để xoá nốt."
# Nguồn (YouTube) từ chối cho tải: ``message`` của job đã là lời giải thích tiếng Việt cho người dùng
# (``pipeline.ingest.explain_download_error``), nên không bị thay bằng thông báo chung.
SOURCE_REFUSED_ERROR = "SourceRefused"


def _connect() -> sqlite3.Connection:
    root = data_dir(load_config())
    root.mkdir(parents=True, exist_ok=True)
    path = root / "jobs.sqlite3"
    if not path.exists():
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
    conn = sqlite3.connect(path, timeout=10)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS jobs ("
        "seq INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT UNIQUE NOT NULL, owner_id TEXT, "
        "status TEXT, phase TEXT, created_at TEXT, data TEXT NOT NULL)"
    )
    return conn


def save_job(job: dict) -> None:
    """Ghi (thêm hoặc cập nhật) một job. Lỗi ghi chỉ ghi log để không làm hỏng việc đang chạy."""
    try:
        data = json.dumps(job, ensure_ascii=False, default=str)
        conn = _connect()
        try:
            with conn:
                cur = conn.execute(
                    "UPDATE jobs SET owner_id = ?, status = ?, phase = ?, created_at = ?, data = ? WHERE job_id = ?",
                    (job.get("owner_id"), job.get("status"), job.get("phase"), job.get("created_at"),
                     data, job["job_id"]),
                )
                if cur.rowcount == 0:
                    conn.execute(
                        "INSERT INTO jobs (job_id, owner_id, status, phase, created_at, data) VALUES (?, ?, ?, ?, ?, ?)",
                        (job["job_id"], job.get("owner_id"), job.get("status"), job.get("phase"),
                         job.get("created_at"), data),
                    )
        finally:
            conn.close()
    except Exception:
        logging.exception("Could not persist job %s", job.get("job_id"))


def delete_job_record(job_id: str) -> None:
    """Xoá bản ghi của job khỏi DB."""
    try:
        conn = _connect()
        try:
            with conn:
                conn.execute("DELETE FROM jobs WHERE job_id = ?", (job_id,))
        finally:
            conn.close()
    except Exception:
        logging.exception("Could not delete persisted job %s", job_id)


def purge_done_jobs(created_before: str) -> int:
    """Xoá bản ghi job đã xong (``status`` done) tạo trước mốc ``created_before`` (ISO 8601 UTC, cùng dạng ``created_at``).

    Job lỗi được giữ lại để admin còn thử lại hoặc xoá kèm file nguồn. Chỉ xoá bản ghi, không đụng file nào.
    Trả về số bản ghi đã xoá.
    """
    conn = _connect()
    try:
        with conn:
            cur = conn.execute(
                "DELETE FROM jobs WHERE status = 'done' AND created_at IS NOT NULL AND created_at < ?",
                (created_before,),
            )
        return cur.rowcount
    finally:
        conn.close()


def load_jobs() -> list[dict]:
    """Đọc mọi job theo thứ tự tạo (cũ trước). Job đang chờ/chạy/xoá dở bị đổi sang lỗi và ghi lại."""
    conn = _connect()
    try:
        rows = conn.execute("SELECT data FROM jobs ORDER BY seq").fetchall()
    finally:
        conn.close()
    jobs = []
    for (data,) in rows:
        try:
            job = json.loads(data)
        except ValueError:
            continue
        if not isinstance(job, dict) or not job.get("job_id"):
            continue  # bản ghi sai dạng: bỏ qua, không làm hỏng việc khởi động
        if job.get("status") == "deleting":
            job.update(status="error", phase="error", message=DELETE_INTERRUPTED_MESSAGE,
                       _error=DELETE_INTERRUPTED_ERROR, _error_detail="")
            save_job(job)
        elif job.get("status") in ("queued", "running"):
            job.update(status="error", phase="error", message=RESTART_MESSAGE,
                       _error=RESTART_ERROR, _error_detail="")
            save_job(job)
        jobs.append(job)
    return jobs
