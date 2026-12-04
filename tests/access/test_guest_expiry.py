"""Hạn phía server của danh tính khách (SECURITY-REVIEW #2): hạn trượt khớp cookie, ân hạn có mốc, bảng không phình."""
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from vskr.access import accounts
from vskr.access.accounts import (
    GUEST_COOKIE_MAX_AGE, GUEST_COOKIE_NAME, GUEST_GRACE_MIGRATION, guest_identity_status, guest_identity_valid,
    register_guest_identity,
)
from vskr.api import app

from tests.asgi_client import ASGITestClient


class GuestExpiryBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {"VSKR__PATHS__DATA_DIR": self.tmp.name, "VSKR_COOKIE_SECURE": "false"})
        patcher.start()
        self.addCleanup(patcher.stop)
        with accounts._guest_identity_lock:
            accounts._guest_identity_attempts.clear()

    def rows(self):
        with accounts._connect() as db:
            return db.execute("SELECT COUNT(*) FROM guest_identities").fetchone()[0]

    def started(self):
        with accounts._connect() as db:
            return db.execute("SELECT applied_at FROM schema_migrations WHERE version = ?",
                              (accounts.GUEST_IDENTITY_MIGRATION,)).fetchone()[0]

    def open_grace(self):
        """Giả lập DB đã có dữ liệu khách cũ lúc tạo bảng: thêm mốc ân hạn bằng mốc bắt đầu."""
        start = self.started()
        with accounts._connect() as db:
            db.execute("INSERT OR IGNORE INTO schema_migrations(version, applied_at) VALUES (?, ?)", (GUEST_GRACE_MIGRATION, start))
        return start


class TestGuestIdentityFunctions(GuestExpiryBase):
    def test_registered_token_slides_and_then_expires(self):
        base = self.started()
        register_guest_identity("tok-a", now=base)
        self.assertEqual(guest_identity_status("tok-a", now=base + GUEST_COOKIE_MAX_AGE), "known")  # đúng biên
        self.assertIsNone(guest_identity_status("tok-a", now=base + GUEST_COOKIE_MAX_AGE + 1))
        self.assertTrue(guest_identity_valid("tok-a", now=base + GUEST_COOKIE_MAX_AGE - 1))
        register_guest_identity("tok-a", now=base + GUEST_COOKIE_MAX_AGE - 10)  # cookie được đặt lại: gia hạn
        self.assertTrue(guest_identity_valid("tok-a", now=base + 2 * GUEST_COOKIE_MAX_AGE - 20))
        self.assertFalse(guest_identity_valid("tok-a", now=base + 2 * GUEST_COOKIE_MAX_AGE))

    def test_reading_never_extends_or_revives(self):
        base = self.started()
        register_guest_identity("tok-a", now=base)
        for day in range(1, 29):  # đọc mỗi ngày không gia hạn
            guest_identity_valid("tok-a", now=base + day * 86400)
        self.assertFalse(guest_identity_valid("tok-a", now=base + GUEST_COOKIE_MAX_AGE + 1))
        self.assertFalse(guest_identity_valid("tok-a", now=base + GUEST_COOKIE_MAX_AGE + 2))

    def test_fresh_database_has_no_grace_for_unknown_tokens(self):
        start = self.started()
        self.assertIsNone(guest_identity_status("token-tu-chon", now=start + 10))  # DB mới: không có token cũ để ân hạn
        self.assertEqual(self.rows(), 0)

    def test_grace_only_until_the_deadline_and_reading_never_writes(self):
        start = self.open_grace()
        self.assertEqual(guest_identity_status("token-cu", now=start + GUEST_COOKIE_MAX_AGE), "grace")  # đúng biên
        self.assertIsNone(guest_identity_status("token-cu", now=start + GUEST_COOKIE_MAX_AGE + 1))
        for n in range(20):
            guest_identity_valid(f"token-gia-{n}", now=start + 10)
        self.assertEqual(self.rows(), 0)

    def test_grace_marker_is_set_only_when_legacy_guest_data_exists(self):
        path = Path(self.tmp.name) / "accounts.sqlite3"
        with sqlite3.connect(path) as db:  # DB của bản cũ: đã có project của khách
            db.execute("CREATE TABLE projects (project_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, name TEXT NOT NULL, "
                       "created_at INTEGER NOT NULL)")
            db.execute("INSERT INTO projects VALUES ('p1', 'g:h:abc', 'cũ', 0)")
        with accounts._connect() as db:
            grace = db.execute("SELECT 1 FROM schema_migrations WHERE version = ?", (GUEST_GRACE_MIGRATION,)).fetchone()
        self.assertIsNotNone(grace)

    def test_expired_then_cleaned_token_is_not_revived(self):
        start = self.open_grace()
        register_guest_identity("tok-a", now=start)
        register_guest_identity("tok-b", now=start + GUEST_COOKIE_MAX_AGE + 5)  # dọn tok-a
        self.assertIsNone(guest_identity_status("tok-a", now=start + GUEST_COOKIE_MAX_AGE + 5))  # đã quá mốc ân hạn

    def test_registering_never_moves_last_seen_backwards(self):
        base = self.started()
        register_guest_identity("tok-a", now=base + 100)
        register_guest_identity("tok-a", now=base)
        self.assertEqual(guest_identity_status("tok-a", now=base + 100 + GUEST_COOKIE_MAX_AGE), "known")

    def test_registering_cleans_expired_rows(self):
        base = self.started()
        register_guest_identity("tok-old", now=base)
        register_guest_identity("tok-new", now=base + GUEST_COOKIE_MAX_AGE + 5)
        self.assertEqual(self.rows(), 1)
        self.assertFalse(guest_identity_valid("tok-old", now=base + GUEST_COOKIE_MAX_AGE + 5))

    def test_token_too_long_or_empty_is_rejected(self):
        self.assertFalse(guest_identity_valid("x" * (accounts.GUEST_TOKEN_MAX_LEN + 1)))
        self.assertFalse(guest_identity_valid(""))

    def test_grace_marker_is_written_once_and_no_raw_token_is_stored(self):
        first = self.started()
        with mock.patch("time.time", return_value=first + 1000):
            self.assertEqual(self.started(), first)  # mở lại DB không đổi mốc
        register_guest_identity("bi-mat-khong-luu", now=first)
        with accounts._connect() as db:
            stored = [tuple(row) for row in db.execute("SELECT * FROM guest_identities")]
        self.assertNotIn("bi-mat-khong-luu", repr(stored))


class TestGuestExpiryRoutes(GuestExpiryBase):
    def test_read_routes_without_cookie_leave_no_rows(self):
        with ASGITestClient(app, authenticated_learner=False) as client:
            for _ in range(5):
                client.cookies.clear()
                self.assertEqual(client.get("/api/status").status_code, 200)
        self.assertEqual(self.rows(), 0)

    def test_grace_tokens_count_towards_the_new_identity_limit(self):
        self.open_grace()
        with ASGITestClient(app, authenticated_learner=False) as client:
            codes = []
            for n in range(accounts.GUEST_IDENTITY_LIMIT + 1):
                client.cookies.clear()
                client.cookies.set(GUEST_COOKIE_NAME, f"token-tu-chon-{n}")
                codes.append(client.get("/api/projects").status_code)
        self.assertEqual(codes[:-1], [200] * accounts.GUEST_IDENTITY_LIMIT)
        self.assertEqual(codes[-1], 429)  # token tự chọn bị giới hạn như danh tính mới
        self.assertLessEqual(self.rows(), accounts.GUEST_IDENTITY_LIMIT)

    def test_expired_guest_gets_a_new_identity_and_loses_old_private_projects(self):
        with ASGITestClient(app, authenticated_learner=False) as client:
            first = client.get("/api/projects")
            self.assertEqual(first.status_code, 200)
            token = client.cookies.get(GUEST_COOKIE_NAME)
            self.assertTrue(token)
            self.assertEqual(self.rows(), 1)  # cookie được phát thì mới ghi
            created = client.post("/api/projects", json={"name": "Dự án riêng"}, headers={"Origin": "http://localhost"})
            self.assertEqual(created.status_code, 200, created.text)
            self.assertEqual(len(client.get("/api/projects").json()), 1)
            # Giả lập 31 ngày không dùng: lùi last_seen quá một hạn.
            with accounts._connect() as db:
                db.execute("UPDATE guest_identities SET last_seen = last_seen - ?", (GUEST_COOKIE_MAX_AGE + 86400,))
            again = client.get("/api/projects")
            self.assertEqual(again.status_code, 200)
            self.assertNotEqual(client.cookies.get(GUEST_COOKIE_NAME), token)  # cấp danh tính mới
            self.assertEqual(again.json(), [])  # không thấy project của khách cũ


if __name__ == "__main__":
    unittest.main()
