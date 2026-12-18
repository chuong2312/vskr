"""Đăng nhập admin thiếu ``username`` phải trả 422 tiếng Việt kèm audit, không được 500."""
import os
import secrets
import tempfile
import unittest
from unittest import mock

from vskr.access import audit, auth
from vskr.access.auth import hash_password
from vskr.api import app

from tests.asgi_client import ASGITestClient

TEST_PASSWORD = secrets.token_urlsafe(24)
TEST_HASH = hash_password(TEST_PASSWORD)


class TestLoginMissingUsername(unittest.TestCase):
    def setUp(self):
        self.data_dir = tempfile.TemporaryDirectory()
        with auth._sessions_lock:
            auth._sessions.clear()
        with auth._failures_lock:
            auth._failures.clear()
        self.env = {
            "VSKR__PATHS__DATA_DIR": self.data_dir.name,
            "VSKR_ADMIN_USER": "test-admin",
            "VSKR_ADMIN_PASSWORD_HASH": TEST_HASH,
            "VSKR_COOKIE_SECURE": "false",
        }

    def tearDown(self):
        self.data_dir.cleanup()

    def _post(self, body):
        with mock.patch.dict(os.environ, self.env), mock.patch.object(audit, "write_event") as write_event:
            with ASGITestClient(app) as client:
                response = client.post("/api/auth/login", json=body, headers={"Origin": "http://localhost"})
        return response, write_event

    def test_missing_username_is_422_with_audit(self):
        response, write_event = self._post({"password": TEST_PASSWORD})
        self.assertEqual(response.status_code, 422)
        self.assertIn("tên đăng nhập", response.json()["detail"].lower())
        write_event.assert_called_once_with("auth.login.failure", result="invalid_request")

    def test_blank_username_is_422(self):
        response, _ = self._post({"username": "   ", "password": TEST_PASSWORD})
        self.assertEqual(response.status_code, 422)

    def test_normal_login_and_wrong_password_unchanged(self):
        ok, _ = self._post({"username": "test-admin", "password": TEST_PASSWORD})
        self.assertEqual(ok.status_code, 200)
        bad, _ = self._post({"username": "test-admin", "password": "sai-mat-khau"})
        self.assertEqual(bad.status_code, 401)


if __name__ == "__main__":
    unittest.main()
