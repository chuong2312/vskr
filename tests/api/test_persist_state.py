import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from vskr.access import auth
from vskr.access.auth import hash_password
from vskr.api import app, handlers

from tests.asgi_client import ASGITestClient

TEST_PASSWORD = "mat-khau-thu-nghiem-123"
TEST_HASH = hash_password(TEST_PASSWORD)


class PersistStateBase(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.tmp = Path(self.tmp_dir.name)
        self.env = mock.patch.dict(os.environ, {
            "VSKR__PATHS__DATA_DIR": str(self.tmp),
            "VSKR_ADMIN_USER": "test-admin",
            "VSKR_ADMIN_PASSWORD_HASH": TEST_HASH,
            "VSKR_COOKIE_SECURE": "false",
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(self.tmp_dir.cleanup)
        self.reset_ram()
        self.addCleanup(self.reset_ram)

    @staticmethod
    def reset_ram():
        """Giả lập khởi động lại: xoá mọi trạng thái trong RAM."""
        with auth._sessions_lock:
            auth._sessions.clear()
        with handlers.runtime._jobs_lock:
            handlers.runtime._jobs.clear()


class TestAdminSessionPersistence(PersistStateBase):
    """Phiên admin nằm trong SQLite nên còn dùng được sau khi khởi động lại."""

    def test_session_survives_restart(self):
        token, session = auth.create_session()
        self.reset_ram()
        restored = auth.get_session(token)
        self.assertIsNotNone(restored)
        self.assertEqual(restored["csrf"], session["csrf"])

    def test_http_session_survives_restart(self):
        with ASGITestClient(app) as client:
            response = client.post(
                "/api/auth/login",
                json={"username": "test-admin", "password": TEST_PASSWORD},
                headers={"Origin": "http://localhost"},
            )
            self.assertEqual(response.status_code, 200)
            self.reset_ram()
            self.assertEqual(client.get("/api/auth/me").json()["admin_url"], "/admin")

    def test_database_has_no_raw_token(self):
        token, _ = auth.create_session()
        raw = (self.tmp / "admin_sessions.sqlite3").read_bytes()
        self.assertNotIn(token.encode(), raw)
        conn = sqlite3.connect(self.tmp / "admin_sessions.sqlite3")
        try:
            hashes = [row[0] for row in conn.execute("SELECT token_hash FROM admin_sessions")]
        finally:
            conn.close()
        self.assertEqual(hashes, [auth._token_hash(token)])

    def test_logout_deletes_session_record(self):
        token, _ = auth.create_session()
        auth.revoke_session(token)
        self.reset_ram()
        self.assertIsNone(auth.get_session(token))
        conn = sqlite3.connect(self.tmp / "admin_sessions.sqlite3")
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM admin_sessions").fetchone()[0], 0)
        finally:
            conn.close()

    def test_expired_session_rejected_after_restart(self):
        token, session = auth.create_session()
        self.reset_ram()
        self.assertIsNone(auth.get_session(token, now=session["created"] + auth.ABSOLUTE_TTL + 1))
        self.reset_ram()
        self.assertIsNone(auth.get_session(token))

    def test_idle_session_rejected_after_restart(self):
        token, session = auth.create_session()
        self.reset_ram()
        self.assertIsNone(auth.get_session(token, now=session["last_seen"] + auth.IDLE_TTL + 1))

    def test_touch_extends_idle_window_across_restart(self):
        token, session = auth.create_session()
        later = session["created"] + auth.IDLE_TTL - 10
        self.assertIsNotNone(auth.get_session(token, now=later))
        self.reset_ram()
        self.assertIsNotNone(auth.get_session(token, now=later + auth.IDLE_TTL - 10))

    def test_changing_the_admin_password_invalidates_old_sessions(self):
        token, _session = auth.create_session()
        self.assertIsNotNone(auth.get_session(token))  # đang nằm trong bộ đệm
        with mock.patch.dict(os.environ, {"VSKR_ADMIN_PASSWORD_HASH": hash_password("mat-khau-moi-456")}):
            self.assertIsNone(auth.get_session(token))  # bộ đệm cũng phải kiểm dấu cấu hình
            self.reset_ram()
            self.assertIsNone(auth.get_session(token))  # và sau khi khởi động lại
        with sqlite3.connect(self.tmp / "admin_sessions.sqlite3") as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM admin_sessions").fetchone()[0], 0)

    def test_last_seen_is_written_at_most_once_a_minute(self):
        token, session = auth.create_session()
        start = session["created"]
        auth.get_session(token, now=start + 30)
        with sqlite3.connect(self.tmp / "admin_sessions.sqlite3") as db:
            self.assertEqual(db.execute("SELECT last_seen FROM admin_sessions").fetchone()[0], start)
        auth.get_session(token, now=start + auth.LAST_SEEN_WRITE_INTERVAL + 1)
        with sqlite3.connect(self.tmp / "admin_sessions.sqlite3") as db:
            self.assertEqual(db.execute("SELECT last_seen FROM admin_sessions").fetchone()[0],
                             start + auth.LAST_SEEN_WRITE_INTERVAL + 1)

    def test_database_errors_reject_the_session(self):
        token, _session = auth.create_session()
        self.reset_ram()
        with mock.patch.object(auth, "_sessions_db", side_effect=sqlite3.OperationalError("disk I/O error")), \
             self.assertLogs(level="ERROR"):
            self.assertIsNone(auth.get_session(token))

    def test_session_database_is_private(self):
        auth.create_session()
        self.assertEqual((self.tmp / "admin_sessions.sqlite3").stat().st_mode & 0o777, 0o600)



class TestJobPersistence(PersistStateBase):
    """Job được ghi vào SQLite; khởi động lại thì job dở thành lỗi và thử lại được."""

    def test_running_job_becomes_error_after_restart_and_can_retry(self):
        source = {"kind": "url", "url": "https://example.com/v", "video_id": "vid-restart", "owner_id": "u:1"}
        with mock.patch.object(handlers.jobs._job_executor, "submit"):
            job_id = handlers.jobs._queue_job(source, "Bài giảng")
        handlers.jobs._update_job(job_id, status="running", phase="asr", message="Đang nhận dạng…")

        self.reset_ram()
        self.assertEqual(handlers.jobs.restore_jobs(), 1)

        job = handlers.jobs.get_job(job_id)
        self.assertEqual(job["status"], "error")
        self.assertEqual(job["owner_id"], "u:1")
        self.assertIn("khởi động lại", job["message"])
        self.assertIn("Thử lại", job["message"])

        with mock.patch.object(handlers.jobs._job_executor, "submit") as submit:
            result = handlers.jobs.retry_job(job_id)
        self.assertEqual(result["status"], "queued")
        submit.assert_called_once()
        self.assertEqual(handlers.runtime._jobs[result["job_id"]]["owner_id"], "u:1")

    def test_finished_job_keeps_state_after_restart(self):
        source = {"kind": "url", "url": "https://example.com/v", "video_id": "vid-done"}
        with mock.patch.object(handlers.jobs._job_executor, "submit"):
            job_id = handlers.jobs._queue_job(source, "Xong")
        handlers.jobs._update_job(job_id, status="done", phase="done", message="Sẵn sàng", warnings=["x"])
        self.reset_ram()
        handlers.jobs.restore_jobs()
        job = handlers.jobs.get_job(job_id)
        self.assertEqual((job["status"], job["video_id"], job["title"]), ("done", "vid-done", "Xong"))
        self.assertEqual(job["warnings"], ["x"])

    def test_deleted_job_not_restored(self):
        handlers.runtime._jobs["j-del"] = {"job_id": "j-del", "status": "error", "_source": {"kind": "url"}}
        handlers.jobs.job_store.save_job(handlers.runtime._jobs["j-del"])
        handlers.jobs.delete_job("j-del")
        self.reset_ram()
        self.assertEqual(handlers.jobs.restore_jobs(), 0)

    def test_corrupted_job_database_does_not_stop_startup(self):
        (self.tmp / "jobs.sqlite3").write_bytes(b"day khong phai sqlite" * 10)
        with self.assertLogs(level="ERROR"):
            self.assertEqual(handlers.jobs.restore_jobs(), 0)

    def test_malformed_rows_are_skipped(self):
        handlers.runtime._jobs["j-ok"] = {"job_id": "j-ok", "status": "done", "_source": {"kind": "url"}}
        handlers.jobs.job_store.save_job(handlers.runtime._jobs["j-ok"])
        with sqlite3.connect(self.tmp / "jobs.sqlite3") as db:
            db.execute("INSERT INTO jobs (job_id, data) VALUES ('hong-1', 'khong phai json')")
            db.execute("INSERT INTO jobs (job_id, data) VALUES ('hong-2', '[1, 2]')")
        self.reset_ram()
        self.assertEqual(handlers.jobs.restore_jobs(), 1)

    def test_interrupted_delete_becomes_error_that_cannot_be_retried(self):
        handlers.runtime._jobs["j-x"] = {"job_id": "j-x", "status": "deleting", "_source": {"kind": "url", "url": "u"}}
        handlers.jobs.job_store.save_job(handlers.runtime._jobs["j-x"])
        self.reset_ram()
        handlers.jobs.restore_jobs()
        job = handlers.jobs.get_job("j-x")
        self.assertEqual(job["status"], "error")
        self.assertIn("Xoá", job["message"])
        with self.assertRaises(handlers.jobs.HTTPException) as ctx:
            handlers.jobs.retry_job("j-x")
        self.assertEqual(ctx.exception.status_code, 409)

    def test_delete_records_the_deleting_state(self):
        handlers.runtime._jobs["j-d"] = {"job_id": "j-d", "status": "error", "_source": {"kind": "url"}}
        handlers.jobs.job_store.save_job(handlers.runtime._jobs["j-d"])
        seen = []
        original = handlers.jobs.job_store.save_job
        with mock.patch.object(handlers.jobs.job_store, "save_job", side_effect=lambda job: (seen.append(job["status"]), original(job))):
            handlers.jobs.delete_job("j-d")
        self.assertIn("deleting", seen)

    def test_job_database_is_private(self):
        handlers.runtime._jobs["j-p"] = {"job_id": "j-p", "status": "done"}
        handlers.jobs.job_store.save_job(handlers.runtime._jobs["j-p"])
        self.assertEqual((self.tmp / "jobs.sqlite3").stat().st_mode & 0o777, 0o600)



class TestJobRetentionAndOwnerList(PersistStateBase):
    """Job đã xong quá ``jobs.keep_done_days`` ngày bị dọn lúc khởi động; danh sách của một người lọc trước khi cắt."""

    @staticmethod
    def _save(job_id, status, days_ago, owner_id="u:1"):
        from datetime import datetime, timedelta, timezone
        job = {"job_id": job_id, "status": status, "owner_id": owner_id, "_source": {"kind": "url"},
               "created_at": (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()}
        handlers.runtime._jobs[job_id] = job
        handlers.jobs.job_store.save_job(job)

    def test_old_finished_jobs_are_purged_at_startup_but_errors_are_kept(self):
        self._save("cu-xong", "done", 45)
        self._save("cu-loi", "error", 45)
        self._save("moi-xong", "done", 2)
        self.reset_ram()
        with mock.patch.dict(os.environ, {"VSKR__JOBS__KEEP_DONE_DAYS": "30"}):
            self.assertEqual(handlers.jobs.restore_jobs(), 2)
        self.assertEqual(set(handlers.runtime._jobs), {"cu-loi", "moi-xong"})
        with sqlite3.connect(self.tmp / "jobs.sqlite3") as db:
            rows = {row[0] for row in db.execute("SELECT job_id FROM jobs")}
        self.assertEqual(rows, {"cu-loi", "moi-xong"})

    def test_null_keep_days_keeps_every_job(self):
        self._save("cu-xong", "done", 400)
        self.reset_ram()
        with mock.patch.dict(os.environ, {"VSKR__JOBS__KEEP_DONE_DAYS": "null"}):
            self.assertEqual(handlers.jobs.restore_jobs(), 1)

    def test_my_jobs_survive_many_newer_jobs_of_other_people(self):
        from vskr.api import public
        self._save("cua-toi", "done", 1, owner_id="u-toi")
        for index in range(120):
            self._save(f"khac-{index}", "done", 0, owner_id="u-khac")
        mine = public.my_jobs({"user_id": "u-toi"})
        self.assertEqual([job["job_id"] for job in mine], ["cua-toi"])
        self.assertEqual(len(handlers.jobs.list_jobs(100)), 100)  # trang admin vẫn giới hạn 100 như cũ

    def test_my_jobs_without_an_owner_returns_nothing(self):
        from vskr.api import public
        self._save("cua-admin", "done", 0, owner_id=None)
        self.assertEqual(public.my_jobs({}), [])

    def test_jobs_without_created_at_are_kept(self):
        job = {"job_id": "khong-ngay", "status": "done", "_source": {"kind": "url"}}
        handlers.runtime._jobs["khong-ngay"] = job
        handlers.jobs.job_store.save_job(job)
        self.reset_ram()
        with mock.patch.dict(os.environ, {"VSKR__JOBS__KEEP_DONE_DAYS": "0"}):
            self.assertEqual(handlers.jobs.restore_jobs(), 1)

    def test_guest_sees_own_jobs_through_owner_key(self):
        from vskr.api import public
        self._save("cua-khach", "done", 0, owner_id="g:abc")
        self._save("cua-nguoi-hoc", "done", 0, owner_id="u-toi")
        mine = public.my_jobs({"guest": True, "owner": "g:abc"})
        self.assertEqual([job["job_id"] for job in mine], ["cua-khach"])


if __name__ == "__main__":
    unittest.main()
