"""Định tuyến câu hỏi tổng quan trong Service.ask (cờ retrieval.overview_route)."""
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.test_integration import FakeEmbedder
from vskr import time_range
from vskr.retrieval.question_intent import is_overview_question
from vskr.config import load_config, video_dir
from vskr.retrieval import index as index_mod
from vskr.service import Service
from vskr.util import write_json

DURATION = 600
OVERVIEW = "Tóm tắt video này"


class TestOverviewRoute(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.cfg = load_config()
        cls.cfg["paths"]["data_dir"] = str(cls.tmp)
        cls.cfg["chunk"]["min_chars"] = 5
        cls.cfg["chunk"]["code_text_method"] = "diff"
        cls.cfg["knowledge_graph"]["extract_relations"] = False
        cls.cfg["retrieval"]["rerank"]["enabled"] = False
        cls.cfg["retrieval"]["time_range_mode"] = "sample"
        vdir = video_dir(cls.cfg, "pub")
        write_json(vdir / "meta.json", {"video_id": "pub", "title": "pub", "duration": DURATION, "url": "u",
                                        "visibility": "public"})
        write_json(vdir / "transcript.json", {"segments": [
            {"start": t, "end": t + 10, "text": f"pub giảng chủ đề số{t // 10} về cơ sở dữ liệu"}
            for t in range(0, DURATION, 10)]})
        index_mod.build(cls.cfg, FakeEmbedder())
        with mock.patch("vskr.service.Embedder", return_value=FakeEmbedder()):
            cls.service = Service(cls.cfg)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.cfg["retrieval"]["overview_route"] = True
        self.service._overview_router = None
        self.addCleanup(setattr, self.service, "_overview_router", None)
        self.addCleanup(self.cfg["retrieval"].pop, "overview_route", None)

    def _ask(self, question, **kwargs):
        """Trả ``(kết quả, LLM đã gọi?, spy search_time, spy search)``; LLM giả."""
        retriever = self.service.retriever
        with mock.patch("vskr.qa.call_ollama", return_value="Trả lời [1]") as llm, \
                mock.patch.object(retriever, "search_time", wraps=retriever.search_time) as by_time, \
                mock.patch.object(retriever, "search", wraps=retriever.search) as plain:
            result = self.service.ask(question, mode="hybrid", owner_id="alice", **kwargs)
        return result, llm.called, by_time, plain

    def test_overview_with_video_reads_the_whole_video_range(self):
        video_end = max(c["end"] for c in self.service.index.chunks if c["video_id"] == "pub")
        result, llm_called, by_time, plain = self._ask(OVERVIEW, time_video_id="pub")
        self.assertTrue(llm_called)
        plain.assert_not_called()
        args = by_time.call_args.args
        self.assertEqual((args[1], args[2], args[3]), ("pub", 0.0, float(video_end)))
        self.assertEqual(args[0], OVERVIEW)
        self.assertEqual(result["time_window"], {"start": 0.0, "end": float(video_end)})
        self.assertEqual(result["timing"]["route"], "overview")

    def test_overview_without_video_returns_notice_and_skips_llm(self):
        result, llm_called, by_time, plain = self._ask(OVERVIEW)
        self.assertFalse(llm_called)
        by_time.assert_not_called()
        plain.assert_not_called()
        self.assertTrue(result["notice"])
        self.assertEqual(result["sources"], [])
        self.assertIn("chọn một video", result["answer"])
        self.assertEqual(result["timing"]["route"], "overview")

    def test_overview_with_explicit_time_range_keeps_time_behaviour(self):
        result, llm_called, by_time, _ = self._ask("Tóm tắt nội dung chính từ 1:00 đến 2:00", time_video_id="pub")
        self.assertTrue(llm_called)
        self.assertEqual(result["time_window"], {"start": 60.0, "end": 120.0})
        self.assertNotIn("route", result["timing"])

    def test_overview_with_time_from_field_keeps_time_behaviour(self):
        result, _, _, _ = self._ask(OVERVIEW, time_video_id="pub", time_from=100, time_to=200)
        self.assertEqual(result["time_window"], {"start": 100.0, "end": 200.0})
        self.assertNotIn("route", result["timing"])

    def test_flag_off_is_unchanged(self):
        self.cfg["retrieval"]["overview_route"] = False
        result, llm_called, by_time, plain = self._ask(OVERVIEW, time_video_id="pub")
        by_time.assert_not_called()
        plain.assert_called_once()
        self.assertIsNone(result["time_window"])
        self.assertNotIn("route", result["timing"])
        result, llm_called, _, _ = self._ask(OVERVIEW)  # không chọn video: vẫn tìm kiếm thường và gọi LLM
        self.assertTrue(llm_called)
        self.assertNotIn("notice", result)

    def test_non_overview_question_with_flag_on_is_unchanged(self):
        for kwargs in ({"time_video_id": "pub"}, {}):
            result, llm_called, by_time, plain = self._ask("Cơ sở dữ liệu là gì?", **kwargs)
            self.assertTrue(llm_called)
            by_time.assert_not_called()
            plain.assert_called_once()
            self.assertIsNone(result["time_window"])
            self.assertNotIn("route", result["timing"])

    def test_single_document_scope_keeps_normal_search(self):
        result, _, by_time, plain = self._ask("Tóm tắt tài liệu này", allowed_sources={"doc-1"})
        plain.assert_called_once()
        by_time.assert_not_called()
        self.assertNotIn("notice", result)
        self.assertNotIn("route", result["timing"])

    def test_library_and_project_scope_get_the_choose_video_notice(self):
        for kwargs in ({}, {"allowed_sources": {"pub", "doc-1"}}, {"project_id": "p1"}):
            result, llm_called, _, plain = self._ask(OVERVIEW, **kwargs)
            self.assertFalse(llm_called, kwargs)
            plain.assert_not_called()
            self.assertTrue(result["notice"], kwargs)

    def test_semantic_router_catches_question_the_rules_miss(self):
        question = "Câu hỏi tổng quan kiểu lạ mà luật không nhận ra"
        self.assertFalse(is_overview_question(question))
        self.service._overview_router = None
        with mock.patch("vskr.service.OverviewRouter") as router_cls:
            router_cls.return_value.is_overview.return_value = True
            result, llm_called, by_time, plain = self._ask(question, time_video_id="pub")
        by_time.assert_called_once()
        plain.assert_not_called()
        self.assertEqual(result["timing"]["route"], "overview")
        router_cls.assert_called_once_with(self.service.embedder, self.cfg["retrieval"]["overview_route_threshold"],
                                           self.cfg["retrieval"]["overview_route_margin"])

    def test_semantic_router_library_scope_gets_notice(self):
        self.service._overview_router = None
        with mock.patch("vskr.service.OverviewRouter") as router_cls:
            router_cls.return_value.is_overview.return_value = True
            result, llm_called, _, _ = self._ask("Tổng hợp nội dung tất cả các bài giảng đang có")
        self.assertFalse(llm_called)
        self.assertTrue(result["notice"])

    def test_router_is_not_built_when_rules_match_or_flag_is_off(self):
        self.service._overview_router = None
        with mock.patch("vskr.service.OverviewRouter") as router_cls:
            self._ask(OVERVIEW, time_video_id="pub")
            self.cfg["retrieval"]["overview_route"] = False
            self._ask("Câu hỏi bất kỳ", time_video_id="pub")
        router_cls.assert_not_called()

    def test_specific_topic_summary_is_not_routed(self):
        _, _, by_time, plain = self._ask("Tóm tắt phần nói về B-tree", time_video_id="pub")
        by_time.assert_not_called()
        plain.assert_called_once()


class TestOverviewMapReduce(unittest.TestCase):
    """Đường map_reduce với câu tổng quan (num_ctx nhỏ để cả video cần nhiều phần)."""

    DURATION = 1000
    SMALL_CTX = 2000

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.cfg = load_config()
        cls.cfg["paths"]["data_dir"] = str(cls.tmp)
        cls.cfg["chunk"]["min_chars"] = 5
        cls.cfg["chunk"]["code_text_method"] = "diff"
        cls.cfg["knowledge_graph"]["extract_relations"] = False
        cls.cfg["retrieval"]["rerank"]["enabled"] = False
        cls.cfg["retrieval"]["time_range_mode"] = "map_reduce"
        cls.cfg["retrieval"]["time_max_windows"] = 40
        cls.cfg["retrieval"]["time_answer_budget_ctx"] = cls.SMALL_CTX
        cls.cfg["llm"]["num_ctx"] = cls.SMALL_CTX
        cls.cfg["retrieval"]["overview_route"] = True
        for vid, extra in (("pub", {"visibility": "public"}), ("priv", {"owner_id": "bob", "visibility": "private"})):
            vdir = video_dir(cls.cfg, vid)
            write_json(vdir / "meta.json", {"video_id": vid, "title": vid, "duration": cls.DURATION, "url": "u", **extra})
            write_json(vdir / "transcript.json", {"segments": [
                {"start": t, "end": t + 10, "text": f"{vid} giảng chủ đề số{t // 10} " + "cơ sở dữ liệu " * 12}
                for t in range(0, cls.DURATION, 10)]})
        index_mod.build(cls.cfg, FakeEmbedder())
        with mock.patch("vskr.service.Embedder", return_value=FakeEmbedder()):
            cls.service = Service(cls.cfg)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.service.summary_cache = time_range.SummaryCache(self.cfg["retrieval"]["time_summary_cache_size"])
        self.saved_guest = self.cfg["limits"]["guest"]["time_max_windows"]
        self.addCleanup(self.cfg["limits"]["guest"].__setitem__, "time_max_windows", self.saved_guest)
        self.map_calls, self.reduce_calls = [], []

    def _fake_llm(self, lcfg, messages):
        if messages[0]["content"].startswith("Bạn tóm tắt"):
            self.map_calls.append(messages)
            return "Giảng viên giải thích truy vấn."
        self.reduce_calls.append(messages)
        count = messages[1]["content"].count("<source id=")
        return "Tổng quan " + " ".join(f"[{i}]" for i in range(1, count + 1))

    def _ask(self, question, **kwargs):
        kwargs.setdefault("owner_id", "alice")
        kwargs.setdefault("time_video_id", "pub")
        with mock.patch("vskr.qa.call_ollama", side_effect=self._fake_llm):
            return self.service.ask(question, mode="hybrid", **kwargs)

    def test_overview_runs_map_per_window_then_reduce_once(self):
        hits = self.service.retriever.range_chunks("pub", 0.0, float(self.DURATION), allowed_sources={"pub"})
        windows = time_range.plan_windows([h["chunk"] for h in hits], self.SMALL_CTX)
        self.assertGreater(len(windows), 3)
        result = self._ask(OVERVIEW)
        self.assertEqual(len(self.map_calls), len(windows))
        self.assertEqual(len(self.reduce_calls), 1)
        self.assertEqual(result["timing"]["route"], "overview")
        self.assertEqual(result["timing"]["windows"], len(windows))
        self.assertEqual([s["start"] for s in result["sources"]], [w.start for w in windows])

    def test_visibility_mask_is_passed_through_on_overview_path(self):
        retriever = self.service.retriever
        with mock.patch.object(retriever, "range_chunks", wraps=retriever.range_chunks) as spy:
            self._ask(OVERVIEW, owner_id="alice")
        self.assertEqual(spy.call_args.kwargs["allowed_sources"], {"pub"})  # video riêng của bob bị che
        result = self._ask(OVERVIEW, time_video_id="priv", owner_id="alice")  # alice không được xem video này
        self.assertEqual(result["sources"], [])

    def test_guest_cap_on_overview_uses_overview_wording(self):
        self.cfg["limits"]["guest"]["time_max_windows"] = 1
        result = self._ask(OVERVIEW, guest=True)
        self.assertTrue(result["notice"])
        self.assertEqual(self.map_calls, [])
        self.assertIn("Video này dài", result["answer"])
        self.assertIn("Tóm tắt từ 0:00 đến", result["answer"])
        self.assertIn("đăng nhập", result["answer"])
        self.assertNotIn("Khoảng thời gian bạn hỏi", result["answer"])
        self.assertEqual(result["timing"]["route"], "overview")

    def test_guest_cap_on_real_range_keeps_range_wording(self):
        self.cfg["limits"]["guest"]["time_max_windows"] = 1
        result = self._ask("Tóm tắt nội dung chính từ 0:00 đến 15:00", guest=True)
        self.assertTrue(result["notice"])
        self.assertIn("Khoảng thời gian bạn hỏi", result["answer"])
        self.assertNotIn("route", result["timing"])


if __name__ == "__main__":
    unittest.main()
