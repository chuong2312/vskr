"""Định tuyến câu hỏi tổng quan trong Service.ask (cờ retrieval.overview_route)."""
import os
import shutil
import threading
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.test_integration import FakeEmbedder
from vskr import qa, time_range
from vskr.retrieval.question_intent import OverviewGate, is_overview_question
from vskr.config import load_config, video_dir
from vskr.llm import gemini, router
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
        # Nền "cờ tắt" đặt tường minh, không dựa vào mặc định trong repo (bật từ 2026-12-19, kế hoạch 08 §10);
        # test về luật bật cờ bằng mock.patch.dict.
        cls.cfg["retrieval"]["overview_no_infer"] = False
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
        self.service._overview_gate = mock.Mock()
        self.service._overview_gate.similarity.return_value = 0.0  # mặc định: cổng loại hết, không gọi LLM phân loại
        self.service._overview_cache.clear()
        self.addCleanup(setattr, self.service, "_overview_gate", None)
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

    def test_specific_topic_summary_is_not_routed(self):
        _, _, by_time, plain = self._ask("Tóm tắt phần nói về B-tree", time_video_id="pub")
        by_time.assert_not_called()
        plain.assert_called_once()

    def _user_prompts(self, question, **kwargs):
        """``(kết quả, các tin nhắn user đã gửi LLM giả theo thứ tự)``."""
        prompts = []

        def fake(lcfg, messages):
            prompts.append(messages[1]["content"])
            return "Trả lời [1]"

        with mock.patch("vskr.qa.call_ollama", side_effect=fake):
            result = self.service.ask(question, mode="hybrid", owner_id="alice", **kwargs)
        return result, prompts

    def test_no_infer_flag_adds_the_rule_only_to_the_overview_answer(self):
        rule = qa.OVERVIEW_NO_INFER_RULE
        questions = (OVERVIEW, "Cơ sở dữ liệu là gì?", "Tóm tắt nội dung chính từ 1:00 đến 2:00")
        off = {q: self._user_prompts(q, time_video_id="pub")[1] for q in questions}
        with mock.patch.dict(self.cfg["retrieval"], {"overview_no_infer": True}):
            on = {q: self._user_prompts(q, time_video_id="pub") for q in questions}
        result, overview_prompts = on[OVERVIEW]
        self.assertEqual(result["timing"]["route"], "overview")  # đường sample của câu tổng quan
        self.assertEqual(len(overview_prompts), 1)
        self.assertNotIn(rule, off[OVERVIEW][0])
        self.assertIn(rule, overview_prompts[0])
        self.assertEqual(overview_prompts[0].replace("\n" + rule, ""), off[OVERVIEW][0])  # khác đúng dòng luật
        for question in questions[1:]:  # câu hỏi thường và câu hỏi theo khoảng có mốc rõ: giữ nguyên
            self.assertEqual(on[question][1], off[question], question)
            self.assertFalse(any(rule in prompt for prompt in on[question][1]), question)


class FakeLock:
    """Khoá giả đếm acquire/release; ``busy_first`` lần acquire đầu trả False (khe GPU bận)."""

    def __init__(self, busy_first=0):
        self.acquired = self.released = 0
        self.busy_first = busy_first

    def acquire(self, timeout=None):
        if self.busy_first > 0:
            self.busy_first -= 1
            return False
        self.acquired += 1
        return True

    def release(self):
        self.released += 1


class TestOverviewClassifier(unittest.TestCase):
    """Luật, cổng cosine, LLM phân loại, intent và LRU (không cần Ollama)."""

    SPECIFIC_TYPED = "Phần đầu của clip nói gì thế"

    @classmethod
    def setUpClass(cls):
        TestOverviewRoute.setUpClass.__func__(cls)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.cfg["retrieval"]["overview_route"] = True
        self.addCleanup(self.cfg["retrieval"].pop, "overview_route", None)
        self.gate = mock.Mock()
        self.gate.similarity.return_value = 0.9
        self.service._overview_gate = self.gate
        self.service._overview_cache.clear()
        self.addCleanup(setattr, self.service, "_overview_gate", None)
        self.classifier_calls = []
        self.classifier_answer = "TONGQUAN"

    def _fake_llm(self, lcfg, messages):
        if messages[0]["content"].startswith("You classify"):
            self.classifier_calls.append((lcfg, messages))
            if isinstance(self.classifier_answer, Exception):
                raise self.classifier_answer
            return self.classifier_answer
        return "Trả lời [1]"

    def _ask(self, question, **kwargs):
        retriever = self.service.retriever
        kwargs.setdefault("time_video_id", "pub")
        with mock.patch("vskr.qa.call_ollama", side_effect=self._fake_llm), \
                mock.patch.object(retriever, "search_time", wraps=retriever.search_time) as by_time, \
                mock.patch.object(retriever, "search", wraps=retriever.search) as plain:
            result = self.service.ask(question, mode="hybrid", owner_id="alice", **kwargs)
        return result, by_time, plain

    def test_rule_match_needs_no_gate_or_llm(self):
        result, by_time, _ = self._ask(OVERVIEW)
        self.assertEqual(result["timing"]["route_check"], "rule")
        self.assertEqual(self.classifier_calls, [])
        self.gate.similarity.assert_not_called()
        by_time.assert_called_once()

    def test_below_gate_skips_llm_and_searches_normally(self):
        self.gate.similarity.return_value = 0.1
        result, by_time, plain = self._ask(self.SPECIFIC_TYPED)
        self.assertEqual(result["timing"]["route_check"], "router_gate_skip")
        self.assertEqual(self.classifier_calls, [])
        by_time.assert_not_called()
        plain.assert_called_once()

    def test_llm_yes_routes_to_whole_video(self):
        result, by_time, plain = self._ask("Cho mình biết video này dạy gì thế")
        self.assertEqual(result["timing"]["route_check"], "llm_yes")
        self.assertEqual(result["timing"]["route"], "overview")
        self.assertIn("route_check_s", result["timing"])
        plain.assert_not_called()
        self.assertEqual(by_time.call_args.args[2], 0.0)

    def test_llm_no_keeps_normal_search(self):
        self.classifier_answer = "CUTHE"
        result, by_time, plain = self._ask(self.SPECIFIC_TYPED)
        self.assertEqual(result["timing"]["route_check"], "llm_no")
        self.assertNotIn("route", result["timing"])
        by_time.assert_not_called()
        plain.assert_called_once()

    def test_llm_error_or_unreadable_answer_fails_closed(self):
        for answer in (RuntimeError("Không kết nối được Ollama"), TimeoutError("hết giờ"), "không rõ", ""):
            self.service._overview_cache.clear()
            self.classifier_answer = answer
            result, by_time, plain = self._ask("Cho mình biết video này dạy gì thế")
            self.assertEqual(result["timing"]["route_check"], "llm_error", answer)
            self.assertNotIn("route", result["timing"])
            by_time.assert_not_called()
            plain.assert_called_once()

    def test_classifier_call_is_tiny_deterministic_and_uses_answer_model(self):
        self._ask("Cho mình biết video này dạy gì thế")
        lcfg, messages = self.classifier_calls[0]
        self.assertEqual(lcfg["temperature"], 0)
        self.assertEqual(lcfg["num_predict"], self.cfg["retrieval"]["overview_classifier_num_predict"])
        self.assertEqual(lcfg["model"], self.cfg["llm"]["model"])
        self.assertIn("Cho mình biết video này dạy gì thế", messages[1]["content"])

    def test_decision_is_cached_per_normalized_question(self):
        self._ask("Cho mình biết video này dạy gì thế")
        result, _, _ = self._ask("cho minh biet video nay day gi the")  # không dấu, khác hoa thường: cùng khoá
        self.assertEqual(len(self.classifier_calls), 1)
        self.assertEqual(result["timing"]["route_check"], "llm_yes")

    def test_errors_are_not_cached_and_cache_is_bounded(self):
        self.classifier_answer = RuntimeError("x")
        self._ask("Cho mình biết video này dạy gì thế")
        self.classifier_answer = "TONGQUAN"
        self._ask("Cho mình biết video này dạy gì thế")
        self.assertEqual(len(self.classifier_calls), 2)
        self.cfg["retrieval"]["overview_cache_size"] = 1
        self.addCleanup(self.cfg["retrieval"].__setitem__, "overview_cache_size", 256)
        self._ask("Câu một hỏi gì đó")
        self._ask("Câu hai hỏi gì đó")
        self.assertEqual(len(self.service._overview_cache), 1)

    def test_gpu_lock_is_taken_and_released_around_the_classifier_only(self):
        lock = FakeLock()
        self._ask("Cho mình biết video này dạy gì thế", llm_lock=lock)
        self.assertEqual((lock.acquired, lock.released), (2, 2))  # một lần phân loại + một lần trả lời, không giữ lồng
        self.assertEqual(len(self.classifier_calls), 1)

    def test_busy_gpu_slot_fails_closed_without_calling_the_classifier(self):
        lock = FakeLock(busy_first=1)
        result, by_time, plain = self._ask("Cho mình biết video này dạy gì thế", llm_lock=lock)
        self.assertEqual(result["timing"]["route_check"], "llm_error")
        self.assertEqual(self.classifier_calls, [])
        plain.assert_called_once()
        self.assertEqual(lock.acquired, lock.released)

    def test_gate_build_failure_fails_closed_and_backs_off(self):
        self.service._overview_gate = None
        self.service._overview_gate_failed_at = 0.0
        self.addCleanup(setattr, self.service, "_overview_gate_failed_at", 0.0)
        with mock.patch("vskr.service.OverviewGate", side_effect=RuntimeError("embedder lỗi")) as build:
            for _ in range(3):
                result, by_time, plain = self._ask("Cho mình biết video này dạy gì thế")
                self.assertEqual(result["timing"]["route_check"], "llm_error")
                plain.assert_called_once()
            self.assertEqual(build.call_count, 1)  # lỗi được nhớ, không dựng lại mỗi câu hỏi
            self.assertEqual(self.classifier_calls, [])
            self.service._overview_gate_failed_at = 0.0  # hết thời gian chờ thì thử lại
            self._ask("Cho mình biết video này dạy gì thế")
            self.assertEqual(build.call_count, 2)

    def test_cache_hit_does_not_wait_for_the_gate_build_lock(self):
        self._ask("Cho mình biết video này dạy gì thế")  # LLM trả TONGQUAN, vào LRU
        outcome = []
        with self.service._overview_gate_build_lock:  # giả lập một lần dựng cổng đang chạy
            thread = threading.Thread(target=lambda: outcome.append(
                self.service._check_overview("Cho mình biết video này dạy gì thế", None, 10)))
            thread.start()
            thread.join(timeout=3)
            self.assertFalse(thread.is_alive(), "câu trúng LRU bị chặn bởi khoá dựng cổng")
        self.assertEqual(outcome, [(True, "llm_yes")])

    def test_lazy_gate_build_through_service_without_mocking_the_gate(self):
        self.service._overview_gate = None
        self.cfg["retrieval"]["overview_route_gate"] = 2.0  # cosine không vượt 1: cổng loại mọi câu
        self.addCleanup(self.cfg["retrieval"].__setitem__, "overview_route_gate", 0.52)
        result, _, plain = self._ask("Cho mình biết video này dạy gì thế")
        self.assertIsInstance(self.service._overview_gate, OverviewGate)
        self.assertEqual(result["timing"]["route_check"], "router_gate_skip")
        plain.assert_called_once()

    def test_warmup_builds_the_gate_in_background_only_when_flag_is_on(self):
        self.service._overview_gate = None
        thread = self.service.start_overview_warmup()
        thread.join(timeout=10)
        self.assertIsInstance(self.service._overview_gate, OverviewGate)
        self.service._overview_gate = None
        self.cfg["retrieval"]["overview_route"] = False
        self.assertIsNone(self.service.start_overview_warmup())
        self.assertIsNone(self.service._overview_gate)

    def test_intent_overview_skips_detection(self):
        result, by_time, plain = self._ask(self.SPECIFIC_TYPED, intent="overview")
        self.assertEqual(result["timing"]["route_check"], "intent")
        self.assertEqual(result["timing"]["route"], "overview")
        self.assertEqual(self.classifier_calls, [])
        self.gate.similarity.assert_not_called()
        plain.assert_not_called()

    def test_intent_overview_without_video_gets_choose_video_notice(self):
        result, by_time, plain = self._ask(self.SPECIFIC_TYPED, intent="overview", time_video_id=None)
        self.assertTrue(result["notice"])
        self.assertEqual(result["timing"]["route_check"], "intent")
        plain.assert_not_called()

    def test_intent_is_ignored_when_flag_is_off(self):
        self.cfg["retrieval"]["overview_route"] = False
        result, by_time, plain = self._ask(self.SPECIFIC_TYPED, intent="overview")
        self.assertNotIn("route_check", result["timing"])
        plain.assert_called_once()

    def test_library_question_goes_through_the_classifier_then_gets_notice(self):
        result, _, plain = self._ask("Tổng hợp mọi thứ đang có", time_video_id=None)
        self.assertTrue(result["notice"])
        self.assertEqual(result["timing"]["route_check"], "llm_yes")

    def test_single_document_scope_is_not_classified(self):
        result, _, plain = self._ask(self.SPECIFIC_TYPED, time_video_id=None, allowed_sources={"doc-1"})
        self.assertNotIn("route_check", result["timing"])
        self.assertEqual(self.classifier_calls, [])
        plain.assert_called_once()

    def test_request_models_accept_only_the_overview_intent(self):
        from pydantic import ValidationError

        from vskr.api.handlers.ask import AskRequest
        from vskr.api.public import PublicAskRequest

        for model in (AskRequest, PublicAskRequest):
            self.assertEqual(model(question="x", intent="overview").intent, "overview")
            self.assertIsNone(model(question="x").intent)
            with self.assertRaises(ValidationError):
                model(question="x", intent="other")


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
        # Ghi chú tổng quan có cấu trúc (qa.build_time_note(..., overview=True)) dài hơn ghi chú khoảng thường nên ngân
        # sách trả lời cần rộng hơn SMALL_CTX một chút để mọi bản tóm tắt vừa một lần reduce, không phải gộp tầng.
        cls.ANSWER_CTX = 2400
        cls.cfg["retrieval"]["time_answer_budget_ctx"] = cls.ANSWER_CTX
        cls.cfg["llm"]["num_ctx"] = cls.SMALL_CTX
        cls.cfg["retrieval"]["overview_route"] = True
        # Nền "cờ tắt" đặt tường minh (kế hoạch 08 §10): dòng luật làm ghi chú dài hơn nên số phần của map-reduce đổi theo
        # cờ; test về luật bật cờ bằng mock.patch.dict.
        cls.cfg["retrieval"]["overview_no_infer"] = False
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

    def test_no_infer_flag_reaches_the_final_answer_of_the_summary_path_only(self):
        rule = qa.OVERVIEW_NO_INFER_RULE
        # Ngân sách trả lời rộng hơn ANSWER_CTX để ghi chú dài thêm dòng luật không làm phải gộp tầng; nhờ vậy hai lần
        # trả lời cuối chỉ khác đúng dòng luật.
        with mock.patch.dict(self.cfg["retrieval"], {"time_answer_budget_ctx": 3200}):
            with mock.patch.dict(self.cfg["retrieval"], {"overview_no_infer": True}):
                self._ask(OVERVIEW)
            map_calls = len(self.map_calls)
            self._ask(OVERVIEW)  # cờ tắt; bản tóm tắt đã có trong bộ đệm RAM nên chỉ còn lần trả lời cuối
        self.assertGreater(map_calls, 3)
        self.assertEqual(len(self.map_calls), map_calls)
        self.assertEqual(len(self.reduce_calls), 2)
        # Các lần tóm tắt từng phần giữ nguyên prompt.
        self.assertFalse(any(rule in m["content"] for call in self.map_calls for m in call))
        on, off = (call[1]["content"] for call in self.reduce_calls)
        self.assertIn("bản tóm tắt tự động", on)
        self.assertIn(rule, on)
        self.assertNotIn(rule, off)
        self.assertEqual(on.replace("\n" + rule, ""), off)

    def test_no_infer_flag_reaches_the_final_answer_of_the_verbatim_path(self):
        rule = qa.OVERVIEW_NO_INFER_RULE
        with mock.patch.dict(self.cfg["llm"], {"num_ctx": 16384}):  # cả video vừa một phần và vừa ngân sách nguyên văn
            with mock.patch.dict(self.cfg["retrieval"], {"overview_no_infer": True}):
                self._ask(OVERVIEW)
            self._ask(OVERVIEW)
        self.assertEqual(self.map_calls, [])
        self.assertEqual(len(self.reduce_calls), 2)
        on, off = (call[1]["content"] for call in self.reduce_calls)
        self.assertIn("toàn bộ nội dung bài giảng từ đầu đến cuối", on)
        self.assertIn(rule, on)
        self.assertNotIn(rule, off)
        self.assertEqual(on.replace("\n" + rule, ""), off)


def _gemini_out(text, finish="STOP"):
    return {"text": text, "finish_reason": finish, "model": "gemini-x", "cached": False, "usage": {}}


class TestOverviewGemini(unittest.TestCase):
    """Tóm tắt cả video qua Gemini (``gemini.overview``): chỉ video gửi ra ngoài được, câu hỏi chuẩn cố định, không giữ
    khoá GPU; lỗi/hết lượt/không công khai thì quay về đường local. Không gọi Google hay Ollama thật."""

    DURATION = 1000
    SMALL_CTX = 2000
    MAX_SOURCES = 4

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.cfg = load_config()
        cls.cfg["paths"]["data_dir"] = str(cls.tmp)
        cls.cfg["chunk"]["min_chars"] = 5
        cls.cfg["chunk"]["contextual"] = False
        cls.cfg["chunk"]["code_text_method"] = "diff"
        cls.cfg["knowledge_graph"]["extract_relations"] = False
        cls.cfg["retrieval"]["rerank"]["enabled"] = False
        cls.cfg["retrieval"]["time_range_mode"] = "map_reduce"
        cls.cfg["retrieval"]["time_max_windows"] = 40
        cls.cfg["retrieval"]["time_answer_budget_ctx"] = 2400
        cls.cfg["llm"]["num_ctx"] = cls.SMALL_CTX
        cls.cfg["retrieval"]["overview_route"] = True
        cls.cfg["gemini"] = {**cls.cfg["gemini"], "enabled": True, "overview": True,
                             "overview_roles": ["admin", "user", "guest"], "overview_max_sources": cls.MAX_SOURCES}
        for vid, extra in (("pub", {"visibility": "public"}), ("priv", {"owner_id": "bob", "visibility": "private"})):
            vdir = video_dir(cls.cfg, vid)
            write_json(vdir / "meta.json", {"video_id": vid, "title": vid, "duration": cls.DURATION, "url": "u", **extra})
            write_json(vdir / "transcript.json", {"segments": [
                {"start": t, "end": t + 10, "text": f"{vid} giảng chủ đề số{t // 10} " + "cơ sở dữ liệu " * 12}
                for t in range(0, cls.DURATION, 10)]})
        with mock.patch("sys.stdout"):
            index_mod.build(cls.cfg, FakeEmbedder())
        with mock.patch("vskr.service.Embedder", return_value=FakeEmbedder()):
            cls.service = Service(cls.cfg)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"})
        patcher.start()
        self.addCleanup(patcher.stop)
        saved = {key: dict(self.cfg[key]) for key in ("gemini", "retrieval")}
        saved_meta = dict(self.service.meta["pub"])

        def restore():
            for key, value in saved.items():
                self.cfg[key].clear()
                self.cfg[key].update(value)
            self.service.meta["pub"] = saved_meta

        self.addCleanup(restore)
        self.service.summary_cache = time_range.SummaryCache(self.cfg["retrieval"]["time_summary_cache_size"])
        self.map_calls, self.reduce_calls = [], []

    def _fake_llm(self, lcfg, messages):
        if messages[0]["content"].startswith("Bạn tóm tắt"):
            self.map_calls.append(messages)
            return "Giảng viên giải thích truy vấn."
        self.reduce_calls.append(messages)
        count = messages[1]["content"].count("<source id=")
        return "Tổng quan " + " ".join(f"[{i}]" for i in range(1, count + 1))

    def _ask(self, question=OVERVIEW, gemini_out=None, gemini_error=None, **kwargs):
        kwargs.setdefault("owner_id", "alice")
        kwargs.setdefault("time_video_id", "pub")
        generate = mock.Mock(return_value=gemini_out, side_effect=gemini_error)
        lock = mock.Mock(wraps=threading.Lock())
        with mock.patch("vskr.qa.call_ollama", side_effect=self._fake_llm), \
                mock.patch.object(gemini, "generate", generate):
            result = self.service.ask(question, mode="hybrid", llm_lock=lock, **kwargs)
        return result, generate, lock

    def test_public_video_goes_to_gemini_once_with_canonical_question(self):
        found = self.service.retriever.range_chunks("pub", 0.0, float(self.DURATION), allowed_sources={"pub"})
        self.assertGreater(len(found), self.MAX_SOURCES)
        result, generate, lock = self._ask("Tóm tắt giúp mình video này nhé CÂU RIÊNG", intent="overview",
                                           gemini_out=_gemini_out("### Tổng quan\n- Cơ sở dữ liệu [1], [2]."))
        generate.assert_called_once()
        call_cfg, messages = generate.call_args.args
        sent = str(messages)
        self.assertIn(router.CANONICAL_OVERVIEW_QUESTION, sent)
        self.assertNotIn("CÂU RIÊNG", sent)  # chữ người hỏi gõ không ra khỏi máy
        self.assertNotIn("priv giảng", sent)
        self.assertIn("Markdown", sent)  # ghi chú tổng quan có cấu trúc đi kèm
        self.assertEqual(call_cfg["gemini"]["max_output_tokens"], self.cfg["gemini"]["overview_max_output_tokens"])
        self.assertEqual(result["answered_by"], "gemini")
        self.assertEqual((result["gemini"]["reason"], result["gemini"]["n_sources"]), ("overview", self.MAX_SOURCES))
        self.assertEqual(result["timing"]["route"], "overview")
        self.assertIn("gemini_s", result["timing"])
        self.assertEqual([s["n"] for s in result["sources"]], [1, 2])
        self.assertTrue(all(s["video_id"] == "pub" for s in result["sources"]))
        self.assertEqual(result["sources"][0]["start"], 0)
        self.assertEqual((self.map_calls, self.reduce_calls), ([], []))
        lock.acquire.assert_not_called()  # không giữ khoá GPU local khi Gemini trả lời

    def test_whole_video_within_budget_is_sent_verbatim_and_note_says_complete(self):
        self.cfg["gemini"]["overview_num_ctx"] = 200000
        found = self.service.retriever.range_chunks("pub", 0.0, float(self.DURATION), allowed_sources={"pub"})
        result, generate, _ = self._ask(gemini_out=_gemini_out("### Tổng quan\n- Cơ sở dữ liệu [1]."))
        generate.assert_called_once()
        call_cfg, messages = generate.call_args.args
        sent = messages[1]["content"]
        self.assertIs(result["gemini"]["complete"], True)
        for hit in found:  # mọi đoạn của video có nguyên văn trong yêu cầu gửi đi
            self.assertIn(qa._escape_prompt_text(hit["chunk"]["text"]), sent)
        self.assertIn("toàn bộ nội dung bài giảng", sent)
        self.assertEqual(call_cfg["gemini"]["timeout_s"], float(self.cfg["gemini"]["overview_timeout_s"]))
        self.assertEqual(result["answered_by"], "gemini")

    def test_budget_too_small_shortens_sources_and_note_does_not_claim_complete(self):
        # Khoảng 4 nghìn ký tự cho nguồn, trong khi nguyên văn video thử khoảng 23 nghìn ký tự.
        self.cfg["gemini"]["overview_num_ctx"] = 4000
        found = self.service.retriever.range_chunks("pub", 0.0, float(self.DURATION), allowed_sources={"pub"})
        result, generate, _ = self._ask(gemini_out=_gemini_out("### Tổng quan\n- Cơ sở dữ liệu [1]."))
        generate.assert_called_once()
        sent = generate.call_args.args[1][1]["content"]
        self.assertIs(result["gemini"]["complete"], False)
        self.assertFalse(all(qa._escape_prompt_text(hit["chunk"]["text"]) in sent for hit in found))
        self.assertNotIn("toàn bộ nội dung bài giảng", sent)
        self.assertIn("lấy mẫu", sent)
        self.assertEqual(result["answered_by"], "gemini")

    def test_video_over_window_cap_is_still_summarized_by_gemini(self):
        self.cfg["retrieval"]["time_max_windows"] = 1
        result, generate, _ = self._ask(gemini_out=_gemini_out("Tổng quan [1]."))
        generate.assert_called_once()
        self.assertEqual(result["answered_by"], "gemini")
        self.assertFalse(result.get("notice", False))
        # Gemini lỗi thì quay về local: vẫn chặn theo time_max_windows như cũ.
        result, _, _ = self._ask(gemini_error=gemini.GeminiError("lỗi"))
        self.assertTrue(result["notice"])
        self.assertEqual(self.map_calls, [])

    def test_private_video_is_never_sent(self):
        result, generate, _ = self._ask(gemini_out=_gemini_out("x [1]."), owner_id="bob", time_video_id="priv")
        generate.assert_not_called()
        self.assertEqual((result["answered_by"], result["gemini"]["status"]), ("local", "not_public"))
        self.assertGreater(len(self.map_calls), 0)
        self.assertEqual(len(self.reduce_calls), 1)

    def test_owned_public_video_without_admin_approval_is_not_sent(self):
        self.service.meta["pub"] = {**self.service.meta["pub"], "owner_id": "u2"}
        result, generate, _ = self._ask(gemini_out=_gemini_out("x [1]."))
        generate.assert_not_called()
        self.assertEqual(result["gemini"]["status"], "not_public")
        self.service.meta["pub"]["visibility_set_by"] = "admin"
        result, generate, _ = self._ask(gemini_out=_gemini_out("Tổng quan [1]."))
        self.assertEqual(result["answered_by"], "gemini")

    def test_quota_or_error_falls_back_to_structured_local_summary(self):
        for error, status in ((gemini.QuotaExceeded("hết"), "quota"), (gemini.GeminiError("lỗi"), "error")):
            self.map_calls, self.reduce_calls = [], []
            self.service.summary_cache = time_range.SummaryCache(self.cfg["retrieval"]["time_summary_cache_size"])
            result, generate, lock = self._ask(gemini_error=error)
            generate.assert_called_once()
            self.assertEqual((result["answered_by"], result["gemini"]["status"]), ("local", status))
            self.assertGreater(len(self.map_calls), 0)
            self.assertEqual(len(self.reduce_calls), 1)
            self.assertIn("Markdown", self.reduce_calls[0][1]["content"])  # đường local cũng nhận ghi chú có cấu trúc
            lock.acquire.assert_called_once()

    def test_flag_off_or_role_not_allowed_never_calls_gemini(self):
        self.cfg["gemini"]["overview"] = False
        result, generate, _ = self._ask(gemini_out=_gemini_out("x [1]."))
        generate.assert_not_called()
        self.assertEqual(result["answered_by"], "local")
        self.assertNotIn("gemini", result)
        self.cfg["gemini"]["overview"] = True
        self.cfg["gemini"]["overview_roles"] = ["admin"]
        result, generate, _ = self._ask(gemini_out=_gemini_out("x [1]."))
        generate.assert_not_called()
        self.assertEqual(result["answered_by"], "local")

    def test_time_range_question_does_not_use_gemini_overview(self):
        result, generate, _ = self._ask("Từ 0:00 đến 5:00 giảng viên làm gì?", gemini_out=_gemini_out("x [1]."))
        generate.assert_not_called()
        self.assertNotIn("gemini", result)
        self.assertNotIn("route", result["timing"])


if __name__ == "__main__":
    unittest.main()
