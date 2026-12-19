"""Luật chủ sở hữu / quyền xem kiểm ở từng điểm vào trên cùng một bộ dữ liệu mẫu (kế hoạch 07, mục #16).

Quyền xem chỉ đọc metadata của học liệu (``visibility.is_visible``); chủ ghi trên đoạn đã lập chỉ mục không mở thêm
quyền. Đường gửi ra ngoài (Gemini) vẫn coi chủ ghi trên đoạn là có chủ.
"""
import unittest
from types import SimpleNamespace
from unittest import mock

from vskr.service import Service

# Mỗi mục ghi rõ khác biệt của kế hoạch 07 mà nó ghim.
VIDEOS = {
    "pub": {"video_id": "pub", "title": "Chung", "visibility": "public", "url": "https://youtu.be/pub"},
    "mine": {"video_id": "mine", "title": "Của u1", "owner_id": "u1", "visibility": "private",
             "url": "https://youtu.be/mine"},
    # D1: meta thiếu chủ, chỉ đoạn ghi chủ.
    "legacy": {"video_id": "legacy", "title": "Meta thiếu chủ", "visibility": "private", "url": "https://youtu.be/legacy"},
    # D2: các đoạn ghi hai chủ khác nhau.
    "multi": {"video_id": "multi", "title": "Nhiều chủ", "visibility": "private", "url": "https://youtu.be/multi"},
    # D3: khoá cũ ``owner``; index.py chỉ chép ``owner_id`` xuống đoạn nên đoạn không có chủ.
    "oldkey": {"video_id": "oldkey", "title": "Khoá owner cũ", "owner": "u1", "visibility": "private",
               "url": "https://youtu.be/oldkey"},
    # D4: chủ dạng cũ ``u:<id>``.
    "uprefix": {"video_id": "uprefix", "title": "Chủ dạng u:", "owner_id": "u:u1", "visibility": "private",
                "url": "https://youtu.be/uprefix"},
}
CHUNKS = [
    {"video_id": "pub"},
    {"video_id": "mine", "owner_id": "u1"},
    {"video_id": "legacy", "owner_id": "u1"},
    {"video_id": "multi", "owner_id": "u1"},
    {"video_id": "multi", "owner_id": "u2"},
    {"video_id": "oldkey"},
    {"video_id": "uprefix", "owner_id": "u:u1"},
]
# Người xem -> (owner_id, shared_only, admin) và các video được thấy.
VIEWERS = {
    "u1": (("u1", False, False), {"pub", "mine", "oldkey", "uprefix"}),
    "u2": (("u2", False, False), {"pub"}),
    "khach": (("g:h:khach", True, False), {"pub"}),
    "admin": ((None, False, True), set(VIDEOS)),
}


def fake_service(meta=None, document_meta=None, chunks=None):
    """``Service`` giả chỉ có phần dữ liệu luật quyền xem cần, không nạp mô hình."""
    service = object.__new__(Service)
    service.meta = dict(VIDEOS if meta is None else meta)
    service.document_meta = dict(document_meta or {})
    service.index = SimpleNamespace(chunks=list(CHUNKS if chunks is None else chunks))
    service.cfg = {}
    return service


class TestServiceVisibleSources(unittest.TestCase):
    def test_each_viewer_sees_exactly_the_sources_its_metadata_allows(self):
        service = fake_service()
        for name, ((owner_id, shared_only, admin), expected) in VIEWERS.items():
            with self.subTest(viewer=name):
                self.assertEqual(service._visible_sources(owner_id, shared_only, admin, None), expected)

    def test_owner_written_only_on_chunks_does_not_open_search(self):
        """D1, D2: đoạn ghi chủ u1 nhưng meta không có chủ thì u1 không tìm được; trước đây được (mượn chủ của đoạn)."""
        visible = fake_service()._visible_sources("u1", False, False, None)
        self.assertNotIn("legacy", visible)
        self.assertNotIn("multi", visible)
        self.assertNotIn("multi", fake_service()._visible_sources("u2", False, False, None))

    def test_project_filter_still_counts_only_chunks_of_that_project(self):
        meta = {"a": {"video_id": "a", "owner_id": "u1", "visibility": "private", "project_id": "p1"},
                "b": {"video_id": "b", "owner_id": "u1", "visibility": "private", "project_id": "p2"},
                "pub": VIDEOS["pub"]}
        chunks = [{"video_id": "a", "owner_id": "u1", "project_id": "p1"},
                  {"video_id": "b", "owner_id": "u1", "project_id": "p2"}, {"video_id": "pub"}]
        service = fake_service(meta=meta, chunks=chunks)
        self.assertEqual(service._visible_sources("u1", False, False, "p1"), {"a"})
        self.assertEqual(service._visible_sources("u1", False, False, None), {"a", "b", "pub"})

    def test_documents_use_document_metadata(self):
        service = fake_service(meta={}, document_meta={"d1": {"document_id": "d1", "owner_id": "u1"}},
                               chunks=[{"document_id": "d1", "owner_id": "u1"}])
        self.assertEqual(service._visible_sources("u1", False, False, None), {"d1"})
        self.assertEqual(service._visible_sources("u2", False, False, None), set())


class TestServiceGeminiEgress(unittest.TestCase):
    """Đường gửi ra ngoài chặt hơn quyền xem: chủ ghi trên đoạn vẫn chặn khi meta thiếu chủ."""

    def _ask_gemini(self, meta, chunk):
        service = fake_service(meta={chunk["video_id"]: meta}, chunks=[chunk])
        res = {"answer": "local", "found": False}
        with mock.patch("vskr.service.router.ask_gemini", return_value=(None, {"status": "answered"})) as ask:
            out_res, _, info = service._ask_gemini("câu hỏi", res, [{"chunk": chunk}], "local_refused")
        return out_res, info, ask

    def test_public_meta_without_owner_but_owned_chunk_is_not_sent(self):
        _, info, ask = self._ask_gemini({"video_id": "v", "visibility": "public"}, {"video_id": "v", "owner_id": "u1"})
        ask.assert_not_called()
        self.assertEqual(info["status"], "not_public")

    def test_admin_approved_or_unowned_public_is_sent(self):
        for meta, chunk in (({"video_id": "v", "visibility": "public"}, {"video_id": "v"}),
                            ({"video_id": "v", "visibility": "public", "visibility_set_by": "admin"},
                             {"video_id": "v", "owner_id": "u1"})):
            with self.subTest(meta=meta, chunk=chunk):
                _, _, ask = self._ask_gemini(meta, chunk)
                ask.assert_called_once()
                self.assertEqual(ask.call_args.args[2], [{"chunk": chunk}])


if __name__ == "__main__":
    unittest.main()
