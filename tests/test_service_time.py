"""Hỏi theo mốc thời gian: chọn đoạn theo thời gian, giữ lọc quyền xem, ghi chú gửi LLM."""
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


if __name__ == "__main__":
    unittest.main()
