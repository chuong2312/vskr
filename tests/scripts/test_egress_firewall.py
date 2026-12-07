import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).parents[2] / "scripts" / "ops" / "egress-firewall.sh"


def _plan(resolv_text, *args, backend="nft"):
    with tempfile.TemporaryDirectory() as d:
        rc = Path(d) / "resolv.conf"
        rc.write_text(resolv_text, encoding="utf-8")
        env = {**os.environ, "VSKR_RESOLV_CONF": str(rc)}
        env.pop("VSKR_EGRESS_ALLOW", None)
        r = subprocess.run(["bash", str(SCRIPT), "plan", "--backend", backend, *args],
                           capture_output=True, text=True, env=env)
    return r


class TestEgressFirewallPlan(unittest.TestCase):
    def test_syntax(self):
        self.assertEqual(subprocess.run(["bash", "-n", str(SCRIPT)]).returncode, 0)

    def test_nft_plan_has_loopback_dns_and_blocks(self):
        r = _plan("nameserver 10.255.255.254\nnameserver fd00::53\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout
        self.assertIn("table inet vskr_egress", out)
        self.assertIn('oifname "lo" accept', out)
        self.assertIn("ct state established,related accept", out)
        self.assertIn("ip daddr { 10.255.255.254 } udp dport 53 accept", out)
        self.assertIn("ip6 daddr { fd00::53 } tcp dport 53 accept", out)
        for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "100.64.0.0/10",
                    "0.0.0.0/8", "224.0.0.0/4", "240.0.0.0/4", "fc00::/7", "fe80::/10", "::ffff:0:0/96"):
            self.assertIn(net, out)
        # luật accept phải đứng trước luật drop
        self.assertLess(out.index('oifname "lo" accept'), out.index("counter drop"))
        self.assertLess(out.index("udp dport 53 accept"), out.index("counter drop"))

    def test_allow_option_adds_exception(self):
        r = _plan("nameserver 10.255.255.254\n", "--allow", "192.168.1.5")
        self.assertIn("ip daddr { 192.168.1.5 } accept", r.stdout)

    def test_iptables_plan_is_idempotent_by_design(self):
        r = _plan("nameserver 10.255.255.254\n", backend="iptables")
        self.assertIn("iptables -F VSKR_EGRESS", r.stdout)
        self.assertIn("-C OUTPUT -j VSKR_EGRESS", r.stdout)
        self.assertIn("-d 169.254.0.0/16 -j DROP", r.stdout)

    def test_apply_requires_root(self):
        if os.geteuid() == 0:
            self.skipTest("đang chạy bằng root")
        r = subprocess.run(["bash", str(SCRIPT), "apply"], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("root", r.stderr)


if __name__ == "__main__":
    unittest.main()
