"""Hạn phía server của danh tính khách (SECURITY-REVIEW #2): hạn trượt khớp cookie, ân hạn có mốc, bảng không phình."""
import os
import tempfile
import time
import unittest
from unittest import mock

from vskr.access import accounts
from vskr.access.accounts import GUEST_COOKIE_MAX_AGE, GUEST_COOKIE_NAME, guest_identity_valid, register_guest_identity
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


class TestGuestIdentityFunctions(GuestExpiryBase):
    def test_registered_token_slides_and_then_expires(self):
        base = self.started()
        register_guest_identity("tok-a", now=base)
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

    def test_unknown_tokens_are_accepted_only_until_the_grace_deadline_and_never_written(self):
        start = self.started()
        self.assertTrue(guest_identity_valid("token-cu-truoc-khi-co-bang", now=start + 10))
        self.assertFalse(guest_identity_valid("token-cu-truoc-khi-co-bang", now=start + GUEST_COOKIE_MAX_AGE + 1))
        for n in range(20):
            guest_identity_valid(f"token-gia-{n}", now=start + 10)
        self.assertEqual(self.rows(), 0)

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
