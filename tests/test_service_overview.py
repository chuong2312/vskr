"""Định tuyến câu hỏi tổng quan trong Service.ask (cờ retrieval.overview_route)."""
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.test_integration import FakeEmbedder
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

    def test_specific_topic_summary_is_not_routed(self):
        _, _, by_time, plain = self._ask("Tóm tắt phần nói về B-tree", time_video_id="pub")
        by_time.assert_not_called()
        plain.assert_called_once()


if __name__ == "__main__":
    unittest.main()
