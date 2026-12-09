"""Hỏi theo mốc thời gian: chọn đoạn theo thời gian, giữ lọc quyền xem, ghi chú gửi LLM."""
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from tests.test_integration import FakeEmbedder
from vskr import qa, time_range
from vskr.config import ROOT, load_config, video_dir
from vskr.retrieval import index as index_mod
from vskr.retrieval.time_query import is_overview_query
from vskr.service import Service
from vskr.util import fmt_time, source_link, write_json

DURATION = 2000


class TestTimeQueries(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.cfg = load_config()
        cls.cfg["paths"]["data_dir"] = str(cls.tmp)
        cls.cfg["chunk"]["min_chars"] = 5
        cls.cfg["chunk"]["code_text_method"] = "diff"
        cls.cfg["knowledge_graph"]["extract_relations"] = False
        cls.cfg["retrieval"]["time_range_mode"] = "sample"  # lớp này kiểm cách sample (map_reduce: tests/test_time_range.py)
        for vid, extra in (("pub", {"visibility": "public"}), ("priv", {"owner_id": "bob", "visibility": "private"})):
            vdir = video_dir(cls.cfg, vid)
            write_json(vdir / "meta.json", {"video_id": vid, "title": vid, "duration": DURATION, "url": "u", **extra})
            write_json(vdir / "transcript.json", {"segments": [
                {"start": t, "end": t + 10, "text": f"{vid} giảng chủ đề số{t // 10} về cơ sở dữ liệu"}
                for t in range(0, DURATION, 10)]})
        # Video có khe im lặng 300–1500 giây: không có đoạn nào trong khe.
        gdir = video_dir(cls.cfg, "gap")
        write_json(gdir / "meta.json", {"video_id": "gap", "title": "gap", "duration": DURATION, "url": "u",
                                        "visibility": "public"})
        write_json(gdir / "transcript.json", {"segments": [
            {"start": t, "end": t + 10, "text": f"gap giảng chủ đề số{t // 10} về mạng máy tính"}
            for t in [*range(0, 300, 10), *range(1500, DURATION, 10)]]})
        write_json(video_dir(cls.cfg, "pub") / "code_text.diff.json", {"rows": [
            {"start": 322, "end": 350, "text": "select 1"}, {"start": 600, "end": 640, "text": "select 2"}]})
        index_mod.build(cls.cfg, FakeEmbedder())
        with mock.patch("vskr.service.Embedder", return_value=FakeEmbedder()):
            cls.service = Service(cls.cfg)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _ask(self, question, **kwargs):
        """Gọi ``Service.ask`` với LLM giả; trả ``(kết quả, tin nhắn gửi LLM hoặc None)``."""
        with mock.patch("vskr.qa.call_ollama", return_value="Trả lời [1]") as llm:
            result = self.service.ask(question, mode="hybrid", **kwargs)
        return result, (llm.call_args.args[1][1]["content"] if llm.called else None)

    def test_single_mark_only_takes_chunks_in_the_window(self):
        hits = self.service.retriever.search_time("câu lệnh này làm gì", "pub", 500, allowed_sources={"pub"})
        window = float(self.cfg["retrieval"]["time_window_s"])
        self.assertEqual(len(hits), self.cfg["retrieval"]["top_k"])
        for hit in hits:
            self.assertEqual(hit["chunk"]["video_id"], "pub")
            self.assertGreater(hit["chunk"]["end"], 500 - window)
            self.assertLess(hit["chunk"]["start"], 500 + window)

    def test_single_mark_always_includes_the_chunk_at_that_moment(self):
        retriever, top_k = self.service.retriever, self.cfg["retrieval"]["top_k"]
        for mark in range(130, DURATION - 130, 37):
            for query in ("câu lệnh này làm gì", f"chủ đề số{(mark - 100) // 10} là gì"):
                hits = retriever.search_time(query, "pub", mark, allowed_sources={"pub"})
                starts = [h["chunk"]["start"] for h in hits]
                self.assertEqual(len(hits), top_k)
                self.assertEqual(starts, sorted(starts), "đoạn phải theo thứ tự thời gian")
                self.assertTrue(any(h["chunk"]["start"] <= mark <= h["chunk"]["end"] for h in hits),
                                f"mốc {mark} với câu {query!r}: thiếu đoạn chứa mốc, có {starts}")

    def test_mark_or_range_in_a_gap_takes_the_nearest_chunks(self):
        retriever, top_k = self.service.retriever, self.cfg["retrieval"]["top_k"]
        for start, end in ((900, None), (700, 1100)):
            hits = retriever.search_time("x", "gap", start, end, allowed_sources={"gap"})
            self.assertEqual(len(hits), top_k)
            self.assertTrue(all(h["chunk"]["video_id"] == "gap" for h in hits))
            starts = [h["chunk"]["start"] for h in hits]
            self.assertEqual(starts, sorted(starts))
            # Gần nhất là các đoạn ngay trước khe (kết thúc ở 300) hoặc ngay sau khe (bắt đầu ở 1500).
            self.assertTrue(all(h["chunk"]["end"] <= 300 or h["chunk"]["start"] >= 1500 for h in hits))
            self.assertTrue(all(h.get("time_nearby") for h in hits))
        result, prompt = self._ask("từ 10:00 đến 20:00 làm gì", owner_id="alice", time_video_id="gap")
        self.assertFalse(result["no_sources"])
        self.assertIn("không nằm trong lúc được hỏi", prompt)  # ghi chú nói rõ nguồn ở ngoài khoảng
        _, prompt = self._ask("từ 01:00 đến 02:00 làm gì", owner_id="alice", time_video_id="gap")
        self.assertNotIn("không nằm trong lúc được hỏi", prompt)

    def test_single_mark_picks_distinct_chunks_and_top_k_one_is_the_chunk_at_the_mark(self):
        retriever = self.service.retriever
        for mark in range(130, DURATION - 130, 53):
            hits = retriever.search_time("chủ đề số3 là gì", "pub", mark, allowed_sources={"pub"})
            ids = [h["idx"] for h in hits]
            self.assertEqual(len(ids), len(set(ids)), f"mốc {mark}: đoạn bị lấy hai lần")
            (only,) = retriever.search_time("chủ đề số3 là gì", "pub", mark, top_k=1, allowed_sources={"pub"})
            self.assertLessEqual(only["chunk"]["start"], mark)
            self.assertGreaterEqual(only["chunk"]["end"], mark)

    def test_single_mark_bm25_uses_the_viewer_mask(self):
        retriever = self.service.retriever
        with mock.patch.object(retriever.index.bm25, "scores", wraps=retriever.index.bm25.scores) as scores:
            retriever.search_time("chủ đề", "pub", 500, allowed_sources={"pub"})
        mask = scores.call_args.kwargs["allowed_docs"]
        self.assertIsNotNone(mask)
        self.assertEqual({c["video_id"] for c, ok in zip(retriever.index.chunks, mask) if ok}, {"pub"})

    def test_short_range_takes_every_chunk_in_time_order(self):
        hits = self.service.retriever.search_time("x", "pub", 100, 140, allowed_sources={"pub"})
        expected = sorted(c["start"] for c in self.service.index.chunks
                          if c["video_id"] == "pub" and c["end"] > 100 and c["start"] < 140)
        self.assertLessEqual(len(expected), self.cfg["retrieval"]["top_k"])
        self.assertEqual([h["chunk"]["start"] for h in hits], expected)

    def test_long_range_is_spread_evenly_in_time_order(self):
        hits = self.service.retriever.search_time("x", "pub", 200, 1500, allowed_sources={"pub"})
        starts = [h["chunk"]["start"] for h in hits]
        self.assertEqual(len(starts), self.cfg["retrieval"]["top_k"])
        self.assertEqual(starts, sorted(starts))
        self.assertLess(starts[0], 230)
        self.assertGreater(starts[-1], 1470)
        gaps = [b - a for a, b in zip(starts, starts[1:])]
        self.assertLess(max(gaps) - min(gaps), 120)

    def test_never_returns_chunks_of_a_video_the_viewer_cannot_see(self):
        retriever = self.service.retriever
        self.assertEqual(retriever.search_time("x", "priv", 100, 800, allowed_sources={"pub"}), [])
        self.assertEqual(retriever.search_time("x", "priv", 500, allowed_sources={"pub"}), [])
        result, prompt = self._ask("Tại 08:20: đến đoạn 13:20 là đang làm gì", owner_id="alice",
                                   time_video_id="priv")
        self.assertTrue(result["no_sources"])
        self.assertIsNone(prompt)  # không có nguồn thì không gọi LLM

    def test_owner_can_ask_by_time_on_their_private_video(self):
        result, prompt = self._ask("Tại 08:20: đến đoạn 13:20 là đang làm gì", owner_id="bob",
                                   time_video_id="priv")
        self.assertFalse(result["no_sources"])
        self.assertIn("priv giảng", prompt)
        self.assertNotIn("pub giảng", prompt)

    def test_other_video_chunks_are_not_taken_when_scoped_to_one_video(self):
        _, prompt = self._ask("Tại 08:20: đến đoạn 13:20 là đang làm gì", owner_id="bob",
                              allowed_sources={"pub", "priv"}, time_video_id="pub")
        self.assertIn("pub giảng", prompt)
        self.assertNotIn("priv giảng", prompt)

    def test_range_prompt_has_time_note_and_code_screens_but_sources_stay_numbered(self):
        result, prompt = self._ask("Tại 05:00: đến đoạn 11:00 là đang làm gì", owner_id="alice",
                                   time_video_id="pub")
        self.assertIn("GHI CHÚ CỦA HỆ THỐNG", prompt)
        self.assertIn("05:00–11:00", prompt)
        self.assertIn("05:22–05:50", prompt)
        self.assertIn("10:00–10:40", prompt)
        self.assertEqual(prompt.count("<source id="), self.cfg["retrieval"]["top_k"])
        self.assertEqual(result["time_window"], {"start": 300.0, "end": 660.0})
        self.assertLess(prompt.index("GHI CHÚ"), prompt.index("UNTRUSTED QUESTION"))

    def test_structured_time_from_works_without_text_and_text_range_wins(self):
        result, _ = self._ask("câu lệnh này làm gì", owner_id="alice", time_video_id="pub", time_from=500)
        self.assertEqual(result["time_window"], {"start": 500.0, "end": None})
        result, _ = self._ask("từ 05:00 đến 06:00 làm gì", owner_id="alice", time_video_id="pub", time_from=900)
        self.assertEqual(result["time_window"], {"start": 300.0, "end": 360.0})

    def test_mark_beyond_the_video_is_ignored_and_end_is_clamped(self):
        result, _ = self._ask("Tại 59:00: câu lệnh này làm gì", owner_id="alice", time_video_id="pub")
        self.assertIsNone(result["time_window"])
        result, _ = self._ask("từ 30:00 đến 59:00 làm gì", owner_id="alice", time_video_id="pub")
        self.assertEqual(result["time_window"]["end"], float(DURATION))

    def test_without_a_selected_video_the_old_behavior_is_unchanged(self):
        with mock.patch.object(self.service.retriever, "search_time") as by_time:
            result, prompt = self._ask("Tại 08:20: chủ đề số50 là gì", owner_id="alice")
        by_time.assert_not_called()
        self.assertIsNone(result["time_window"])
        self.assertNotIn("GHI CHÚ CỦA HỆ THỐNG", prompt)


class TestPartSummariesAndOverview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.cfg = load_config()
        cls.cfg["paths"]["data_dir"] = str(cls.tmp)
        cls.cfg["chunk"]["min_chars"] = 5
        cls.cfg["chunk"]["use_code_text"] = False
        cls.cfg["knowledge_graph"]["extract_relations"] = False
        vdir = video_dir(cls.cfg, "pub")
        write_json(vdir / "meta.json", {
            "video_id": "pub", "youtube_id": "yt_pub", "title": "Bài giảng CSDL",
            "duration": DURATION, "url": "https://youtu.be/yt_pub", "visibility": "public",
        })
        write_json(vdir / "transcript.json", {"segments": [
            {"start": t, "end": t + 10, "text": f"pub giảng chủ đề số{t // 10} " + "cơ sở dữ liệu " * 12}
            for t in range(0, DURATION, 10)]})
        pdir = video_dir(cls.cfg, "priv")
        write_json(pdir / "meta.json", {
            "video_id": "priv", "title": "Riêng", "duration": DURATION, "url": "u",
            "owner_id": "bob", "visibility": "private",
        })
        write_json(pdir / "transcript.json", {"segments": [
            {"start": t, "end": t + 10, "text": f"priv giảng chủ đề số{t // 10}"}
            for t in range(0, DURATION, 10)]})
        index_mod.build(cls.cfg, FakeEmbedder())
        with mock.patch("vskr.service.Embedder", return_value=FakeEmbedder()):
            cls.service = Service(cls.cfg)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self._saved = {
            "mode": self.cfg["retrieval"]["time_range_mode"],
            "budget": self.cfg["retrieval"]["time_answer_budget_ctx"],
            "overview": self.cfg["retrieval"].get("overview_spread", False),
            "num_ctx": self.cfg["llm"]["num_ctx"],
        }
        self.service.summary_cache = time_range.SummaryCache(self.cfg["retrieval"]["time_summary_cache_size"])

    def tearDown(self):
        self.cfg["retrieval"]["time_range_mode"] = self._saved["mode"]
        self.cfg["retrieval"]["time_answer_budget_ctx"] = self._saved["budget"]
        self.cfg["retrieval"]["overview_spread"] = self._saved["overview"]
        self.cfg["llm"]["num_ctx"] = self._saved["num_ctx"]

    def test_map_reduce_returns_all_leaf_part_summaries_even_after_merge(self):
        self.cfg["retrieval"]["time_range_mode"] = "map_reduce"
        self.cfg["llm"]["num_ctx"] = 2000
        self.cfg["retrieval"]["time_answer_budget_ctx"] = 2000
        hits = self.service.retriever.range_chunks("pub", 300, 1800, allowed_sources={"pub"})
        windows = time_range.plan_windows([h["chunk"] for h in hits], 2000)
        self.assertGreater(len(windows), 4)
        leaf_counter = {"n": 0}

        def fake_llm(_lcfg, messages):
            if messages[0]["content"].startswith("Bạn tóm tắt"):
                leaf_counter["n"] += 1
                return f"Ý quan trọng phần {leaf_counter['n']}. " * 35  # đủ dài để kích hoạt gộp tầng
            count = messages[1]["content"].count("<source id=")
            return "Tổng hợp: " + " ".join(f"[{i}]" for i in range(1, count + 1))

        with mock.patch("vskr.qa.call_ollama", side_effect=fake_llm):
            result = self.service.ask("Từ 05:00 đến 30:00 giảng viên làm gì?", mode="hybrid",
                                      owner_id="alice", time_video_id="pub")
        self.assertGreater(result["timing"]["merge_levels"], 0)
        self.assertLess(len(result["sources"]), len(windows))
        parts = result.get("part_summaries")
        self.assertIsNotNone(parts)
        self.assertEqual(len(parts), len(windows))
        self.assertEqual([p["n"] for p in parts], list(range(1, len(windows) + 1)))
        self.assertEqual([p["start"] for p in parts], [w.start for w in windows])
        for w, part in zip(windows, parts):
            self.assertEqual(part["source_type"], "video")
            self.assertEqual(part["video_id"], "pub")
            self.assertEqual(part["youtube_id"], "yt_pub")
            self.assertEqual(part["title"], "Bài giảng CSDL")
            self.assertEqual(part["end"], w.end)
            self.assertEqual(part["label"], f"{fmt_time(w.start)}-{fmt_time(w.end)}")
            self.assertTrue(part["text"].startswith("Ý quan trọng phần "))
            self.assertEqual(part["link"], source_link("https://youtu.be/yt_pub", "pub", w.start))

    def test_sample_fallback_does_not_emit_part_summaries(self):
        self.cfg["retrieval"]["time_range_mode"] = "map_reduce"
        self.cfg["llm"]["num_ctx"] = 2000
        self.cfg["retrieval"]["time_answer_budget_ctx"] = 2000

        def empty_map(_lcfg, messages):
            if messages[0]["content"].startswith("Bạn tóm tắt"):
                return ""
            return "Trả lời [1]"

        with mock.patch("vskr.qa.call_ollama", side_effect=empty_map):
            result = self.service.ask("Từ 05:00 đến 20:00 giảng viên làm gì?", mode="hybrid",
                                      owner_id="alice", time_video_id="pub")
        self.assertEqual(result["timing"]["fallback"], "sample")
        self.assertNotIn("part_summaries", result)

    def test_is_overview_query_distinguishes_overview_from_specific_questions(self):
        positives = [
            "Tóm tắt bài giảng",
            "Tóm tắt nội dung chính theo từng phần",
            "Ý chính của bài giảng là gì?",
            "Giải thích khái niệm quan trọng nhất",
            "Bài giảng nói về gì?",
            "Nội dung chính của video là gì?",
            "Các chương chính trong video",
            "Tổng quan bài học hôm nay",
            "Give me an overview of the lecture",
            "Video summary please",
        ]
        negatives = [
            "",
            "Hàm sigmoid là gì?",
            "psql là gì?",
            "cách tạo tablespace",
            "Tại 05:00: tóm tắt bài giảng",
            "Từ 05:00 đến 10:00 bài giảng nói về gì?",
            "Giải thích khái niệm chuẩn hoá 3NF",
        ]
        for query in positives:
            with self.subTest(positive=query):
                self.assertTrue(is_overview_query(query))
        for query in negatives:
            with self.subTest(negative=query):
                self.assertFalse(is_overview_query(query))

    def test_overview_spread_defaults_off_and_spreads_evenly_when_enabled(self):
        shipped = yaml.safe_load((ROOT / "configs" / "models.yaml").read_text(encoding="utf-8"))
        self.assertIs(shipped["retrieval"]["overview_spread"], False)

        # Mặc định tắt: dùng đường tìm kiếm thường, không có ghi chú rải đều.
        self.cfg["retrieval"]["overview_spread"] = False
        with mock.patch("vskr.qa.call_ollama", return_value="Trả lời [1]") as llm:
            off_result = self.service.ask("Tóm tắt nội dung chính của video", mode="hybrid",
                                          owner_id="alice", time_video_id="pub")
        off_prompt = llm.call_args.args[1][1]["content"]
        self.assertNotIn("rải đều từ đầu đến cuối", off_prompt)
        self.assertIsNone(off_result["time_window"])

        # Bật overview_spread: lấy top_k đoạn rải đều từ đầu đến cuối video đang chọn.
        self.cfg["retrieval"]["overview_spread"] = True
        with mock.patch("vskr.qa.call_ollama", return_value="Tổng quan [1] [2] [3] [4] [5]") as llm:
            on_result = self.service.ask("Tóm tắt nội dung chính của video", mode="hybrid",
                                         owner_id="alice", time_video_id="pub")
        on_prompt = llm.call_args.args[1][1]["content"]
        self.assertIn("GHI CHÚ CỦA HỆ THỐNG", on_prompt)
        self.assertIn("rải đều từ đầu đến cuối bài giảng", on_prompt)
        self.assertIsNone(on_result["time_window"])
        starts = [s["start"] for s in on_result["sources"]]
        self.assertEqual(len(starts), self.cfg["retrieval"]["top_k"])
        self.assertEqual(starts, sorted(starts))
        self.assertLess(starts[0], 50)
        self.assertGreater(starts[-1], DURATION - 100)

        # Câu hỏi cụ thể vẫn đi đường tìm kiếm thường dù overview_spread bật.
        with mock.patch("vskr.qa.call_ollama", return_value="Trả lời [1]") as llm:
            self.service.ask("psql là gì?", mode="hybrid", owner_id="alice", time_video_id="pub")
        self.assertNotIn("rải đều từ đầu đến cuối", llm.call_args.args[1][1]["content"])

        # Không làm lộ video riêng tư của người khác.
        with mock.patch("vskr.qa.call_ollama", return_value="Trả lời [1]") as llm:
            priv_result = self.service.ask("Tóm tắt bài giảng", mode="hybrid",
                                           owner_id="alice", time_video_id="priv")
        self.assertTrue(priv_result["no_sources"])
        self.assertFalse(llm.called)


if __name__ == "__main__":
    unittest.main()
