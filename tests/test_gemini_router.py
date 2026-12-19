"""Bộ chọn đường local/Gemini (llm.router): khi nào hỏi Gemini, chỉ gửi nguồn công khai, kiểm trích dẫn, lỗi thì giữ
câu trả lời local. Không gọi Ollama hay Google thật (Gemini và answer_question đều được giả lập)."""
import copy
import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from tests.retrieval.test_hyde import HydeEmbedder
from vskr.config import load_config, video_dir
from vskr.llm import fallback, gemini, router
from vskr.retrieval import index as index_mod
from vskr.util import write_json

REFUSED = {"answer": "Không tìm thấy thông tin này trong video.", "found": False, "cited": False, "no_sources": True,
           "source_ns": []}
ANSWERED = {"answer": "Khoá chính [1].", "found": True, "cited": True, "no_sources": False, "source_ns": [1]}
HITS = [{"chunk": {"text": "khoá chính xác định bản ghi"}, "score": 1.0},
        {"chunk": {"text": "khoá ngoại tham chiếu bảng khác"}, "score": 0.5}]


def _cfg(**gemini_over):
    cfg = load_config()
    cfg["gemini"] = {**cfg["gemini"], "enabled": True, **gemini_over}
    return cfg


def _out(text, finish="STOP"):
    return {"text": text, "finish_reason": finish, "model": "gemini-x", "cached": False, "usage": {}}


class TestEscalationReason(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_rules(self):
        cfg = _cfg(escalate_on_refusal_roles=["admin", "user"], deep_roles=["admin"])  # mặc định chỉ admin
        reason = lambda res, hits, role, deep=False: router.escalation_reason(cfg, res, hits, role=role, deep=deep)
        self.assertEqual(reason(REFUSED, HITS, "user"), "local_refused")
        self.assertIsNone(reason(REFUSED, [], "user"))  # cổng min_score chặn: ngoài học liệu
        self.assertIsNone(reason(ANSWERED, HITS, "user"))
        self.assertIsNone(reason(REFUSED, HITS, "guest", deep=True))
        self.assertEqual(reason(ANSWERED, HITS, "admin", deep=True), "deep")
        self.assertIsNone(reason(ANSWERED, HITS, "user", deep=True))  # người học không có quyền "Hỏi sâu"

    def test_off_or_without_key(self):
        self.assertIsNone(router.escalation_reason(_cfg(enabled=False), REFUSED, HITS, role="admin", deep=True))
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            self.assertIsNone(router.escalation_reason(_cfg(), REFUSED, HITS, role="admin", deep=True))

    def test_defaults(self):
        gcfg = load_config()["gemini"]
        self.assertIs(gcfg["enabled"], False)
        self.assertEqual(gcfg["deep_roles"], ["admin"])
        self.assertEqual(gcfg["escalate_on_refusal_roles"], ["admin"])
        self.assertIs(gcfg["overview"], False)  # tóm tắt cả video qua Gemini mặc định tắt
        self.assertEqual(gcfg["overview_roles"], ["admin", "user"])  # khách không kích hoạt Gemini
        self.assertGreaterEqual(int(gcfg["overview_max_sources"]), 1)
        self.assertGreater(int(gcfg["overview_max_output_tokens"]), int(gcfg["max_output_tokens"]))
        # Ngân sách riêng của tóm tắt cả video không nhỏ hơn của Hỏi sâu/từ chối; thời gian chờ thì lớn hơn (kế hoạch 02).
        self.assertGreaterEqual(int(gcfg["overview_num_ctx"]), int(gcfg["num_ctx"]))
        self.assertGreater(float(gcfg["overview_timeout_s"]), float(gcfg["timeout_s"]))


class TestAskGemini(unittest.TestCase):
    def _ask(self, text, finish="STOP"):
        generate = mock.Mock(return_value=_out(text, finish))
        res, info = router.ask_gemini(_cfg(num_ctx=32768), "Khoá chính là gì?", HITS, generate=generate)
        return res, info, generate

    def test_answer_with_valid_citations(self):
        res, info, generate = self._ask("Khoá chính xác định bản ghi [1]; khoá ngoại tham chiếu bảng khác [2].")
        self.assertEqual((res["found"], res["source_ns"], info["status"]), (True, [1, 2], "answered"))
        prompt = generate.call_args.args[1][1]["content"]
        self.assertIn("khoá ngoại tham chiếu bảng khác", prompt)

    def test_rejected_answers(self):
        for text, finish, status in (("Không tìm thấy thông tin này trong video.", "STOP", "refused"),
                                     ("Khoá chính [1] là", "MAX_TOKENS", "truncated"),
                                     ("Khoá chính xác định bản ghi.", "STOP", "no_citation"),
                                     ("Khoá chính [1], theo [7].", "STOP", "bad_citation"),
                                     ("Khoá chính [1-2].", "STOP", "no_citation")):
            res, info, _ = self._ask(text, finish)
            self.assertIsNone(res, text)
            self.assertEqual(info["status"], status)


class TestOverviewRouter(unittest.TestCase):
    """Phần router dùng cho tóm tắt cả video qua Gemini (``Service._overview_by_gemini``)."""

    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_overview_allowed_needs_flag_role_and_key(self):
        cfg = _cfg(overview=True, overview_roles=["admin", "user"])
        self.assertTrue(router.overview_allowed(cfg, role="admin"))
        self.assertTrue(router.overview_allowed(cfg, role="user"))
        self.assertFalse(router.overview_allowed(cfg, role="guest"))
        self.assertFalse(router.overview_allowed(_cfg(overview=False, overview_roles=["admin"]), role="admin"))
        self.assertFalse(router.overview_allowed(_cfg(enabled=False, overview=True, overview_roles=["admin"]),
                                                 role="admin"))
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            self.assertFalse(router.overview_allowed(cfg, role="admin"))

    def test_ask_gemini_sends_note_and_overrides_output_tokens_on_a_copy(self):
        cfg = _cfg(num_ctx=32768)
        before = cfg["gemini"]["max_output_tokens"]
        generate = mock.Mock(return_value=_out("Khoá chính [1]."))
        res, info = router.ask_gemini(cfg, router.CANONICAL_OVERVIEW_QUESTION, HITS, note="GHI CHÚ TỔNG QUAN",
                                      max_output_tokens=4096, generate=generate)
        self.assertEqual(info["status"], "answered")
        call_cfg, messages = generate.call_args.args
        self.assertEqual(call_cfg["gemini"]["max_output_tokens"], 4096)
        self.assertEqual(cfg["gemini"]["max_output_tokens"], before)  # cấu hình gốc không bị đổi
        self.assertIn("GHI CHÚ TỔNG QUAN", messages[1]["content"])
        self.assertIn(router.CANONICAL_OVERVIEW_QUESTION, messages[1]["content"])
        router.ask_gemini(cfg, "Khoá chính là gì?", HITS, generate=generate)
        self.assertIs(generate.call_args.args[0], cfg)  # không truyền trần token thì dùng nguyên cấu hình

    def test_ask_gemini_overrides_budget_and_timeout_on_a_copy(self):
        cfg = _cfg(num_ctx=4096, timeout_s=60)  # còn khoảng 5,6 nghìn ký tự cho 2 nguồn khoảng 6,6 nghìn ký tự mỗi nguồn
        long_hits = [{"chunk": {"text": f"khoá chính đoạn {i} " + "cơ sở dữ liệu quan hệ " * 300}, "score": 1.0}
                     for i in range(2)]
        before = copy.deepcopy(cfg["gemini"])
        generate = mock.Mock(return_value=_out("Khoá chính [1]."))
        router.ask_gemini(cfg, "Khoá chính là gì?", long_hits, generate=generate)
        self.assertIs(generate.call_args.args[0], cfg)
        self.assertNotIn(long_hits[0]["chunk"]["text"], generate.call_args.args[1][1]["content"])  # bị rút gọn
        res, info = router.ask_gemini(cfg, "Khoá chính là gì?", long_hits, max_output_tokens=4096, num_ctx=100000,
                                      timeout_s=180, generate=generate)
        self.assertEqual(info["status"], "answered")
        call_cfg, messages = generate.call_args.args
        for hit in long_hits:  # ngân sách riêng đủ lớn: nguồn giữ nguyên văn
            self.assertIn(hit["chunk"]["text"], messages[1]["content"])
        self.assertEqual((call_cfg["gemini"]["timeout_s"], call_cfg["gemini"]["max_output_tokens"]), (180.0, 4096))
        self.assertEqual(cfg["gemini"], before)  # cấu hình gốc không bị đổi


class TestServiceRouting(unittest.TestCase):
    def setUp(self):
        from vskr.service import Service

        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        patcher = mock.patch.dict(os.environ, {"GEMINI_API_KEY": "k"})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.cfg = _cfg(escalate_on_refusal_roles=["admin", "user"])
        self.cfg["paths"]["data_dir"] = str(self.tmp)
        self.cfg["chunk"]["min_chars"] = 5
        self.cfg["chunk"]["contextual"] = False
        self.cfg["knowledge_graph"]["extract_relations"] = False
        self.cfg["retrieval"]["rerank"] = {**self.cfg["retrieval"]["rerank"], "enabled": False}
        # "pub": công khai; "priv": của người học u1, riêng tư.
        write_json(video_dir(self.cfg, "pub") / "meta.json", {"video_id": "pub", "title": "Công khai", "duration": 60,
                                                             "url": "u", "visibility": "public"})
        write_json(video_dir(self.cfg, "pub") / "transcript.json",
                   {"segments": [{"start": 0, "end": 30, "text": "khoá chính xác định bản ghi duy nhất"}]})
        write_json(video_dir(self.cfg, "priv") / "meta.json", {"video_id": "priv", "title": "Riêng", "duration": 60,
                                                              "url": "u", "owner_id": "u1", "visibility": "private"})
        write_json(video_dir(self.cfg, "priv") / "transcript.json",
                   {"segments": [{"start": 0, "end": 30, "text": "khoá chính BÍ MẬT RIÊNG của người học"}]})
        with mock.patch("sys.stdout"):
            index_mod.build(self.cfg, HydeEmbedder())
        with mock.patch("vskr.service.Embedder", return_value=HydeEmbedder()):
            self.service = Service(self.cfg)
        self.lock = threading.Lock()

    def _ask(self, local=REFUSED, gemini_out=None, gemini_error=None, **kwargs):
        generate = mock.Mock(return_value=gemini_out, side_effect=gemini_error)
        with mock.patch("vskr.service.answer_question", return_value=dict(local)), \
                mock.patch.object(gemini, "generate", generate):
            result = self.service.ask("khoá chính là gì", llm_lock=self.lock, **kwargs)
        return result, generate

    def test_refused_learner_question_goes_to_gemini_with_public_sources_only(self):
        result, generate = self._ask(gemini_out=_out("Khoá chính xác định bản ghi duy nhất [1]."), owner_id="u1")
        self.assertEqual(result["answered_by"], "gemini")
        self.assertEqual(result["gemini"]["reason"], "local_refused")
        self.assertTrue(result["found"])
        self.assertEqual([s["video_id"] for s in result["sources"]], ["pub"])
        sent = str(generate.call_args.args[1])
        self.assertIn("khoá chính xác định bản ghi", sent)
        self.assertNotIn("BÍ MẬT", sent)
        self.assertIn("gemini_s", result["timing"])

    def test_only_private_sources_are_never_sent(self):
        result, generate = self._ask(gemini_out=_out("x [1]."), owner_id="u1", allowed_sources={"priv"})
        generate.assert_not_called()
        self.assertEqual((result["answered_by"], result["gemini"]["status"]), ("local", "not_public"))
        self.assertFalse(result["found"])

    def test_source_without_visibility_is_not_sent(self):
        write_json(video_dir(self.cfg, "pub") / "meta.json", {"video_id": "pub", "title": "T", "duration": 60, "url": "u"})
        self.service.meta["pub"] = {"video_id": "pub", "title": "T", "duration": 60, "url": "u"}
        result, generate = self._ask(gemini_out=_out("x [1]."), admin=True)
        generate.assert_not_called()
        self.assertEqual(result["gemini"]["status"], "not_public")

    def test_owned_public_without_admin_approval_is_not_sent(self):
        for meta in ({"visibility": "public", "owner_id": "u2"},
                     {"visibility": "public", "owner_id": "u2", "visibility_set_by": "owner"}):
            self.service.meta["pub"] = {"video_id": "pub", "title": "T", "duration": 60, "url": "u", **meta}
            result, generate = self._ask(gemini_out=_out("x [1]."), admin=True)
            generate.assert_not_called()
            self.assertEqual(result["gemini"]["status"], "not_public")
        self.service.meta["pub"]["visibility_set_by"] = "admin"
        result, generate = self._ask(gemini_out=_out("Khoá chính [1]."), admin=True)
        self.assertEqual(result["answered_by"], "gemini")

    def test_unexpected_error_keeps_local_answer_without_details(self):
        self.service.cfg = {**self.service.cfg, "gemini": {k: v for k, v in self.service.cfg["gemini"].items()
                                                            if k != "num_ctx"}}
        with self.assertLogs(level="ERROR"):
            result, _ = self._ask(gemini_out=_out("x [1]."), admin=True)
        self.assertEqual((result["answered_by"], result["gemini"]["status"], result["gemini"]["error"]),
                         ("local", "error", "KeyError"))
        self.assertEqual(result["answer"], REFUSED["answer"])

    def test_quota_or_error_keeps_local_answer(self):
        for error, status in ((gemini.QuotaExceeded("hết"), "quota"), (gemini.GeminiError("lỗi"), "error")):
            result, _ = self._ask(gemini_error=error, admin=True)
            self.assertEqual((result["answered_by"], result["gemini"]["status"]), ("local", status))
            self.assertEqual(result["answer"], REFUSED["answer"])

    def test_gemini_refusal_keeps_local_answer(self):
        result, _ = self._ask(gemini_out=_out("Không tìm thấy thông tin này trong video."), admin=True)
        self.assertEqual((result["answered_by"], result["gemini"]["status"]), ("local", "refused"))

    def test_guest_and_answered_questions_do_not_escalate(self):
        result, generate = self._ask(guest=True)
        self.assertNotIn("gemini", result)
        result, _ = self._ask(local=ANSWERED, admin=True)
        self.assertNotIn("gemini", result)
        generate.assert_not_called()
        self.assertEqual(result["answered_by"], "local")

    def _enable_fallback(self):
        fallback.reset_state()
        self.cfg["llm_fallback"] = {**self.cfg["llm_fallback"], "enabled": True}
        self.cfg["llm_fallback"]["providers"] = [{**p, "enabled": True} for p in self.cfg["llm_fallback"]["providers"]]
        env = mock.patch.dict(os.environ, {"GROQ_API_KEY": "kg", "OPENROUTER_API_KEY": "ko"})
        env.start()
        self.addCleanup(env.stop)

    def test_gemini_quota_goes_to_fallback_provider_and_is_recorded(self):
        self._enable_fallback()
        out = {"text": "Khoá chính xác định bản ghi duy nhất [1].", "finish_reason": "STOP", "model": "gpt-oss-x",
               "usage": {}}
        with mock.patch.object(fallback, "_call", return_value=out) as call:
            result, _ = self._ask(gemini_error=gemini.QuotaExceeded("429"), owner_id="u1")
        self.assertEqual((result["answered_by"], result["answered_model"]), ("groq", "gpt-oss-x"))
        self.assertEqual(result["gemini"]["provider"], "groq")
        self.assertEqual([s["video_id"] for s in result["sources"]], ["pub"])
        self.assertNotIn("BÍ MẬT", str(call.call_args.args[2]))  # chỉ nguồn công khai được gửi

    def test_all_providers_fail_keeps_local_answer(self):
        self._enable_fallback()
        with mock.patch.object(fallback, "_call", side_effect=fallback.ProviderError("hỏng")):
            result, _ = self._ask(gemini_error=gemini.QuotaExceeded("429"), owner_id="u1")
        self.assertEqual((result["answered_by"], result["gemini"]["status"]), ("local", "error"))
        self.assertNotIn("answered_model", result)

    def test_guest_never_reaches_fallback(self):
        self._enable_fallback()
        with mock.patch.object(fallback, "_call") as call:
            result, _ = self._ask(gemini_error=gemini.QuotaExceeded("429"), guest=True)
        call.assert_not_called()
        self.assertEqual(result["answered_by"], "local")

    def test_deep_admin_replaces_a_local_answer(self):
        result, generate = self._ask(local=ANSWERED, gemini_out=_out("Giải thích kỹ hơn [1]."), admin=True, deep=True)
        self.assertEqual((result["answered_by"], result["gemini"]["reason"]), ("gemini", "deep"))
        self.assertEqual(result["answer"], "Giải thích kỹ hơn [1].")

    def test_time_questions_do_not_escalate(self):
        result, generate = self._ask(admin=True, time_video_id="pub", time_from=5)
        generate.assert_not_called()
        self.assertNotIn("gemini", result)


class TestAskHandlerDeepFlag(unittest.TestCase):
    def test_deep_only_on_admin_request_mode(self):
        from vskr.api.handlers import ask as ask_handler

        service = mock.Mock(meta={})
        service.ask.return_value = {"answer": "a"}
        with mock.patch.object(ask_handler, "_acquire_service", return_value=service), \
                mock.patch.object(ask_handler, "_release_service"):
            ask_handler.ask(ask_handler.AskRequest(question="hỏi", deep=True), admin=True)
            self.assertTrue(service.ask.call_args.kwargs["deep"])
            ask_handler.ask(ask_handler.AskRequest(question="hỏi", deep=True), use_request_mode=False)
            self.assertFalse(service.ask.call_args.kwargs["deep"])


class TestPublicAnsweredBy(unittest.TestCase):
    def test_public_response_carries_only_the_label(self):
        from tests.asgi_client import ASGITestClient
        from vskr.api import app

        fake = {"answer": "Đáp [1]", "found": True, "cited": True, "no_sources": False, "answered_by": "gemini",
                "gemini": {"reason": "local_refused", "status": "answered", "model": "gemini-x"},
                "sources": [{"n": 1, "source_type": "video", "video_id": "pub", "title": "T", "start": 0, "end": 5,
                             "label": "00:00-00:05", "text": "đoạn", "link": "https://example.com/v"}]}
        with mock.patch("vskr.api.public.handlers.ask.ask", return_value=fake), ASGITestClient(app) as client:
            body = client.post("/api/ask", json={"question": "Hỏi bài"}).json()
        self.assertEqual(body["answered_by"], "gemini")
        self.assertNotIn("gemini", body)

    def test_other_provider_shows_only_external_label(self):
        from tests.asgi_client import ASGITestClient
        from vskr.api import app

        fake = {"answer": "Đáp [1]", "found": True, "cited": True, "no_sources": False, "answered_by": "groq",
                "answered_model": "gpt-oss-x", "gemini": {"provider": "groq", "status": "answered"},
                "sources": [{"n": 1, "source_type": "video", "video_id": "pub", "title": "T", "start": 0, "end": 5,
                             "label": "00:00-00:05", "text": "đoạn", "link": "https://example.com/v"}]}
        with mock.patch("vskr.api.public.handlers.ask.ask", return_value=fake), ASGITestClient(app) as client:
            body = client.post("/api/ask", json={"question": "Hỏi bài"}).json()
        self.assertEqual(body["answered_by"], "external")
        self.assertNotIn("groq", str(body))
        self.assertNotIn("answered_model", body)


if __name__ == "__main__":
    unittest.main()
