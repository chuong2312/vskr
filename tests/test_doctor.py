import unittest

import errno

from vskr.doctor import default_gateway, egress_probe, egress_report, ollama_report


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


class _FakeConn:
    def close(self):
        pass


def _connect_raising(exc):
    def connect(addr, timeout=None):
        raise exc
    return connect


class TestEgress(unittest.TestCase):
    def test_eperm_means_blocked(self):
        self.assertEqual(egress_probe("10.0.0.1", 80, connect=_connect_raising(PermissionError(errno.EPERM, "x"))), "blocked")
        self.assertEqual(egress_probe("10.0.0.1", 80, connect=_connect_raising(OSError(errno.EPERM, "x"))), "blocked")

    def test_connected_or_refused_means_reachable(self):
        self.assertEqual(egress_probe("10.0.0.1", 80, connect=lambda a, timeout=None: _FakeConn()), "reachable")
        self.assertEqual(egress_probe("10.0.0.1", 80, connect=_connect_raising(ConnectionRefusedError())), "reachable")

    def test_timeout_is_unknown(self):
        self.assertEqual(egress_probe("10.0.0.1", 80, connect=_connect_raising(TimeoutError())), "unknown")

    def test_report_ok_only_when_all_blocked(self):
        lines = []
        ok = egress_report(connect=_connect_raising(PermissionError(errno.EPERM, "x")), gateway="172.28.176.1", out=lines.append)
        self.assertTrue(ok)
        self.assertEqual(sum("BỊ CHẶN" in l for l in lines), 4)
        lines = []
        ok = egress_report(connect=lambda a, timeout=None: _FakeConn(), gateway="172.28.176.1", out=lines.append)
        self.assertFalse(ok)
        self.assertTrue(any("CHƯA CHẶN" in l for l in lines))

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
