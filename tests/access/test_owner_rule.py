"""Luật chủ sở hữu / quyền xem kiểm ở từng điểm vào trên cùng một bộ dữ liệu mẫu (kế hoạch 07, mục #16).

Quyền xem chỉ đọc metadata của học liệu (``visibility.is_visible``); chủ ghi trên đoạn đã lập chỉ mục không mở thêm
quyền. Đường gửi ra ngoài (Gemini) vẫn coi chủ ghi trên đoạn là có chủ.
"""
import json
import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.retrieval.test_hyde import HydeEmbedder
from vskr.api import handlers
from vskr.config import load_config, video_dir
from vskr.llm import gemini
from vskr.retrieval import index as index_mod
from vskr.service import Service
from vskr.util import write_json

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


class TestGeminiEgressEndToEnd(unittest.TestCase):
    """Chạy thật chỉ mục, ``Service`` và ``llm.router``; chỉ giả lập ``gemini.generate`` và câu trả lời local (không gọi
    mạng hay Ollama). Video công khai có meta thiếu chủ nhưng đoạn ghi chủ ``u1``: không đường Gemini nào được gửi."""

    LEGACY = {"video_id": "legacy", "title": "Meta cũ thiếu chủ", "duration": 60, "url": "u", "visibility": "public"}

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cfg = load_config()
        cfg["paths"]["data_dir"] = str(cls.tmp)
        cfg["chunk"]["min_chars"] = 5
        cfg["chunk"]["contextual"] = False
        cfg["knowledge_graph"]["extract_relations"] = False
        cfg["retrieval"]["rerank"] = {**cfg["retrieval"]["rerank"], "enabled": False}
        cfg["retrieval"]["overview_route"] = True
        cfg["gemini"] = {**cfg["gemini"], "enabled": True, "overview": True, "overview_roles": ["admin", "user"],
                         "escalate_on_refusal_roles": ["admin", "user"], "deep_roles": ["admin"]}
        meta_path = video_dir(cfg, "legacy") / "meta.json"
        # Lập chỉ mục khi meta còn ghi chủ để đoạn mang owner_id (index.py chép từ meta), rồi ghi lại meta không có chủ.
        write_json(meta_path, {**cls.LEGACY, "owner_id": "u1"})
        write_json(video_dir(cfg, "legacy") / "transcript.json",
                   {"segments": [{"start": 0, "end": 30, "text": "khoá chính xác định bản ghi duy nhất"}]})
        with mock.patch("sys.stdout"):
            index_mod.build(cfg, HydeEmbedder())
        write_json(meta_path, cls.LEGACY)
        with mock.patch("vskr.service.Embedder", return_value=HydeEmbedder()):
            cls.service = Service(cfg)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.assertNotIn("owner_id", self.service.meta["legacy"])
        self.assertTrue(all(c.get("owner_id") == "u1" for c in self.service.index.chunks))

    def _ask(self, question, local, *, approved=False, **kwargs):
        """Hỏi qua ``Service.ask``; ``approved`` cho meta dấu admin đã duyệt (đối chứng: lúc đó phải gửi được)."""
        generate = mock.Mock(return_value={"text": "Khoá chính [1].", "finish_reason": "STOP", "model": "gemini-x",
                                           "cached": False, "usage": {}})
        meta = {**self.LEGACY, "visibility_set_by": "admin"} if approved else dict(self.LEGACY)
        # Câu hỏi thường không qua cổng nhận diện tổng quan (cổng đó gọi LLM phân loại).
        overview_route = kwargs.get("intent") == "overview"
        with mock.patch.dict(self.service.meta, {"legacy": meta}), \
                mock.patch.dict(self.service.cfg["retrieval"], {"overview_route": overview_route}), \
                mock.patch("vskr.service.answer_question", return_value=dict(local)), \
                mock.patch("vskr.qa.call_ollama", side_effect=AssertionError("Không được gọi Ollama thật")), \
                mock.patch.object(gemini, "generate", generate):
            result = self.service.ask(question, llm_lock=threading.Lock(), **kwargs)
        return result, generate

    def test_refused_question_is_not_escalated(self):
        refused = {"answer": "Không tìm thấy.", "found": False, "cited": False, "no_sources": True, "source_ns": []}
        result, generate = self._ask("khoá chính là gì", refused, owner_id="u2")
        generate.assert_not_called()
        self.assertEqual((result["answered_by"], result["gemini"]["reason"], result["gemini"]["status"]),
                         ("local", "local_refused", "not_public"))
        result, generate = self._ask("khoá chính là gì", refused, owner_id="u2", approved=True)
        generate.assert_called_once()  # đối chứng: đường này thật sự chạy tới Gemini khi được phép
        self.assertEqual(result["answered_by"], "gemini")

    def test_deep_question_is_not_sent(self):
        answered = {"answer": "Khoá chính [1].", "found": True, "cited": True, "no_sources": False, "source_ns": [1]}
        result, generate = self._ask("khoá chính là gì", answered, admin=True, deep=True)
        generate.assert_not_called()
        self.assertEqual((result["answered_by"], result["gemini"]["reason"], result["gemini"]["status"]),
                         ("local", "deep", "not_public"))
        result, generate = self._ask("khoá chính là gì", answered, admin=True, deep=True, approved=True)
        generate.assert_called_once()
        self.assertEqual(result["answered_by"], "gemini")

    def test_video_overview_is_not_sent(self):
        direct_generate = mock.Mock()
        with mock.patch.object(gemini, "generate", direct_generate):
            res, hits, info = self.service._overview_by_gemini(self.service.retriever, "legacy", 0.0, 30.0, [],
                                                               {"legacy"}, "user")
        direct_generate.assert_not_called()
        self.assertEqual((res, hits, info), (None, None, {"reason": "overview", "status": "not_public"}))
        answered = {"answer": "Tổng quan [1].", "found": True, "cited": True, "no_sources": False, "source_ns": [1]}
        result, generate = self._ask("Tóm tắt video này", answered, owner_id="u2", time_video_id="legacy",
                                     intent="overview")
        generate.assert_not_called()
        self.assertEqual((result["answered_by"], result["gemini"]["status"]), ("local", "not_public"))
        result, generate = self._ask("Tóm tắt video này", answered, owner_id="u2", time_video_id="legacy",
                                     intent="overview", approved=True)
        generate.assert_called_once()
        self.assertEqual(result["answered_by"], "gemini")


DOCUMENTS = {
    "d-mine": {"document_id": "d-mine", "title": "Tài liệu của u1", "owner_id": "u1", "visibility": "private"},
    "d-legacy": {"document_id": "d-legacy", "title": "Tài liệu meta thiếu chủ", "visibility": "private"},  # D1
    "d-oldkey": {"document_id": "d-oldkey", "title": "Tài liệu khoá owner cũ", "owner": "u1",
                 "visibility": "private"},  # D3
}
DOCUMENT_CHUNKS = [
    {"document_id": "d-mine", "owner_id": "u1"},
    {"document_id": "d-legacy", "owner_id": "u1"},
    {"document_id": "d-oldkey"},
]
DOCUMENTS_SEEN = {"u1": {"d-mine", "d-oldkey"}, "u2": set(), "khach": set(), "admin": set(DOCUMENTS)}


class TestLibraryEntryPoints(unittest.TestCase):
    """Thư viện, ``indexed_and_visible`` và ``source_is_visible`` cho cùng kết quả với tìm kiếm."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        for document_id, meta in DOCUMENTS.items():
            root = Path(self.temp.name) / "documents" / document_id
            root.mkdir(parents=True)
            (root / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
            (root / "sections.json").write_text(json.dumps({"chunks": [{"section": 1}]}), encoding="utf-8")
        self.service = fake_service(document_meta=DOCUMENTS, chunks=CHUNKS + DOCUMENT_CHUNKS)
        for patcher in (mock.patch.dict(os.environ, {"VSKR__PATHS__DATA_DIR": self.temp.name}),
                        mock.patch.dict(handlers.runtime.state, {"service": self.service})):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_catalog_lists_exactly_what_search_allows(self):
        for name, ((owner_id, shared_only, admin), expected) in VIEWERS.items():
            with self.subTest(viewer=name):
                catalog = handlers.library.public_catalog(owner_id=owner_id, shared_only=shared_only, admin=admin)
                self.assertEqual({item["video_id"] for item in catalog["videos"]}, expected)
                self.assertEqual({item["document_id"] for item in catalog["documents"]}, DOCUMENTS_SEEN[name])
                self.assertEqual(self.service._visible_sources(owner_id, shared_only, admin, None),
                                 expected | DOCUMENTS_SEEN[name])

    def test_indexed_and_visible_and_source_check_agree_with_the_catalog(self):
        for name, ((owner_id, shared_only, admin), expected) in VIEWERS.items():
            for kind, ids, seen in (("video", VIDEOS, expected), ("document", DOCUMENTS, DOCUMENTS_SEEN[name])):
                for source_id in ids:
                    with self.subTest(viewer=name, kind=kind, source=source_id):
                        self.assertEqual(handlers.library.indexed_and_visible(
                            kind, source_id, owner_id, shared_only=shared_only, admin=admin), source_id in seen)
                        if not admin:  # source_is_visible không có quyền admin
                            self.assertEqual(handlers.library.source_is_visible(
                                kind, source_id, owner_id, shared_only=shared_only), source_id in seen)

    def test_owner_written_only_on_chunks_is_not_listed_or_opened(self):
        """D1, D2: trước đây thư viện hiện ``legacy``/``d-legacy`` cho u1 (và ``multi`` cho một trong hai chủ) nhưng mở thì 404."""
        catalog = handlers.library.public_catalog(owner_id="u1")
        self.assertNotIn("legacy", {item["video_id"] for item in catalog["videos"]})
        self.assertNotIn("d-legacy", {item["document_id"] for item in catalog["documents"]})
        for viewer in ("u1", "u2"):
            self.assertNotIn("multi", {item["video_id"] for item in handlers.library.public_videos(owner_id=viewer)})
            self.assertFalse(handlers.library.indexed_and_visible("video", "multi", viewer))

    def test_mine_scope_follows_the_owner_in_metadata(self):
        """D3: tab "Của tôi" so chủ ghi trong meta (kể cả khoá cũ ``owner``, chủ dạng ``u:``), không so chủ của đoạn."""
        mine = handlers.library.public_catalog(owner_id="u1", owned_only=True)
        self.assertEqual({item["video_id"] for item in mine["videos"]}, {"mine", "oldkey", "uprefix"})
        self.assertEqual({item["document_id"] for item in mine["documents"]}, {"d-mine", "d-oldkey"})
        self.assertEqual(handlers.library.public_catalog(owner_id="u2", owned_only=True),
                         {"videos": [], "documents": []})

    def test_review_fields_go_to_the_owner_in_metadata_only(self):
        mine = {item["video_id"]: item for item in handlers.library.public_videos(owner_id="u1")}
        self.assertEqual(mine["oldkey"]["visibility"], "private")
        self.assertEqual(mine["uprefix"]["visibility"], "private")
        self.assertNotIn("visibility", mine["pub"])
        admin_view = {item["video_id"]: item for item in handlers.library.public_videos(admin=True)}
        self.assertNotIn("visibility", admin_view["mine"])

    def test_material_missing_from_the_index_is_hidden_even_for_admin(self):
        self.service.meta["chua-xong"] = {"video_id": "chua-xong", "visibility": "public", "url": "https://youtu.be/x"}
        self.assertNotIn("chua-xong", {item["video_id"] for item in handlers.library.public_videos(admin=True)})
        self.assertFalse(handlers.library.indexed_and_visible("video", "chua-xong", None, admin=True))


class TestOwnerActions(unittest.TestCase):
    """Xoá nội dung của mình và đổi quyền xem dùng cùng luật "chủ" với quyền xem (D4)."""

    def setUp(self):
        from fastapi import HTTPException

        from vskr.api import public

        self.public, self.HTTPException = public, HTTPException
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.meta_path = Path(self.temp.name) / "videos" / "v1" / "meta.json"
        self.meta_path.parent.mkdir(parents=True)
        for patcher in (mock.patch.dict(os.environ, {"VSKR__PATHS__DATA_DIR": self.temp.name}),
                        mock.patch.dict(handlers.runtime.state, {"service": None})):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _write(self, **owner):
        self.meta_path.write_text(json.dumps({"video_id": "v1", "visibility": "pending", **owner}), encoding="utf-8")

    def _request(self, user):
        payload = self.public.VisibilityPayload(visibility="private")
        return self.public.request_visibility("video", "v1", payload, user=user)

    def test_legacy_u_prefixed_owner_can_withdraw_and_delete_own_content(self):
        """Trước đây người học "1" xem được nội dung riêng tư của chủ ``u:1`` nhưng rút về riêng tư hay xoá thì 404."""
        self._write(owner_id="u:1")
        self.assertEqual(self._request({"user_id": "1"}), {"id": "v1", "visibility": "private"})
        with mock.patch.object(handlers.library, "delete_video", return_value={"deleted": True}) as delete:
            self.assertEqual(self.public.delete_my_content("video", "v1", user={"user_id": "1"}), {"deleted": True})
        delete.assert_called_once_with("v1")

    def test_other_identities_and_unowned_material_stay_404(self):
        cases = [({"owner_id": "u:1"}, {"user_id": "2"}),
                 ({"owner_id": "learner-a"}, {"guest": True, "user_id": None, "owner": "g:h:khach"}),
                 ({}, {"user_id": "1"})]  # không có chủ (admin nạp): không người học nào là chủ
        for owner, user in cases:
            with self.subTest(owner=owner, user=user):
                self._write(**owner)
                with self.assertRaises(self.HTTPException) as ctx:
                    self._request(user)
                self.assertEqual(ctx.exception.status_code, 404)
                with mock.patch.object(handlers.library, "delete_video") as delete, \
                        self.assertRaises(self.HTTPException) as ctx:
                    self.public.delete_my_content("video", "v1", user=user)
                self.assertEqual(ctx.exception.status_code, 404)
                delete.assert_not_called()

    def test_guest_owner_and_legacy_owner_key_still_match(self):
        for owner, user in (({"owner_id": "g:h:khach"}, {"guest": True, "user_id": None, "owner": "g:h:khach"}),
                            ({"owner": "learner-a"}, {"user_id": "learner-a"})):
            with self.subTest(owner=owner):
                self._write(**owner)
                self.assertEqual(self._request(user)["visibility"], "private")


if __name__ == "__main__":
    unittest.main()
