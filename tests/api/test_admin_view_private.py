"""Quyền mở học liệu theo vai trò: admin mở được nội dung riêng tư/chờ duyệt và mỗi lần mở được ghi audit.

Quy tắc của chủ dự án: nội dung riêng của người học chỉ chủ của nó và admin xem được. Mỗi phép thử gồm cả trường
hợp phải bị từ chối (khách, người học khác), không chỉ trường hợp được phép.
"""

import json
import os
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from vskr.access import accounts, audit
from vskr.api import app, handlers

from tests.asgi_client import ASGITestClient

OWNER = {"user_id": "u-chu", "username": "chu", "csrf_token": "t"}
OTHER = {"user_id": "u-khac", "username": "khac", "csrf_token": "t"}
ADMIN = {"admin": True, "csrf_token": "t"}

ITEMS = {
    # video_id/document_id: (owner_id, visibility)
    "rieng": ("u-chu", "private"),
    "cho": ("u-chu", "pending"),
    "chung": (None, "public"),
}


class TestAdminViewsPrivateContent(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.env = mock.patch.dict(os.environ, {"VSKR__PATHS__DATA_DIR": self.temp.name})
        self.env.start()
        meta, document_meta, chunks = {}, {}, []
        for item_id, (owner_id, visibility) in ITEMS.items():
            video = {"video_id": item_id, "title": item_id, "source_type": "upload", "has_video_file": True,
                     "source_file": "source.mp4", "visibility": visibility}
            document = {"document_id": f"doc-{item_id}", "title": item_id, "visibility": visibility}
            if owner_id:
                video["owner_id"] = owner_id
                document["owner_id"] = owner_id
            vdir = self.root / "videos" / item_id
            vdir.mkdir(parents=True)
            (vdir / "meta.json").write_text(json.dumps(video), encoding="utf-8")
            (vdir / "source.mp4").write_bytes(b"video")
            ddir = self.root / "documents" / f"doc-{item_id}"
            ddir.mkdir(parents=True)
            (ddir / "meta.json").write_text(json.dumps(document), encoding="utf-8")
            (ddir / "sections.json").write_text(json.dumps({"chunks": [{"section": 1, "text": "Nội dung"}]}),
                                                encoding="utf-8")
            meta[item_id] = video
            document_meta[f"doc-{item_id}"] = document
            chunks += [{"video_id": item_id, "owner_id": owner_id}, {"document_id": f"doc-{item_id}", "owner_id": owner_id}]
        index_dir = self.root / "index"
        index_dir.mkdir()
        (index_dir / "chunks.json").write_text(json.dumps(chunks), encoding="utf-8")
        service = SimpleNamespace(meta=meta, document_meta=document_meta, index=SimpleNamespace(chunks=chunks))
        self.state = mock.patch.dict(handlers.runtime.state, {"service": service})
        self.state.start()
        with audit._lock:
            audit._recent_once.clear()

    def tearDown(self):
        self.state.stop()
        self.env.stop()
        self.temp.cleanup()
        with audit._lock:
            audit._recent_once.clear()

    @contextmanager
    def client_as(self, session):
        """``session`` None là khách thật (không cookie); còn lại là phiên người học/admin giả."""
        if session is None:
            with ASGITestClient(app, authenticated_learner=False) as client:
                yield client
            return
        previous = dict(app.dependency_overrides)
        app.dependency_overrides[accounts.optional_learner_or_admin] = lambda: dict(session)
        try:
            with ASGITestClient(app, authenticated_learner=False) as client:
                yield client
        finally:
            app.dependency_overrides.clear()
            app.dependency_overrides.update(previous)

    def views(self):
        return [event for event in audit.recent_events() if event["event"] == "content.view"]

    def status(self, session, path):
        with self.client_as(session) as client:
            return client.get(path).status_code

    def test_video_file_follows_the_role_table(self):
        expected = {
            # (vai, mục): mã trả về
            ("admin", "rieng"): 200, ("admin", "cho"): 200, ("admin", "chung"): 200,
            ("chu", "rieng"): 200, ("chu", "cho"): 200, ("chu", "chung"): 200,
            ("khac", "rieng"): 404, ("khac", "cho"): 404, ("khac", "chung"): 200,
            ("khach", "rieng"): 404, ("khach", "cho"): 404, ("khach", "chung"): 200,
        }
        sessions = {"admin": ADMIN, "chu": OWNER, "khac": OTHER, "khach": None}
        for (role, item_id), code in expected.items():
            with self.subTest(role=role, item=item_id):
                self.assertEqual(self.status(sessions[role], f"/api/videos/{item_id}/file"), code)

    def test_document_section_follows_the_role_table(self):
        sessions = {"admin": ADMIN, "chu": OWNER, "khac": OTHER, "khach": None}
        allowed = {"admin": {"rieng", "cho", "chung"}, "chu": {"rieng", "cho", "chung"},
                   "khac": {"chung"}, "khach": {"chung"}}
        for role, session in sessions.items():
            for item_id in ITEMS:
                with self.subTest(role=role, item=item_id):
                    code = self.status(session, f"/api/documents/doc-{item_id}/sections/1")
                    self.assertEqual(code, 200 if item_id in allowed[role] else 404)

    def test_admin_view_of_unpublished_content_is_audited_once_per_window(self):
        with self.client_as(ADMIN) as client:
            for _ in range(3):  # trình duyệt phát video bằng nhiều request Range
                self.assertEqual(client.get("/api/videos/cho/file").status_code, 200)
            self.assertEqual(client.get("/api/documents/doc-rieng/sections/1").status_code, 200)
        views = self.views()
        self.assertEqual([(event["kind"], event["target_id"]) for event in views],
                         [("video", "cho"), ("document", "doc-rieng")])

    def test_public_content_and_owner_views_are_not_audited(self):
        with self.client_as(ADMIN) as client:
            self.assertEqual(client.get("/api/videos/chung/file").status_code, 200)
        with self.client_as(OWNER) as client:
            self.assertEqual(client.get("/api/videos/rieng/file").status_code, 200)
            self.assertEqual(client.get("/api/documents/doc-cho/sections/1").status_code, 200)
        self.assertEqual(self.views(), [])

    def test_admin_catalog_lists_everything_others_only_what_they_may_see(self):
        expected = {
            "admin": ({"rieng", "cho", "chung"}, {"doc-rieng", "doc-cho", "doc-chung"}),
            "chu": ({"rieng", "cho", "chung"}, {"doc-rieng", "doc-cho", "doc-chung"}),
            "khac": ({"chung"}, {"doc-chung"}),
            "khach": ({"chung"}, {"doc-chung"}),
        }
        sessions = {"admin": ADMIN, "chu": OWNER, "khac": OTHER, "khach": None}
        for role, (videos, documents) in expected.items():
            with self.subTest(role=role), self.client_as(sessions[role]) as client:
                catalog = client.get("/api/catalog")
                listed = client.get("/api/videos")
            self.assertEqual(catalog.status_code, 200, catalog.text)
            self.assertEqual({item["video_id"] for item in catalog.json()["videos"]}, videos)
            self.assertEqual({item["document_id"] for item in catalog.json()["documents"]}, documents)
            self.assertEqual({item["video_id"] for item in listed.json()}, videos)

    def test_admin_scoped_catalogs_keep_their_meaning(self):
        """``scope=public`` vẫn chỉ là phần công khai, ``scope=mine`` của admin (không có tài khoản người học) rỗng."""
        with self.client_as(ADMIN) as client:
            public_scope = client.get("/api/catalog?scope=public")
            mine_scope = client.get("/api/catalog?scope=mine")
        self.assertEqual(public_scope.status_code, 200, public_scope.text)
        self.assertEqual({item["video_id"] for item in public_scope.json()["videos"]}, {"chung"})
        self.assertEqual({item["document_id"] for item in public_scope.json()["documents"]}, {"doc-chung"})
        self.assertEqual(mine_scope.json(), {"videos": [], "documents": []})


if __name__ == "__main__":
    unittest.main()
