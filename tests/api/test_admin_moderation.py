"""Dữ liệu cho trang kiểm duyệt của admin: lúc chủ gửi duyệt (``submitted_at``) và thông tin thẻ trong hàng chờ.

Có cả trường hợp ngược: chủ rút về riêng tư thì ``submitted_at`` bị xoá, người khác không gửi duyệt hộ được, tài liệu
không có các trường riêng của video.
"""

import json
import os
import tempfile
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from vskr.access import accounts, auth
from vskr.api import app, handlers

from tests.asgi_client import ASGITestClient

OWNER = {"user_id": "u-chu", "username": "chu", "csrf_token": "t"}
OTHER = {"user_id": "u-khac", "username": "khac", "csrf_token": "t"}

VIDEOS = {
    "v-tai-len": {"title": "Bài 6", "duration": 3160.5, "source_type": "upload", "has_video_file": True,
                  "url": None, "owner_id": "u-chu", "visibility": "private"},
    "v-duong-dan": {"title": "Chữa bài", "duration": 3912, "source_type": "url", "has_video_file": False,
                    "url": "https://video.example/xem?v=1", "visibility": "public"},
}
DOCUMENTS = {
    "d-pdf": {"title": "Ôn tập", "filename": "on-tap.pdf", "owner_id": "g:khach", "visibility": "pending"},
    "d-cu": {"title": "Đề cương", "visibility": "public"},
}


class TestAdminModeration(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.env = mock.patch.dict(os.environ, {"VSKR__PATHS__DATA_DIR": self.temp.name})
        self.env.start()
        for kind, key, items in (("videos", "video_id", VIDEOS), ("documents", "document_id", DOCUMENTS)):
            for item_id, meta in items.items():
                folder = self.root / kind / item_id
                folder.mkdir(parents=True)
                (folder / "meta.json").write_text(json.dumps({key: item_id, **meta}), encoding="utf-8")
        service = SimpleNamespace(meta={"v-tai-len": dict(VIDEOS["v-tai-len"])}, document_meta={},
                                  index=SimpleNamespace(chunks=[{"video_id": "v-tai-len", "owner_id": "u-chu"}]))
        self.state = mock.patch.dict(handlers.runtime.state, {"service": service})
        self.state.start()
        self.previous_overrides = dict(app.dependency_overrides)

    def tearDown(self):
        app.dependency_overrides.clear()
        app.dependency_overrides.update(self.previous_overrides)
        self.state.stop()
        self.env.stop()
        self.temp.cleanup()

    def saved(self, kind, item_id):
        return json.loads((self.root / kind / item_id / "meta.json").read_text(encoding="utf-8"))

    @contextmanager
    def learner(self, session):
        app.dependency_overrides[accounts.optional_learner_or_admin] = lambda: dict(session)
        app.dependency_overrides[accounts.require_learner_or_guest] = lambda: dict(session)
        try:
            with ASGITestClient(app, authenticated_learner=False) as client:
                yield client
        finally:
            app.dependency_overrides.pop(accounts.optional_learner_or_admin, None)
            app.dependency_overrides.pop(accounts.require_learner_or_guest, None)

    def admin_content(self):
        app.dependency_overrides[auth.require_admin] = lambda: None
        try:
            with ASGITestClient(app, authenticated_learner=False) as client:
                response = client.get("/api/admin/content")
        finally:
            app.dependency_overrides.pop(auth.require_admin, None)
        self.assertEqual(response.status_code, 200, response.text)
        return {(item["kind"], item["id"]): item for item in response.json()}

    def request(self, session, visibility):
        with self.learner(session) as client:
            return client.post("/api/my/content/video/v-tai-len/visibility", json={"visibility": visibility})

    def test_submitting_records_time_and_withdrawing_clears_it(self):
        before = datetime.now(timezone.utc) - timedelta(seconds=2)
        self.assertEqual(self.request(OWNER, "pending").status_code, 200)
        submitted = datetime.fromisoformat(self.saved("videos", "v-tai-len")["submitted_at"])
        self.assertGreaterEqual(submitted, before)
        self.assertLessEqual(submitted, datetime.now(timezone.utc))
        self.assertEqual(self.admin_content()[("video", "v-tai-len")]["submitted_at"],
                         self.saved("videos", "v-tai-len")["submitted_at"])
        self.assertEqual(self.request(OWNER, "private").status_code, 200)
        self.assertNotIn("submitted_at", self.saved("videos", "v-tai-len"))

    def test_other_learner_cannot_submit_and_no_time_is_written(self):
        self.assertEqual(self.request(OTHER, "pending").status_code, 404)
        self.assertNotIn("submitted_at", self.saved("videos", "v-tai-len"))

    def test_admin_list_has_card_facts_for_videos_and_documents(self):
        items = self.admin_content()
        uploaded = items[("video", "v-tai-len")]
        self.assertEqual((uploaded["duration"], uploaded["source_type"], uploaded["has_video_file"], uploaded["url"]),
                         (3160.5, "upload", True, None))
        linked = items[("video", "v-duong-dan")]
        self.assertEqual((linked["source_type"], linked["has_video_file"], linked["url"]),
                         ("url", False, "https://video.example/xem?v=1"))
        self.assertEqual(items[("document", "d-pdf")]["file_type"], "PDF")
        self.assertIsNone(items[("document", "d-cu")]["file_type"])  # tài liệu cũ không lưu tên file
        for key in ("duration", "source_type", "has_video_file", "url"):
            self.assertNotIn(key, items[("document", "d-pdf")])
        self.assertIsNone(uploaded["submitted_at"])  # chưa gửi duyệt lần nào

    def write_meta(self, kind, item_id, meta):
        folder = self.root / kind / item_id
        folder.mkdir(parents=True)
        (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")

    def test_missing_visibility_is_shown_as_private_like_is_visible(self):
        # Meta cũ/sửa tay thiếu cả visibility lẫn chủ: is_visible coi là private nên trang admin không được hiện public.
        self.write_meta("videos", "v-thieu", {"video_id": "v-thieu", "title": "Cũ"})
        self.write_meta("videos", "v-cu-chu", {"video_id": "v-cu-chu", "owner": "u1"})
        items = self.admin_content()
        self.assertEqual(items[("video", "v-thieu")]["visibility"], "private")
        self.assertEqual(items[("video", "v-cu-chu")]["visibility"], "private")

    def test_owner_is_read_with_owner_of_for_both_keys(self):
        self.write_meta("videos", "v-khoa-cu", {"video_id": "v-khoa-cu", "owner": "u1", "visibility": "public"})
        self.write_meta("videos", "v-khach", {"video_id": "v-khach", "owner_id": "g:k", "visibility": "public"})
        items = self.admin_content()
        self.assertEqual(items[("video", "v-khoa-cu")]["owner"], "user:u1")
        self.assertEqual(items[("video", "v-khach")]["owner"], "guest")
        self.assertIsNone(items[("video", "v-duong-dan")]["owner"])

    def test_returning_content_with_legacy_owner_key_requires_note(self):
        self.write_meta("videos", "v-khoa-cu", {"video_id": "v-khoa-cu", "owner": "u1", "visibility": "public"})
        app.dependency_overrides[auth.require_admin] = lambda: None
        with ASGITestClient(app, authenticated_learner=False) as client:
            response = client.post("/api/admin/content/video/v-khoa-cu/visibility", json={"visibility": "private"})
        self.assertEqual(response.status_code, 422, response.text)


if __name__ == "__main__":
    unittest.main()
