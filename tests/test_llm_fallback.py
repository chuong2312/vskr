"""Chuỗi nhà cung cấp LLM phụ (llm.fallback): chuyển bên khi 429/5xx/quá thời gian chờ, cooldown, bỏ qua bên thiếu khoá.
Chỉ dùng ``httpx.MockTransport``, không gọi mạng thật."""
import copy
import os
import unittest
from unittest import mock

import httpx

from vskr.config import load_config
from vskr.llm import fallback, gemini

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


if __name__ == "__main__":
    unittest.main()
