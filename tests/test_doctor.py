import unittest

import errno

import os
from unittest import mock

from vskr.doctor import default_gateway, egress_probe, egress_report, fallback_report, ollama_report


def _cfg(model, map_model):
    return {"llm": {"base_url": "http://localhost:11434", "model": model},
            "retrieval": {"time_map_model": map_model}}


class TestOllamaReport(unittest.TestCase):
    def test_reports_the_answer_model_and_the_map_model_separately(self):
        line = ollama_report(_cfg("qwen3.5:9b", "gemma4:e4b"), ["qwen3.5:9b", "qwen3.5:4b"])
        self.assertIn("'qwen3.5:9b' đã có", line)
        self.assertIn("'gemma4:e4b' CHƯA pull", line)
        self.assertIn("2 model", line)

    def test_same_model_for_both_roles_is_listed_once(self):
        line = ollama_report(_cfg("qwen3.5:4b", "qwen3.5:4b"), ["qwen3.5:4b"])
        self.assertEqual(line.count("qwen3.5:4b"), 1)

    def test_model_name_without_tag_matches_any_tag(self):
        self.assertIn("'qwen3.5' đã có", ollama_report(_cfg("qwen3.5", "qwen3.5"), ["qwen3.5:latest"]))


class TestFallbackReport(unittest.TestCase):
    CFG = {"llm_fallback": {"enabled": True, "providers": [
        {"name": "groq", "enabled": True, "api_key_env": "GROQ_API_KEY"},
        {"name": "openrouter", "enabled": False, "api_key_env": "OPENROUTER_API_KEY"}]}}

    def test_reports_key_presence_without_printing_the_key(self):
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": "bi-mat-123", "OPENROUTER_API_KEY": ""}):
            line = fallback_report(self.CFG)
        self.assertIn("groq (bật, có khoá)", line)
        self.assertIn("openrouter (tắt, CHƯA có OPENROUTER_API_KEY trong .env)", line)
        self.assertNotIn("bi-mat-123", line)

    def test_missing_section(self):
        self.assertIn("không có mục llm_fallback", fallback_report({}))


class _FakeConn:
    def close(self):
        pass


def _connect_raising(exc):
    def connect(addr, timeout=None):
        raise exc
    return connect


class _FakeUdp:
    """Socket UDP giả: ``send_exc`` ném ở send() (kiểu DROP), ``recv_exc`` ném ở recv() (kiểu REJECT/ICMP)."""

    def __init__(self, send_exc=None, recv_exc=None):
        self.send_exc, self.recv_exc = send_exc, recv_exc

    def settimeout(self, t):
        pass

    def connect(self, addr):
        pass

    def send(self, data):
        assert data == b""  # không gửi dữ liệu
        if self.send_exc:
            raise self.send_exc

    def recv(self, n):
        if self.recv_exc:
            raise self.recv_exc
        raise TimeoutError()

    def close(self):
        pass


def _udp(**kw):
    return lambda family, kind: _FakeUdp(**kw)


class TestEgress(unittest.TestCase):
    def test_udp_send_eperm_is_blocked(self):
        self.assertEqual(egress_probe("10.0.0.1", 80, sock_factory=_udp(send_exc=PermissionError(errno.EPERM, "x"))), "blocked")

    def test_udp_admin_prohibited_is_blocked(self):
        self.assertEqual(egress_probe("10.0.0.1", 80, sock_factory=_udp(recv_exc=OSError(errno.EHOSTUNREACH, "x"))), "blocked")

    def test_udp_sent_without_error_is_reachable(self):
        self.assertEqual(egress_probe("10.0.0.1", 80, sock_factory=_udp()), "reachable")
        self.assertEqual(egress_probe("10.0.0.1", 80, sock_factory=_udp(recv_exc=ConnectionRefusedError())), "reachable")

    def test_udp_no_route_falls_back_to_tcp(self):
        udp = _udp(send_exc=OSError(errno.ENETUNREACH, "x"))
        self.assertEqual(egress_probe("10.0.0.1", 80, sock_factory=udp, connect=_connect_raising(OSError(errno.EHOSTUNREACH, "x"))), "blocked")
        self.assertEqual(egress_probe("10.0.0.1", 80, sock_factory=udp, connect=_connect_raising(TimeoutError())), "unknown")
        self.assertEqual(egress_probe("10.0.0.1", 80, sock_factory=udp, connect=lambda a, timeout=None: _FakeConn()), "reachable")

    def test_report_ok_only_when_all_protected_targets_blocked(self):
        lines = []
        ok = egress_report(sock_factory=_udp(send_exc=PermissionError(errno.EPERM, "x")), gateway="172.28.176.1", out=lines.append)
        self.assertTrue(ok)
        self.assertEqual(sum("BỊ CHẶN" in l for l in lines), 5)  # 3 đích + gateway + localhost (cùng giả lập)
        self.assertTrue(any("127.0.0.1" in l and "không được tường lửa bảo vệ" in l for l in lines))

    def test_localhost_does_not_decide_the_result(self):
        # mọi đích bảo vệ bị chặn, localhost ra được: vẫn OK
        def factory(family, kind, _n=[0]):
            _n[0] += 1
            return _FakeUdp() if _n[0] == 5 else _FakeUdp(send_exc=PermissionError(errno.EPERM, "x"))
        self.assertTrue(egress_report(sock_factory=factory, gateway="172.28.176.1", out=lambda _l: None))

    def test_report_fails_when_reachable_or_unknown(self):
        lines = []
        self.assertFalse(egress_report(sock_factory=_udp(), gateway="172.28.176.1", out=lines.append))
        self.assertTrue(any("CHƯA CHẶN" in l for l in lines))
        lines = []
        udp = _udp(send_exc=OSError(errno.ENETUNREACH, "x"))
        self.assertFalse(egress_report(sock_factory=udp, connect=_connect_raising(TimeoutError()), gateway="172.28.176.1", out=lines.append))
        self.assertFalse(any("VSKR_EGRESS_FIREWALL_CONFIRMED" in l for l in lines))

    def test_default_gateway_parses_proc_route(self):
        import tempfile, os
        with tempfile.NamedTemporaryFile("w", delete=False) as f:
            f.write("Iface\tDestination\tGateway\tFlags\n"
                    "eth0\t00000000\t01B01CAC\t0003\n"
                    "eth0\t00B01CAC\t00000000\t0001\n")
        try:
            self.assertEqual(default_gateway(f.name), "172.28.176.1")
        finally:
            os.unlink(f.name)
        self.assertIsNone(default_gateway("/nonexistent/route"))


if __name__ == "__main__":
    unittest.main()
