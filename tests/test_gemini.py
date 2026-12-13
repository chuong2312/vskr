"""Gọi Gemini (llm.gemini): dựng yêu cầu, đọc phản hồi, đếm lượt mỗi ngày, cache, không lộ khoá. Không gọi Google thật."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from vskr.llm import gemini

KEY = "AQ.test-key-khong-that"
MESSAGES = [{"role": "system", "content": "Luật hệ thống"}, {"role": "user", "content": "Câu hỏi"}]


def _cfg(tmp, **over):
    g = {"enabled": True, "base_url": "https://gemini.test", "model": "gemini-x", "temperature": 0.1,
         "max_output_tokens": 256, "thinking_level": "low", "timeout_s": 5, "daily_budget": 2, "cache": True}
    g.update(over)
    return {"paths": {"data_dir": tmp}, "gemini": g}


class _Resp:
    def __init__(self, status=200, data=None):
        self.status_code = status
        self._data = data if data is not None else {}

    def json(self):
        return self._data


def _ok(text="Trả lời [1].", finish="STOP"):
    return _Resp(200, {"candidates": [{"content": {"parts": [{"text": "nghĩ", "thought": True}, {"text": text}]},
                                       "finishReason": finish}],
                       "modelVersion": "gemini-x-001", "usageMetadata": {"totalTokenCount": 9}})


class TestGemini(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="vskr-gemini-")
        patcher = mock.patch.dict(os.environ, {"GEMINI_API_KEY": KEY})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_request_shape_and_header_key(self):
        post = mock.Mock(return_value=_ok())
        out = gemini.generate(_cfg(self.tmp), MESSAGES, post=post)
        self.assertEqual((out["text"], out["cached"], out["model"]), ("Trả lời [1].", False, "gemini-x-001"))
        url = post.call_args.args[0]
        kwargs = post.call_args.kwargs
        self.assertEqual(url, "https://gemini.test/v1beta/models/gemini-x:generateContent")
        self.assertNotIn(KEY, url)
        self.assertEqual(kwargs["headers"], {"x-goog-api-key": KEY, "Content-Type": "application/json"})
        body = kwargs["json"]
        self.assertEqual(body["systemInstruction"], {"parts": [{"text": "Luật hệ thống"}]})
        self.assertEqual(body["contents"], [{"role": "user", "parts": [{"text": "Câu hỏi"}]}])
        self.assertEqual(body["generationConfig"]["thinkingConfig"], {"thinkingLevel": "low"})

    def test_cache_hit_does_not_spend_quota(self):
        post = mock.Mock(return_value=_ok())
        cfg = _cfg(self.tmp)
        gemini.generate(cfg, MESSAGES, post=post)
        again = gemini.generate(cfg, MESSAGES, post=post)
        self.assertTrue(again["cached"])
        self.assertEqual(post.call_count, 1)
        self.assertEqual(gemini.usage_today(cfg)["used"], 1)

    def test_daily_budget(self):
        post = mock.Mock(return_value=_ok())
        cfg = _cfg(self.tmp, cache=False)
        gemini.generate(cfg, MESSAGES, post=post)
        gemini.generate(cfg, MESSAGES, post=post)
        with self.assertRaises(gemini.QuotaExceeded):
            gemini.generate(cfg, MESSAGES, post=post)
        self.assertEqual(post.call_count, 2)

    def test_old_days_do_not_count(self):
        cfg = _cfg(self.tmp, cache=False, daily_budget=1)
        path = Path(self.tmp) / "gemini" / "usage.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"2000-01-01": 99}), encoding="utf-8")
        gemini.generate(cfg, MESSAGES, post=mock.Mock(return_value=_ok()))
        self.assertEqual(gemini.usage_today(cfg)["used"], 1)

    def test_http_429_is_quota(self):
        with self.assertRaises(gemini.QuotaExceeded):
            gemini.generate(_cfg(self.tmp), MESSAGES, post=mock.Mock(return_value=_Resp(429)))

    def test_errors_never_contain_the_key(self):
        cases = [mock.Mock(side_effect=OSError(f"lỗi với {KEY}")),
                 mock.Mock(return_value=_Resp(400, {"error": {"message": f"khoá {KEY} không hợp lệ"}})),
                 mock.Mock(return_value=_Resp(200, {"candidates": []}))]
        for post in cases:
            with self.assertRaises(gemini.GeminiError) as ctx:
                gemini.generate(_cfg(self.tmp, cache=False, daily_budget=10), MESSAGES, post=post)
            self.assertNotIn(KEY, str(ctx.exception))
            self.assertIsNone(ctx.exception.__cause__)

    def test_blocked_or_empty_answer_is_error(self):
        for resp in (_ok(text="", finish="STOP"), _ok(finish="SAFETY")):
            with self.assertRaises(gemini.GeminiError):
                gemini.generate(_cfg(self.tmp, cache=False, daily_budget=10), MESSAGES, post=mock.Mock(return_value=resp))

    def test_disabled_or_missing_key(self):
        post = mock.Mock()
        with self.assertRaises(gemini.GeminiError):
            gemini.generate(_cfg(self.tmp, enabled=False), MESSAGES, post=post)
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            self.assertFalse(gemini.available(_cfg(self.tmp)))
            with self.assertRaises(gemini.GeminiError):
                gemini.generate(_cfg(self.tmp), MESSAGES, post=post)
        post.assert_not_called()

    def test_failed_call_is_not_cached(self):
        cfg = _cfg(self.tmp, daily_budget=10)
        with self.assertRaises(gemini.GeminiError):
            gemini.generate(cfg, MESSAGES, post=mock.Mock(return_value=_Resp(500)))
        out = gemini.generate(cfg, MESSAGES, post=mock.Mock(return_value=_ok()))
        self.assertFalse(out["cached"])

    def test_truncated_answer_is_not_cached(self):
        cfg = _cfg(self.tmp, daily_budget=10)
        post = mock.Mock(return_value=_ok(finish="MAX_TOKENS"))
        gemini.generate(cfg, MESSAGES, post=post)
        self.assertFalse(gemini.generate(cfg, MESSAGES, post=post)["cached"])
        self.assertEqual(post.call_count, 2)

    def test_bad_usage_file_counts_from_zero(self):
        cfg = _cfg(self.tmp, cache=False)
        path = Path(self.tmp) / "gemini" / "usage.json"
        path.parent.mkdir(parents=True)
        for content in ("[]", "{hỏng"):
            path.write_text(content, encoding="utf-8")
            with self.assertLogs("vskr.llm.gemini", "WARNING"):
                self.assertEqual(gemini.usage_today(cfg)["used"], 0)
        path.write_text(json.dumps({gemini._today(): "nhiều"}), encoding="utf-8")
        self.assertEqual(gemini.usage_today(cfg)["used"], 0)

    def test_plain_http_only_for_loopback(self):
        post = mock.Mock(return_value=_ok())
        with self.assertRaises(gemini.GeminiError):
            gemini.generate(_cfg(self.tmp, base_url="http://gemini.test"), MESSAGES, post=post)
        post.assert_not_called()
        gemini.generate(_cfg(self.tmp, base_url="http://127.0.0.1:9"), MESSAGES, post=post)
        self.assertEqual(post.call_count, 1)

    def test_connect_error_refunds_the_call(self):
        class ConnectError(Exception):
            pass

        cfg = _cfg(self.tmp, cache=False)
        with self.assertRaises(gemini.GeminiError) as ctx:
            gemini.generate(cfg, MESSAGES, post=mock.Mock(side_effect=ConnectError("x")))
        self.assertTrue(ctx.exception.__suppress_context__)
        self.assertEqual(gemini.usage_today(cfg)["used"], 0)

    def test_concurrent_same_request(self):
        import threading

        cfg = _cfg(self.tmp, daily_budget=50)
        post = mock.Mock(return_value=_ok())
        errors = []

        def run():
            try:
                gemini.generate({**cfg, "gemini": {**cfg["gemini"]}}, MESSAGES, post=post)
            except Exception as exc:  # noqa: BLE001 - test gom mọi lỗi
                errors.append(exc)

        threads = [threading.Thread(target=run) for _ in range(8)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        self.assertEqual(errors, [])
        self.assertEqual(gemini.usage_today(cfg)["used"], post.call_count)
        self.assertEqual(list((Path(self.tmp) / "gemini" / "cache").glob("*.tmp")), [])


class TestDoctorReport(unittest.TestCase):
    def test_report_shows_state_without_key(self):
        from vskr.doctor import gemini_report

        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"GEMINI_API_KEY": KEY}):
            line = gemini_report(_cfg(tmp, enabled=False))
        self.assertIn("tắt", line)
        self.assertIn("có khoá", line)
        self.assertIn("0/2", line)
        self.assertNotIn(KEY, line)


if __name__ == "__main__":
    unittest.main()
