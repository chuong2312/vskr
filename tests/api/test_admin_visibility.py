"""Route admin duyệt mức hiển thị: đổi meta.json, trả 200 và ghi audit (trước đây ném TypeError vì truyền
``visibility`` mà ``audit.write_event`` không nhận)."""
import json
import os
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from vskr.access import audit, auth
from vskr.access.auth import hash_password
from vskr.api import app

from tests.asgi_client import ASGITestClient

TEST_PASSWORD = secrets.token_urlsafe(24)
TEST_HASH = hash_password(TEST_PASSWORD)


class TestAdminVisibility(unittest.TestCase):
    def setUp(self):
        self.data_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.data_dir.cleanup)
        with auth._failures_lock:
            auth._failures.clear()
        with auth._sessions_lock:
            auth._sessions.clear()
        self.env = {
            "VSKR__PATHS__DATA_DIR": self.data_dir.name,
            "VSKR_ADMIN_USER": "test-admin",
            "VSKR_ADMIN_PASSWORD_HASH": TEST_HASH,
            "VSKR_COOKIE_SECURE": "false",
        }
        self.meta_path = Path(self.data_dir.name) / "videos" / "v1" / "meta.json"
        self.meta_path.parent.mkdir(parents=True)
        self.meta_path.write_text(json.dumps({"video_id": "v1", "title": "Bài 1", "owner_id": "u:1",
                                              "visibility": "pending"}), encoding="utf-8")

    def test_admin_approval_updates_meta_and_writes_audit(self):
        with mock.patch.dict(os.environ, self.env):
            with ASGITestClient(app) as client:
                login = client.post("/api/auth/login", json={"username": "test-admin", "password": TEST_PASSWORD},
                                    headers={"Origin": "http://localhost"})
                self.assertEqual(login.status_code, 200)
                response = client.post("/api/admin/content/video/v1/visibility", json={"visibility": "public"},
                                       headers={"Origin": "http://localhost", "X-CSRF-Token": login.json()["csrf_token"]})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json(), {"id": "v1", "visibility": "public"})
                saved = json.loads(self.meta_path.read_text(encoding="utf-8"))
                self.assertEqual((saved["visibility"], saved["visibility_set_by"]), ("public", "admin"))
                last = audit.recent_events(1)[-1]
                self.assertEqual((last["event"], last["target_id"], last["kind"], last["visibility"]),
                                 ("content.visibility", "v1", "video", "public"))


if __name__ == "__main__":
    unittest.main()
