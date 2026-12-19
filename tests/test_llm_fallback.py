"""Chuỗi nhà cung cấp LLM phụ (llm.fallback): chuyển bên khi 429/5xx/quá thời gian chờ, cooldown, bỏ qua bên thiếu khoá.
Chỉ dùng ``httpx.MockTransport``, không gọi mạng thật."""
import copy
import os
import unittest
from unittest import mock

import httpx

from vskr.config import load_config
from tests.access.test_owner_rule import fake_service
from vskr.llm import fallback, gemini, router

MESSAGES = [{"role": "system", "content": "s"}, {"role": "user", "content": "câu hỏi"}]
OK_BODY = {"model": "m-served", "choices": [{"message": {"content": "Trả lời [1]."}, "finish_reason": "stop"}],
           "usage": {"total_tokens": 5}}


def _cfg(**top):
    cfg = load_config()
    section = copy.deepcopy(cfg["llm_fallback"])
    section["enabled"] = True
    for p in section["providers"]:
        p["enabled"] = True
    section.update(top)
    cfg["llm_fallback"] = section
    return cfg


def _builder(calls):
    def build(num_ctx):
        calls.append(num_ctx)
        return MESSAGES
    return build


class Clock:
    def __init__(self, now=1_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


class TestFallbackChain(unittest.TestCase):
    def setUp(self):
        fallback.reset_state()
        self.clock = Clock()
        for patcher in (mock.patch.dict(os.environ, {"GROQ_API_KEY": "kg", "OPENROUTER_API_KEY": "ko"}),
                        mock.patch.object(fallback, "_clock", self.clock)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.hosts = []

    def _transport(self, handlers):
        """``handlers``: ``{host: hàm(request) -> Response}``."""
        def handler(request):
            self.hosts.append(request.url.host)
            return handlers[request.url.host](request)
        return httpx.MockTransport(handler)

    def _run(self, cfg, handlers, budget=1000, repack=True):
        return fallback.generate(cfg, _builder([]), budget=budget, allow_repack=repack,
                                 transport=self._transport(handlers))

    def test_defaults_off_and_all_providers_off(self):
        section = load_config()["llm_fallback"]
        self.assertIs(section["enabled"], False)
        self.assertTrue(all(p["enabled"] is False for p in section["providers"]))
        self.assertFalse(fallback.available(load_config()))

    def test_429_switches_to_next_provider_and_sends_key_in_header(self):
        seen = {}

        def groq(request):
            seen["auth"] = request.headers["authorization"]
            return httpx.Response(429)

        def openrouter(request):
            return httpx.Response(200, json=OK_BODY)

        out, info = self._run(_cfg(), {"api.groq.com": groq, "openrouter.ai": openrouter})
        self.assertEqual(out["text"], "Trả lời [1].")
        self.assertEqual((info["provider"], info["model"]), ("openrouter", "m-served"))
        self.assertEqual(self.hosts, ["api.groq.com", "openrouter.ai"])
        self.assertEqual(seen["auth"], "Bearer kg")
        self.assertNotIn("kg", repr(info))

    def test_retry_after_sets_cooldown_then_expires(self):
        cfg = _cfg()
        handlers = {"api.groq.com": lambda r: httpx.Response(429, headers={"retry-after": "7"}),
                    "openrouter.ai": lambda r: httpx.Response(200, json=OK_BODY)}
        self._run(cfg, handlers)
        self.assertAlmostEqual(fallback.cooling("groq"), 7.0)
        self.hosts.clear()
        self._run(cfg, handlers)  # đang nghỉ: không hỏi lại Groq
        self.assertEqual(self.hosts, ["openrouter.ai"])
        self.clock.now += 8
        self.assertEqual(fallback.cooling("groq"), 0.0)
        self.hosts.clear()
        self._run(cfg, handlers)
        self.assertEqual(self.hosts[0], "api.groq.com")

    def test_429_without_retry_after_uses_default(self):
        cfg = _cfg()
        self._run(cfg, {"api.groq.com": lambda r: httpx.Response(429),
                        "openrouter.ai": lambda r: httpx.Response(200, json=OK_BODY)})
        self.assertAlmostEqual(fallback.cooling("groq"), float(cfg["llm_fallback"]["cooldown_default_s"]))

    def test_daily_retry_after_rests_until_end_of_day(self):
        cfg = _cfg()
        big = str(int(cfg["llm_fallback"]["daily_threshold_s"]) + 1)
        self._run(cfg, {"api.groq.com": lambda r: httpx.Response(429, headers={"retry-after": big}),
                        "openrouter.ai": lambda r: httpx.Response(200, json=OK_BODY)})
        left = fallback.cooling("groq")
        self.assertGreater(left, 0)
        self.assertLessEqual(left, 86400)
        self.assertNotAlmostEqual(left, float(big))  # không theo Retry-After mà theo nửa đêm reset_tz

    def test_5xx_and_timeout_switch_provider(self):
        def boom(request):
            raise httpx.ReadTimeout("chậm", request=request)

        cfg = _cfg()
        _, info = self._run(cfg, {"api.groq.com": lambda r: httpx.Response(503),
                                  "openrouter.ai": lambda r: httpx.Response(200, json=OK_BODY)})
        self.assertEqual(info["provider"], "openrouter")
        self.assertAlmostEqual(fallback.cooling("groq"), float(cfg["llm_fallback"]["cooldown_error_s"]))
        fallback.reset_state()
        _, info = self._run(cfg, {"api.groq.com": boom, "openrouter.ai": lambda r: httpx.Response(200, json=OK_BODY)})
        self.assertEqual(info["provider"], "openrouter")
        self.assertGreater(fallback.cooling("groq"), 0)

    def test_all_fail_raises_error_for_local_fallback(self):
        with self.assertRaises(gemini.GeminiError) as ctx:
            self._run(_cfg(), {"api.groq.com": lambda r: httpx.Response(429),
                               "openrouter.ai": lambda r: httpx.Response(502)})
        self.assertNotIn("kg", str(ctx.exception))
        self.assertNotIn("ko", str(ctx.exception).replace("openrouter", ""))

    def test_missing_key_skips_provider(self):
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": ""}):
            _, info = self._run(_cfg(), {"openrouter.ai": lambda r: httpx.Response(200, json=OK_BODY)})
        self.assertEqual(info["provider"], "openrouter")
        self.assertEqual(self.hosts, ["openrouter.ai"])
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": "", "OPENROUTER_API_KEY": ""}):
            self.assertFalse(fallback.available(_cfg()))
            with self.assertRaises(gemini.GeminiError):
                self._run(_cfg(), {})

    def test_disabled_flag_means_no_provider_and_no_call(self):
        cfg = _cfg(enabled=False)
        self.assertFalse(fallback.available(cfg))
        self.assertEqual(fallback.active_providers(cfg), [])
        with self.assertRaises(gemini.GeminiError):
            self._run(cfg, {})
        self.assertEqual(self.hosts, [])

    def test_context_budget_repack_or_skip(self):
        cfg = _cfg()
        small = int(cfg["llm_fallback"]["providers"][0]["num_ctx"])
        calls = []
        handlers = {"api.groq.com": lambda r: httpx.Response(200, json=OK_BODY)}
        fallback.generate(cfg, _builder(calls), budget=32768, allow_repack=True, transport=self._transport(handlers))
        self.assertEqual(calls, [small])  # gói lại theo ngân sách của bên đó
        self.hosts.clear()
        # Không cho gói lại: Groq (ngữ cảnh nhỏ) bị bỏ qua, không cooldown; OpenRouter nhỏ hơn 32768 nên cũng bỏ qua.
        with self.assertRaises(gemini.GeminiError):
            fallback.generate(cfg, _builder([]), budget=32768, allow_repack=False,
                              transport=self._transport(handlers))
        self.assertEqual(self.hosts, [])
        self.assertEqual(fallback.cooling("groq"), 0.0)

    def test_missing_config_key_names_the_key(self):
        cfg = _cfg()
        del cfg["llm_fallback"]["providers"][0]["model"]
        with self.assertRaises(fallback.ProviderError) as ctx:
            fallback.settings(cfg)
        self.assertIn("llm_fallback.providers[0].model", str(ctx.exception))
        cfg = _cfg()
        del cfg["llm_fallback"]["cooldown_error_s"]
        with self.assertRaises(fallback.ProviderError) as ctx:
            fallback.settings(cfg)
        self.assertIn("llm_fallback.cooldown_error_s", str(ctx.exception))

    def test_rejects_plain_http_base_url_and_bad_key_env_name(self):
        cfg = _cfg()
        cfg["llm_fallback"]["providers"][0]["api_key_env"] = "PATH"
        with self.assertRaises(fallback.ProviderError):
            fallback.settings(cfg)
        cfg = _cfg()
        cfg["llm_fallback"]["providers"][0]["base_url"] = "http://api.groq.com/openai/v1"
        with self.assertRaises(gemini.GeminiError):
            self._run(cfg, {"api.groq.com": lambda r: httpx.Response(200, json=OK_BODY),
                            "openrouter.ai": lambda r: httpx.Response(500)})


HITS = [{"chunk": {"text": "khoá chính xác định bản ghi"}, "score": 1.0}]
REFUSED = {"answer": "Không tìm thấy thông tin này trong video.", "found": False, "cited": False, "no_sources": True,
           "source_ns": []}


class TestRouterWithFallback(unittest.TestCase):
    def setUp(self):
        fallback.reset_state()
        for patcher in (mock.patch.dict(os.environ, {"GEMINI_API_KEY": "kgem", "GROQ_API_KEY": "kg",
                                                     "OPENROUTER_API_KEY": "ko"}),):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.sent = []

    def _cfg(self, fb=True):
        cfg = _cfg() if fb else load_config()
        cfg["gemini"] = {**cfg["gemini"], "enabled": True, "overview": True, "overview_roles": ["admin", "user"]}
        if not fb:
            cfg["llm_fallback"]["enabled"] = False
        return cfg

    def _transport(self, status=200, host_status=None):
        def handler(request):
            self.sent.append((request.url.host, request.read()))
            code = (host_status or {}).get(request.url.host, status)
            return httpx.Response(code, json=OK_BODY) if code == 200 else httpx.Response(code)
        return httpx.MockTransport(handler)

    def test_gemini_429_goes_to_fallback_and_records_provider(self):
        def gem(cfg, messages):
            raise gemini.QuotaExceeded("429")

        res, info = router.ask_gemini(self._cfg(), "câu hỏi", HITS, generate=gem, fallback_transport=self._transport())
        self.assertEqual(info["provider"], "groq")
        self.assertEqual(info["status"], "answered")
        self.assertEqual(res["answer"], "Trả lời [1].")
        self.assertEqual([t["outcome"] for t in info["tried"]], ["ok"])

    def test_flag_off_gemini_path_is_unchanged_and_never_calls_fallback(self):
        seen = []

        def gem(cfg, messages):
            seen.append(messages)
            return {"text": "Khoá [1].", "finish_reason": "STOP", "model": "g", "cached": False}

        res, info = router.ask_gemini(self._cfg(fb=False), "câu hỏi", HITS, generate=gem,
                                      fallback_transport=self._transport())
        self.assertEqual(info, {"model": "g", "cached": False, "n_sources": 1, "status": "answered"})
        self.assertEqual(len(seen), 1)
        self.assertEqual(self.sent, [])
        # Gemini lỗi mà cờ tắt: lỗi nổi lên như cũ, không thử bên phụ.
        def bad(cfg, messages):
            raise gemini.QuotaExceeded("429")

        with self.assertRaises(gemini.QuotaExceeded):
            router.ask_gemini(self._cfg(fb=False), "câu hỏi", HITS, generate=bad, fallback_transport=self._transport())
        self.assertEqual(self.sent, [])
        # Prompt gửi Gemini khi bật cờ cũng giống hệt khi tắt cờ.
        seen_on = []
        router.ask_gemini(self._cfg(), "câu hỏi", HITS, fallback_transport=None,
                          generate=lambda c, m: seen_on.append(m) or {"text": "Khoá [1].", "finish_reason": "STOP"})
        self.assertEqual(seen_on[0], seen[0])

    def test_all_providers_fail_raises_so_service_keeps_local(self):
        def gem(cfg, messages):
            raise gemini.GeminiError("5xx")

        with self.assertRaises(gemini.GeminiError):
            router.ask_gemini(self._cfg(), "câu hỏi", HITS, generate=gem, fallback_transport=self._transport(500))

    def test_fallback_alone_makes_escalation_available_but_guest_never(self):
        cfg = self._cfg()
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            self.assertEqual(router.escalation_reason(cfg, REFUSED, HITS, role="admin", deep=True), "deep")
            self.assertIsNone(router.escalation_reason(cfg, REFUSED, HITS, role="guest", deep=True))
            self.assertFalse(router.overview_allowed(cfg, role="guest"))
            self.assertTrue(router.overview_allowed(cfg, role="user"))
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "", "GROQ_API_KEY": "", "OPENROUTER_API_KEY": ""}):
            self.assertIsNone(router.escalation_reason(cfg, REFUSED, HITS, role="admin", deep=True))

    def test_roles_still_decide_who_triggers(self):
        cfg = self._cfg()
        self.assertIsNone(router.escalation_reason(cfg, REFUSED, HITS, role="user", deep=True))  # deep_roles chỉ admin

    def test_not_shareable_content_reaches_no_provider(self):
        service = fake_service(meta={"v": {"video_id": "v", "visibility": "private", "owner_id": "u1"}},
                               chunks=[{"video_id": "v", "owner_id": "u1"}])
        service.cfg = self._cfg()
        hits = [{"chunk": {"video_id": "v", "owner_id": "u1", "text": "bí mật"}, "score": 1.0}]
        with mock.patch.object(fallback, "_call") as call, mock.patch.object(gemini, "generate") as gen:
            _, _, info = service._ask_gemini("câu hỏi", {"answer": "local", "found": False}, hits, "deep")
        self.assertEqual(info["status"], "not_public")
        call.assert_not_called()
        gen.assert_not_called()

    def test_overview_skips_small_context_provider_not_repack(self):
        def gem(cfg, messages):
            raise gemini.QuotaExceeded("429")

        with self.assertRaises(gemini.GeminiError):
            router.ask_gemini(self._cfg(), "câu", HITS, num_ctx=32768, note="toàn bộ", generate=gem,
                              fallback_transport=self._transport())
        self.assertEqual(self.sent, [])


if __name__ == "__main__":
    unittest.main()
