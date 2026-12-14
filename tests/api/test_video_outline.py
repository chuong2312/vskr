"""API xem nội dung video ``GET /api/videos/{id}/outline``: chương, lời giảng và chữ trên màn hình cho các tab ở khung
video.

Quyền xem giống hệt route phát file: admin thấy hết, chủ thấy nội dung của mình, người khác và khách chỉ thấy nội
dung công khai; không được phép thì 404 như khi không có video. Có cả trường hợp phải bị từ chối, không chỉ trường hợp
được phép. Chữ trên màn hình phải là chữ chỉ mục dùng: đã bỏ dòng có dãy số dài (mã số sinh viên trong khung chat) và
nhường chỗ cho chữ code Qwen chép.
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
    # video_id: (owner_id, visibility)
    "rieng": ("u-chu", "private"),
    "cho": ("u-chu", "pending"),
    "chung": (None, "public"),
}


def box(x, y):
    return [[x, y], [x + 100, y], [x + 100, y + 20], [x, y + 20]]


class TestVideoOutline(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.env = mock.patch.dict(os.environ, {"VSKR__PATHS__DATA_DIR": self.temp.name})
        self.env.start()
        meta, chunks = {}, []
        for item_id, (owner_id, visibility) in ITEMS.items():
            # Video lấy từ đường dẫn (không có file tải lên) vẫn có nội dung để xem.
            video = {"video_id": item_id, "title": item_id, "source_type": "url", "visibility": visibility}
            if owner_id:
                video["owner_id"] = owner_id
            vdir = self.root / "videos" / item_id
            vdir.mkdir(parents=True)
            (vdir / "meta.json").write_text(json.dumps(video), encoding="utf-8")
            meta[item_id] = video
            chunks.append({"video_id": item_id, "owner_id": owner_id})
        vdir = self.root / "videos" / "chung"
        (vdir / "chapters.json").write_text(json.dumps([
            {"start": 300, "end": 600, "title": "Khoá ngoại"},
            {"start": 0, "end": 300, "title": "Mở đầu"},
            {"start": "sai", "title": "Mục hỏng"},
            {"start": 600, "title": "  "},
        ]), encoding="utf-8")
        (vdir / "transcript.json").write_text(json.dumps({"segments": [
            {"start": 0.0, "end": 4.5, "text": " Chào các bạn "},
            {"start": 4.5, "end": 6.0, "text": "   "},
            {"start": 6.0, "end": 9.0, "text": "Hôm nay học khoá ngoại"},
        ]}), encoding="utf-8")
        (vdir / "screen_text.json").write_text(json.dumps([
            # Cùng một lúc hiện ra: xếp từ trên xuống dù file ghi dòng dưới trước.
            {"start": 10.0, "end": 20.0, "text": "Ràng buộc tham chiếu", "type": "ocr", "score": 0.9, "box": box(40, 200), "frame": 1},
            {"start": 10.0, "end": 20.0, "text": "KHOÁ NGOẠI", "type": "ocr", "score": 0.9, "box": box(40, 50), "frame": 1},
            {"start": 10.0, "end": 20.0, "text": "SV 2212345678 vào lớp", "type": "ocr", "score": 0.9, "box": box(40, 300), "frame": 1},
            # Nằm trong khoảng của nhóm code: chữ Qwen chép thay chữ OCR.
            {"start": 40.0, "end": 50.0, "text": "SELEC * FRM", "type": "ocr", "score": 0.5, "box": box(40, 100), "frame": 3},
        ]), encoding="utf-8")
        (vdir / "code_text.diff.json").write_text(json.dumps({"rows": [
            {"group_id": 1, "rep_id": 2, "start": 35.0, "end": 55.0, "label": "code", "type": "code",
             "lines": ["SELECT *", "FROM Orders;"], "text": "SELECT *\nFROM Orders;"},
        ]}), encoding="utf-8")
        service = SimpleNamespace(meta=meta, document_meta={}, index=SimpleNamespace(chunks=chunks))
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

    def get(self, session, path):
        with self.client_as(session) as client:
            return client.get(path)

    def views(self):
        return [event for event in audit.recent_events() if event["event"] == "content.view"]

    def test_outline_follows_the_role_table(self):
        sessions = {"admin": ADMIN, "chu": OWNER, "khac": OTHER, "khach": None}
        allowed = {"admin": {"rieng", "cho", "chung"}, "chu": {"rieng", "cho", "chung"},
                   "khac": {"chung"}, "khach": {"chung"}}
        for role, session in sessions.items():
            for item_id in ITEMS:
                with self.subTest(role=role, item=item_id):
                    response = self.get(session, f"/api/videos/{item_id}/outline")
                    self.assertEqual(response.status_code, 200 if item_id in allowed[role] else 404, response.text)
                    if response.status_code == 404:
                        self.assertEqual(response.json()["detail"], "Không tìm thấy video.")

    def test_unknown_or_escaping_ids_are_404(self):
        for path in ("/api/videos/khong-co/outline", "/api/videos/..%2Fchung/outline", "/api/videos/%2E%2E/outline"):
            with self.subTest(path=path):
                self.assertEqual(self.get(ADMIN, path).status_code, 404)

    def test_chapters_are_sorted_and_broken_items_dropped(self):
        outline = self.get(None, "/api/videos/chung/outline").json()
        self.assertEqual(outline["chapters"], [
            {"start": 0.0, "end": 300.0, "title": "Mở đầu"},
            {"start": 300.0, "end": 600.0, "title": "Khoá ngoại"},
        ])

    def test_transcript_keeps_spoken_lines_only(self):
        outline = self.get(None, "/api/videos/chung/outline").json()
        self.assertEqual(outline["transcript"], [
            {"start": 0.0, "end": 4.5, "text": "Chào các bạn"},
            {"start": 6.0, "end": 9.0, "text": "Hôm nay học khoá ngoại"},
        ])

    def test_screen_text_is_what_the_index_uses(self):
        outline = self.get(None, "/api/videos/chung/outline").json()
        self.assertEqual(outline["screen_text"], [
            # Dòng có mã số sinh viên bị lọc như khi lập chỉ mục; hai dòng còn lại xếp từ trên xuống.
            {"start": 10.0, "end": 20.0, "kind": "slide", "text": "KHOÁ NGOẠI\nRàng buộc tham chiếu"},
            # Dòng OCR sai trong khoảng code nhường chỗ cho chữ Qwen chép.
            {"start": 35.0, "end": 55.0, "kind": "code", "text": "SELECT *\nFROM Orders;"},
        ])
        self.assertNotIn("2212345678", json.dumps(outline, ensure_ascii=False))

    def test_video_without_artifacts_has_empty_lists(self):
        outline = self.get(OWNER, "/api/videos/rieng/outline").json()
        self.assertEqual(outline, {"video_id": "rieng", "chapters": [], "transcript": [], "screen_text": []})

    def test_admin_reading_unpublished_outline_is_audited_once_owner_and_public_are_not(self):
        with self.client_as(ADMIN) as client:
            for _ in range(2):
                self.assertEqual(client.get("/api/videos/cho/outline").status_code, 200)
            self.assertEqual(client.get("/api/videos/chung/outline").status_code, 200)
        with self.client_as(OWNER) as client:
            self.assertEqual(client.get("/api/videos/rieng/outline").status_code, 200)
        self.assertEqual([(event["kind"], event["target_id"]) for event in self.views()], [("video", "cho")])

    def test_handler_refuses_on_its_own(self):
        """Lớp kiểm thứ hai: gọi thẳng hàm xử lý (không qua route và chỉ mục) vẫn từ chối người không được xem."""
        from fastapi import HTTPException

        for item_id, kwargs in (("rieng", {"owner_id": "u-khac"}), ("cho", {"owner_id": None, "shared_only": True}),
                                ("rieng", {"owner_id": "u-chu", "shared_only": True})):
            with self.subTest(item=item_id, **kwargs), self.assertRaises(HTTPException) as ctx:
                handlers.library.video_outline(item_id, **kwargs)
            self.assertEqual(ctx.exception.status_code, 404)
        self.assertEqual(handlers.library.video_outline("rieng", owner_id="u-chu")["video_id"], "rieng")
        self.assertEqual(self.views(), [])

    def test_refused_requests_are_not_audited(self):
        with self.client_as(OTHER) as client:
            self.assertEqual(client.get("/api/videos/cho/outline").status_code, 404)
        self.assertEqual(self.views(), [])


if __name__ == "__main__":
    unittest.main()
