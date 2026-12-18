import json
import unittest
from unittest import mock

from tests.asgi_client import ASGITestClient
from vskr.api import UploadBodyLimitMiddleware, app
from vskr.config import load_config


class TestJsonBodyLimit(unittest.TestCase):
    def test_non_upload_path_uses_default_limit_without_session_lookup(self):
        middleware = UploadBodyLimitMiddleware(lambda *_args: None)
        cfg = load_config()
        scope = {"path": "/api/jobs/abc", "headers": [(b"cookie", b"vskr_user=token")]}
        with mock.patch("vskr.access.accounts.get_session") as get_session:
            limit = middleware._limit_for_scope(scope)
        get_session.assert_not_called()
        self.assertEqual(limit, int(cfg["limits"]["max_json_body_bytes"]))

    def test_upload_paths_still_look_up_the_session(self):
        middleware = UploadBodyLimitMiddleware(lambda *_args: None)
        scope = {"path": "/api/documents", "headers": [(b"cookie", b"vskr_user=token")]}
        with mock.patch("vskr.access.accounts.get_session", return_value={"user_id": "u"}) as get_session:
            limit = middleware._limit_for_scope(scope)
        get_session.assert_called_once()
        cfg = load_config()
        self.assertEqual(limit, int(cfg["limits"]["user"]["max_document_bytes"]) + middleware.OVERHEAD_BYTES)

    def test_ask_with_oversized_body_is_rejected_with_413(self):
        cap = int(load_config()["limits"]["max_json_body_bytes"])
        body = json.dumps({"question": "x" * (cap + 10)}).encode()
        with ASGITestClient(app) as client:
            response = client.post("/api/ask", content=body, headers={"content-type": "application/json"})
        self.assertEqual(response.status_code, 413)
        self.assertIn("giới hạn", response.json()["detail"])

    def test_ask_with_oversized_body_without_content_length_is_rejected_with_413(self):
        cap = int(load_config()["limits"]["max_json_body_bytes"])
        chunks = [b'{"question": "', b"x" * (cap + 10), b'"}']

        async def body():
            for chunk in chunks:
                yield chunk

        with ASGITestClient(app) as client:
            response = client.post("/api/ask", content=body(), headers={"content-type": "application/json"})
        self.assertEqual(response.status_code, 413)

    def test_normal_ask_is_not_blocked_by_body_limit(self):
        with ASGITestClient(app) as client:
            response = client.post("/api/ask", json={"question": ""})
        self.assertNotEqual(response.status_code, 413)


if __name__ == "__main__":
    unittest.main()
