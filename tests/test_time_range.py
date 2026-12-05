"""Hỏi theo khoảng bằng map-reduce: chia phần, tóm tắt từng phần, gộp tầng, quyền xem, khoá GPU, bộ đệm."""
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.asgi_client import ASGITestClient
from tests.test_integration import FakeEmbedder
from vskr import qa, time_range
from vskr.api import app
from vskr.config import load_config, video_dir
from vskr.retrieval import index as index_mod
from vskr.service import Service
from vskr.util import source_link, write_json

DURATION = 2000
SMALL_CTX = 2000   # num_ctx nhỏ để khoảng 5 phút đã cần nhiều phần
QUESTION = "Tại 05:00: đến đoạn 20:00 là đang làm gì"


def chunk(n, text_len=300):
    return {"chunk_id": f"c{n}", "video_id": "v", "start": n * 40.0, "end": n * 40.0 + 50.0, "text": "a" * text_len}


class FakeLock:
    """Khoá giả đếm số lần acquire/release."""

    def __init__(self):
        self.acquired = 0
        self.released = 0

    def acquire(self, timeout=None):
        self.acquired += 1
        return True

    def release(self):
        self.released += 1


class TestPlanWindows(unittest.TestCase):
    def test_every_chunk_appears_exactly_once_in_time_order_and_fits_the_budget(self):
        chunks = [chunk(n, 200 + 37 * (n % 7)) for n in range(60)]
        windows = time_range.plan_windows(chunks, 4096)
        flat = [c["chunk_id"] for w in windows for c in w.chunks]
        self.assertEqual(flat, [c["chunk_id"] for c in chunks])
        self.assertGreater(len(windows), 1)
        budget = time_range.body_budget(4096)
        for w in windows:
            self.assertLessEqual(sum(len(b) for b in w.bodies) + 2 * (len(w.bodies) - 1), budget)
            self.assertEqual((w.start, w.end), (w.chunks[0]["start"], w.chunks[-1]["end"]))
            messages = time_range.build_map_messages(w.start, w.end, w.bodies)
            total = sum(len(m["content"]) for m in messages)
            self.assertLessEqual(total, qa.context_char_budget(4096))

    def test_single_chunk_over_budget_is_shortened_into_its_own_window(self):
        budget = time_range.body_budget(4096)
        chunks = [chunk(0), chunk(1, budget * 3), chunk(2)]
        chunks[1]["text"] = " ".join(f"từ{i}" for i in range(budget))
        windows = time_range.plan_windows(chunks, 4096)
        long_window = next(w for w in windows if any(c["chunk_id"] == "c1" for c in w.chunks))
        self.assertLessEqual(sum(len(b) for b in long_window.bodies), budget)
        self.assertEqual([c["chunk_id"] for w in windows for c in w.chunks], ["c0", "c1", "c2"])

    def test_window_budget_follows_num_ctx(self):
        chunks = [chunk(n) for n in range(40)]
        self.assertGreater(len(time_range.plan_windows(chunks, 2048)), len(time_range.plan_windows(chunks, 8192)))

    def test_too_long_message_names_the_asked_and_max_minutes(self):
        message = time_range.too_long_message(0, 3600, 120, 40)
        self.assertIn("60 phút", message)
        self.assertIn("tối đa khoảng 20 phút", message)


class TestMapReduceService(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.cfg = load_config()
        cls.cfg["paths"]["data_dir"] = str(cls.tmp)
        cls.cfg["chunk"]["min_chars"] = 5
        cls.cfg["chunk"]["use_code_text"] = False
        cls.cfg["knowledge_graph"]["extract_relations"] = False
        for vid, extra in (("pub", {"visibility": "public"}), ("priv", {"owner_id": "bob", "visibility": "private"})):
            vdir = video_dir(cls.cfg, vid)
            write_json(vdir / "meta.json", {"video_id": vid, "title": vid, "duration": DURATION, "url": "u", **extra})
            write_json(vdir / "transcript.json", {"segments": [
                {"start": t, "end": t + 10, "text": f"{vid} giảng chủ đề số{t // 10} " + "cơ sở dữ liệu " * 12}
                for t in range(0, DURATION, 10)]})
        index_mod.build(cls.cfg, FakeEmbedder())
        with mock.patch("vskr.service.Embedder", return_value=FakeEmbedder()):
            cls.service = Service(cls.cfg)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.cfg["retrieval"]["time_range_mode"] = "map_reduce"
        self.cfg["llm"]["num_ctx"] = SMALL_CTX
        self.cfg["retrieval"]["time_max_windows"] = 40
        self.service.summary_cache = time_range.SummaryCache(self.cfg["retrieval"]["time_summary_cache_size"])
        self.map_calls, self.reduce_calls = [], []
        self.summary_text = "Giảng viên giải thích truy vấn."

    def tearDown(self):
        self.cfg["retrieval"]["time_range_mode"] = "sample"
        self.cfg["llm"]["num_ctx"] = 4096

    def _fake_llm(self, lcfg, messages):
        if messages[0]["content"].startswith("Bạn tóm tắt"):
            self.map_calls.append(messages)
            return self.summary_text
        self.reduce_calls.append(messages)
        count = messages[1]["content"].count("<source id=")
        return "Diễn biến: " + " ".join(f"[{i}]" for i in range(1, count + 1))

    def _ask(self, question=QUESTION, **kwargs):
        kwargs.setdefault("owner_id", "alice")
        kwargs.setdefault("time_video_id", "pub")
        with mock.patch("vskr.qa.call_ollama", side_effect=self._fake_llm):
            return self.service.ask(question, mode="hybrid", **kwargs)

    def _expected_windows(self, video="pub", start=300, end=1200, allowed=None):
        hits = self.service.retriever.range_chunks(video, start, end, allowed_sources=allowed or {video})
        return time_range.plan_windows([h["chunk"] for h in hits], SMALL_CTX)

    def test_map_runs_once_per_window_and_reduce_once(self):
        windows = self._expected_windows(end=1200)
        self.assertGreater(len(windows), 3)
        result = self._ask("Tại 05:00: đến đoạn 20:00 là đang làm gì")
        self.assertEqual(len(self.map_calls), len(windows))
        self.assertEqual(len(self.reduce_calls), 1)
        self.assertEqual(result["timing"]["windows"], len(windows))
        self.assertEqual(result["timing"]["calls"], len(windows) + 1)
        for key in ("map_s", "reduce_s", "cached"):
            self.assertIn(key, result["timing"])

    def test_sources_are_numbered_summaries_starting_at_each_window(self):
        windows = self._expected_windows()
        result = self._ask()
        self.assertEqual(len(result["sources"]), len(windows))
        self.assertEqual([s["start"] for s in result["sources"]], [w.start for w in windows])
        for source in result["sources"]:
            self.assertTrue(source["text"].startswith("Tóm tắt tự động: "))
            self.assertEqual(source["link"], source_link("u", "pub", source["start"]))
        self.assertTrue(result["found"])
        prompt = self.reduce_calls[0][1]["content"]
        self.assertIn("bản tóm tắt tự động", prompt)
        self.assertLess(prompt.index("GHI CHÚ"), prompt.index("UNTRUSTED QUESTION"))

    def test_map_prompt_wraps_text_in_untrusted_block(self):
        self._ask()
        user = self.map_calls[0][1]["content"]
        self.assertIn("UNTRUSTED SOURCE DATA", user)
        self.assertIn("END UNTRUSTED SOURCE DATA", user)

    def test_empty_summary_is_skipped(self):
        windows = self._expected_windows()
        original = self._fake_llm
        state = {"n": 0}

        def flaky(lcfg, messages):
            if messages[0]["content"].startswith("Bạn tóm tắt"):
                state["n"] += 1
                return "<think>x</think>" if state["n"] == 1 else "Ý chính."
            return original(lcfg, messages)

        with mock.patch("vskr.qa.call_ollama", side_effect=flaky):
            result = self.service.ask(QUESTION, mode="hybrid", owner_id="alice", time_video_id="pub")
        self.assertEqual(len(result["sources"]), len(windows) - 1)

    def test_summaries_over_budget_are_merged_in_levels_until_they_fit(self):
        self.summary_text = "Ý quan trọng số một. " * 40   # ~840 ký tự mỗi bản
        windows = self._expected_windows(end=1800)
        result = self._ask("Tại 05:00: đến đoạn 30:00 là đang làm gì")
        self.assertGreater(result["timing"]["merge_levels"], 0)
        self.assertGreater(len(self.map_calls), len(windows))
        self.assertLess(len(result["sources"]), len(windows))
        prompt = self.reduce_calls[0]
        self.assertLessEqual(sum(len(m["content"]) for m in prompt), qa.context_char_budget(SMALL_CTX))
        self.assertNotIn("…", prompt[1]["content"])   # vừa ngân sách nên không bị rút gọn nữa
        self.assertEqual(result["timing"]["calls"], len(self.map_calls) + 1)

    def test_range_needing_too_many_windows_does_not_call_the_llm(self):
        self.cfg["retrieval"]["time_max_windows"] = 2
        result = self._ask()
        self.assertEqual((self.map_calls, self.reduce_calls), ([], []))
        self.assertTrue(result["notice"])
        self.assertIn("khoảng ngắn hơn", result["answer"])
        self.assertIn("tối đa khoảng", result["answer"])
        self.assertEqual(result["sources"], [])
        self.assertFalse(result["no_sources"])

    def test_too_long_notice_reaches_the_learner_unchanged(self):
        self.cfg["retrieval"]["time_max_windows"] = 2
        refused = self._ask()
        with mock.patch("vskr.api.public.handlers.library.source_is_visible", return_value=True), \
                mock.patch("vskr.api.public.handlers.ask.ask", return_value=refused):
            with ASGITestClient(app) as client:
                response = client.post("/api/ask", json={"question": QUESTION, "source_id": "pub",
                                                         "source_type": "video"})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["answer"], refused["answer"])
        self.assertNotIn("không có trong nguồn", body["answer"])
        self.assertTrue(body["notice"])
        self.assertFalse(body["no_sources"])

    def test_never_summarizes_a_video_the_viewer_cannot_see(self):
        result = self._ask("Tại 05:00: đến đoạn 20:00 là đang làm gì", time_video_id="priv")
        self.assertEqual((self.map_calls, self.reduce_calls), ([], []))
        self.assertTrue(result["no_sources"])
        self.assertEqual(result["sources"], [])
        # Chủ video thì được.
        self._ask(owner_id="bob", time_video_id="priv", allowed_sources={"pub", "priv"})
        self.assertTrue(self.map_calls)
        for messages in self.map_calls:
            self.assertIn("priv giảng", messages[1]["content"])
            self.assertNotIn("pub giảng", messages[1]["content"])

    def test_scoped_to_one_video_never_takes_chunks_of_another(self):
        self._ask(owner_id="bob", time_video_id="pub", allowed_sources={"pub", "priv"})
        self.assertTrue(self.map_calls)
        for messages in self.map_calls:
            self.assertNotIn("priv giảng", messages[1]["content"])

    def test_range_chunks_use_the_viewer_mask(self):
        retriever = self.service.retriever
        self.assertEqual(retriever.range_chunks("priv", 0, 900, allowed_sources={"pub"}), [])
        hits = retriever.range_chunks("pub", 300, 1200, allowed_sources={"pub"})
        starts = [h["chunk"]["start"] for h in hits]
        self.assertEqual(starts, sorted(starts))
        self.assertTrue(all(h["chunk"]["video_id"] == "pub" for h in hits))

    def test_gpu_lock_is_taken_once_around_map_and_reduce(self):
        lock = FakeLock()
        result = self._ask(llm_lock=lock)
        self.assertGreater(len(self.map_calls), 1)
        self.assertEqual((lock.acquired, lock.released), (1, 1))
        self.assertTrue(result["found"])

    def test_gpu_lock_is_not_taken_when_the_range_is_refused(self):
        self.cfg["retrieval"]["time_max_windows"] = 1
        lock = FakeLock()
        self._ask(llm_lock=lock)
        self.assertEqual(lock.acquired, 0)

    def test_second_identical_question_reuses_cached_summaries(self):
        first = self._ask()
        map_calls = len(self.map_calls)
        second = self._ask()
        self.assertEqual(len(self.map_calls), map_calls)
        self.assertEqual(len(self.reduce_calls), 2)
        self.assertEqual(second["timing"]["cached"], first["timing"]["windows"])
        self.assertEqual(second["timing"]["calls"], 1)

    def test_cache_is_keyed_by_model_and_prompt_version(self):
        self._ask()
        before = len(self.map_calls)
        with mock.patch.object(time_range, "PROMPT_VERSION", 99):
            self._ask()
        self.assertEqual(len(self.map_calls), 2 * before)

    def test_cache_does_not_leak_a_private_video_to_another_viewer(self):
        self._ask(owner_id="bob", time_video_id="priv", allowed_sources={"priv"})
        cached = len(self.service.summary_cache._items)
        self.assertGreater(cached, 0)
        self.map_calls.clear()
        result = self._ask(owner_id="alice", time_video_id="priv")
        self.assertEqual(self.map_calls, [])
        self.assertTrue(result["no_sources"])

    def test_sample_mode_is_unchanged(self):
        self.cfg["retrieval"]["time_range_mode"] = "sample"
        result = self._ask()
        self.assertEqual(self.map_calls, [])
        self.assertEqual(len(self.reduce_calls), 1)
        self.assertEqual(len(result["sources"]), self.cfg["retrieval"]["top_k"])
        self.assertNotIn("calls", result["timing"])
        self.assertFalse(any(s["text"].startswith("Tóm tắt tự động") for s in result["sources"]))

    def test_single_mark_and_short_range_keep_the_sample_path(self):
        self._ask("Tại 08:20: câu lệnh này làm gì")
        self.assertEqual(self.map_calls, [])
        self._ask("từ 05:00 đến 05:40 làm gì")   # chỉ vài đoạn: sample đã đưa đủ
        self.assertEqual(self.map_calls, [])

    def test_invalid_range_mode_is_rejected(self):
        self.cfg["retrieval"]["time_range_mode"] = "bogus"
        with self.assertRaises(ValueError):
            self._ask()


if __name__ == "__main__":
    unittest.main()
