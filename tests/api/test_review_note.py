"""Admin trả lại nội dung có chủ phải kèm lý do; chỉ chủ sở hữu (và admin) thấy lý do; duyệt hoặc chủ gửi lại thì xoá.

Mỗi phép thử gồm cả trường hợp phải bị từ chối (thiếu lý do, lý do quá dài) và trường hợp người khác không được thấy
trạng thái duyệt của nội dung không phải của mình.
"""

import json
import os
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from vskr.access import accounts, audit, auth
from vskr.api import app, handlers

from tests.asgi_client import ASGITestClient

OWNER = {"user_id": "u-chu", "username": "chu", "csrf_token": "t"}
OTHER = {"user_id": "u-khac", "username": "khac", "csrf_token": "t"}

ITEMS = {
    # id: (owner_id, visibility)
    "cho": ("u-chu", "pending"),
    "chung": ("u-chu", "public"),
    "cu": (None, "public"),
}


class TestReviewNote(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.env = mock.patch.dict(os.environ, {"VSKR__PATHS__DATA_DIR": self.temp.name})
        self.env.start()
        meta, document_meta, chunks = {}, {}, []
        for item_id, (owner_id, visibility) in ITEMS.items():
            video = {"video_id": item_id, "title": item_id, "visibility": visibility}
            document = {"document_id": f"doc-{item_id}", "title": item_id, "visibility": visibility}
            if owner_id:
                video["owner_id"] = owner_id
                document["owner_id"] = owner_id
            for kind, item, key in (("videos", video, item_id), ("documents", document, f"doc-{item_id}")):
                folder = self.root / kind / key
                folder.mkdir(parents=True)
                (folder / "meta.json").write_text(json.dumps(item), encoding="utf-8")
            meta[item_id] = dict(video)
            document_meta[f"doc-{item_id}"] = dict(document)
            chunks += [{"video_id": item_id, "owner_id": owner_id},
                       {"document_id": f"doc-{item_id}", "owner_id": owner_id}]
        self.service = SimpleNamespace(meta=meta, document_meta=document_meta, index=SimpleNamespace(chunks=chunks))
        self.state = mock.patch.dict(handlers.runtime.state, {"service": self.service})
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
    def admin(self):
        app.dependency_overrides[auth.require_admin] = lambda: None
        try:
            with ASGITestClient(app, authenticated_learner=False) as client:
                yield client
        finally:
            app.dependency_overrides.pop(auth.require_admin, None)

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

    def set_visibility(self, kind, item_id, body):
        with self.admin() as client:
            return client.post(f"/api/admin/content/{kind}/{item_id}/visibility", json=body)

    def catalog_entry(self, session, kind, item_id):
        """Mục trong catalog của ``session`` (None nếu người đó không thấy)."""
        with self.learner(session) as client:
            response = client.get("/api/catalog")
        self.assertEqual(response.status_code, 200, response.text)
        key, items = ("video_id", response.json()["videos"]) if kind == "videos" else \
            ("document_id", response.json()["documents"])
        return next((item for item in items if item[key] == item_id), None)

    def test_return_without_reason_is_refused_and_changes_nothing(self):
        for body in ({"visibility": "private"}, {"visibility": "private", "note": "   "}):
            with self.subTest(body=body):
                response = self.set_visibility("video", "cho", body)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertIn("lý do", response.json()["detail"])
                self.assertEqual(self.saved("videos", "cho")["visibility"], "pending")

    def test_reason_longer_than_500_characters_is_refused(self):
        response = self.set_visibility("video", "cho", {"visibility": "private", "note": "x" * 501})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["detail"], "Lý do dài tối đa 500 ký tự.")
        self.assertEqual(self.saved("videos", "cho")["visibility"], "pending")

    def test_reason_length_is_counted_after_trimming_spaces(self):
        response = self.set_visibility("video", "cho", {"visibility": "private", "note": "  " + "x" * 500 + "  "})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.saved("videos", "cho")["review_note"], "x" * 500)

    def test_audit_records_that_a_reason_was_given_but_not_its_text(self):
        self.set_visibility("video", "cho", {"visibility": "private", "note": "Thiếu tiếng riêng tư."})
        self.set_visibility("video", "cho", {"visibility": "public"})
        events = [event for event in audit.recent_events() if event["event"] == "content.visibility"]
        self.assertEqual([(event["visibility"], event.get("has_note")) for event in events],
                         [("private", True), ("public", None)])
        self.assertNotIn("Thiếu tiếng riêng tư", (self.root / "audit.jsonl").read_text(encoding="utf-8"))

    def test_return_with_reason_is_saved_and_shown_only_to_owner(self):
        for kind, folder, item_id in (("video", "videos", "cho"), ("document", "documents", "doc-cho")):
            with self.subTest(kind=kind):
                response = self.set_visibility(kind, item_id, {"visibility": "private", "note": " Phần cuối mất tiếng. "})
                self.assertEqual(response.status_code, 200, response.text)
                saved = self.saved(folder, item_id)
                self.assertEqual((saved["visibility"], saved["review_note"]), ("private", "Phần cuối mất tiếng."))
                self.assertIn("review_note_at", saved)
                entry = self.catalog_entry(OWNER, folder, item_id)
                self.assertEqual((entry["visibility"], entry["review_note"]), ("private", "Phần cuối mất tiếng."))
                # Người học khác không thấy nội dung riêng tư này.
                self.assertIsNone(self.catalog_entry(OTHER, folder, item_id))

    def test_other_viewers_never_get_review_fields_of_public_items(self):
        entry = self.catalog_entry(OTHER, "videos", "chung")
        self.assertIsNotNone(entry)
        self.assertNotIn("visibility", entry)
        self.assertNotIn("review_note", entry)
        own = self.catalog_entry(OWNER, "videos", "chung")
        self.assertEqual(own["visibility"], "public")

    def test_other_routes_give_review_fields_only_to_owner(self):
        """``/api/videos``, ``scope=mine`` và ``scope=public`` cùng quy tắc với catalog mặc định."""
        self.set_visibility("video", "chung", {"visibility": "private", "note": "Sai bài."})
        self.set_visibility("video", "cho", {"visibility": "public"})
        with self.learner(OWNER) as client:
            videos = {item["video_id"]: item for item in client.get("/api/videos").json()}
            mine = {item["video_id"]: item for item in client.get("/api/catalog?scope=mine").json()["videos"]}
        for name, items in (("/api/videos", videos), ("scope=mine", mine)):
            with self.subTest(route=name):
                self.assertEqual((items["chung"]["visibility"], items["chung"]["review_note"]), ("private", "Sai bài."))
                self.assertEqual(items["cho"]["visibility"], "public")
        with self.learner(OTHER) as client:
            videos = {item["video_id"]: item for item in client.get("/api/videos").json()}
            shared = {item["video_id"]: item for item in client.get("/api/catalog?scope=public").json()["videos"]}
        for name, items in (("/api/videos", videos), ("scope=public", shared)):
            with self.subTest(route=name, viewer="other"):
                self.assertNotIn("chung", items)
                self.assertNotIn("visibility", items["cho"])
                self.assertNotIn("review_note", items["cho"])

    def test_unpublishing_owned_public_item_also_needs_reason(self):
        self.assertEqual(self.set_visibility("video", "chung", {"visibility": "private"}).status_code, 422)
        response = self.set_visibility("video", "chung", {"visibility": "private", "note": "Sai bài."})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.saved("videos", "chung")["review_note"], "Sai bài.")

    def test_item_without_owner_can_be_set_private_without_reason(self):
        response = self.set_visibility("video", "cu", {"visibility": "private"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn("review_note", self.saved("videos", "cu"))

    def test_approval_clears_reason_in_file_and_in_memory(self):
        self.set_visibility("video", "cho", {"visibility": "private", "note": "Thiếu tiếng."})
        self.assertEqual(self.service.meta["cho"]["review_note"], "Thiếu tiếng.")
        response = self.set_visibility("video", "cho", {"visibility": "public", "note": "bỏ qua"})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("review_note", self.saved("videos", "cho"))
        self.assertNotIn("review_note", self.service.meta["cho"])
        self.assertNotIn("review_note_at", self.service.meta["cho"])
        entry = self.catalog_entry(OWNER, "videos", "cho")
        self.assertEqual(entry["visibility"], "public")
        self.assertNotIn("review_note", entry)

    def test_owner_resubmitting_clears_reason(self):
        self.set_visibility("video", "cho", {"visibility": "private", "note": "Thiếu tiếng."})
        with self.learner(OWNER) as client:
            response = client.post("/api/my/content/video/cho/visibility", json={"visibility": "pending"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn("review_note", self.saved("videos", "cho"))
        self.assertNotIn("review_note", self.service.meta["cho"])
        entry = self.catalog_entry(OWNER, "videos", "cho")
        self.assertEqual(entry["visibility"], "pending")
        self.assertNotIn("review_note", entry)

    def test_admin_list_shows_reason(self):
        self.set_visibility("video", "cho", {"visibility": "private", "note": "Thiếu tiếng."})
        with self.admin() as client:
            items = client.get("/api/admin/content").json()
        item = next(item for item in items if item["kind"] == "video" and item["id"] == "cho")
        self.assertEqual(item["review_note"], "Thiếu tiếng.")


if __name__ == "__main__":
    unittest.main()
