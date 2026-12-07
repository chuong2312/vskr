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
                    "0.0.0.0/8", "224.0.0.0/4", "240.0.0.0/4", "192.0.0.0/24", "192.0.2.0/24", "198.18.0.0/15",
                    "198.51.100.0/24", "203.0.113.0/24", "fc00::/7", "fe80::/10", "::ffff:0:0/96",
                    "64:ff9b::/96", "2002::/16", "2001::/32", "::/128", "2001:db8::/32"):
            self.assertIn(net, out)
        self.assertIn("udp dport 67 accept", out)  # DHCP
        self.assertIn("mld2-listener-report", out)
        self.assertIn("reject with icmpx type admin-prohibited", out)
        self.assertNotIn("counter drop", out)
        self.assertNotIn("127.0.0.0/8", out)  # luật vô tác dụng vì lo accept đứng trước
        # luật accept phải đứng trước luật reject
        self.assertLess(out.index('oifname "lo" accept'), out.index("counter reject"))
        self.assertLess(out.index("udp dport 53 accept"), out.index("counter reject"))

    def test_allow_option_adds_exception(self):
        r = _plan("nameserver 10.255.255.254\n", "--allow", "192.168.1.5")
        self.assertIn("ip daddr { 192.168.1.5 } accept", r.stdout)

    def test_iptables_plan_is_idempotent_by_design(self):
        r = _plan("nameserver 10.255.255.254\n", backend="iptables")
        self.assertIn(":VSKR_EGRESS - [0:0]", r.stdout)  # khai báo chain làm rỗng chain cũ trong cùng giao dịch
        self.assertIn("-I OUTPUT 1 -j VSKR_EGRESS", r.stdout)
        self.assertIn("-d 169.254.0.0/16 -j REJECT --reject-with icmp-admin-prohibited", r.stdout)
        self.assertIn("-j REJECT --reject-with icmp6-adm-prohibited", r.stdout)
        self.assertIn("-A VSKR_EGRESS -p ipv6-icmp --icmpv6-type 135 -j ACCEPT", r.stdout)
        self.assertNotIn("-A VSKR_EGRESS -p ipv6-icmp -j ACCEPT", r.stdout)  # chỉ ND/MLD
        self.assertEqual(r.stdout.count("COMMIT"), 2)

    def test_malicious_allow_is_rejected_and_never_executed(self):
        with tempfile.TemporaryDirectory() as d:
            marker = Path(d) / "x"
            for bad in (f"1.1.1.1; touch {marker}", "example.com", "$(touch %s)" % marker, "1.1.1.1\nnft flush ruleset",
                        "10.0.0.0/8 -j ACCEPT", "fe80::1%eth0"):
                for backend in ("nft", "iptables"):
                    r = _plan("nameserver 10.255.255.254\n", "--allow", bad, backend=backend)
                    self.assertNotEqual(r.returncode, 0, bad)
                    self.assertNotIn("touch", r.stdout)
            self.assertFalse(marker.exists())

    def test_malicious_resolv_conf_and_env_are_rejected(self):
        for text in ("nameserver 1.1.1.1;touch /tmp/x\n", "nameserver dns.example.com\n", "nameserver 1.1.1.1 -j ACCEPT\nnameserver $(id)\n"):
            r = _plan(text)
            self.assertNotEqual(r.returncode, 0, text)
        with tempfile.TemporaryDirectory() as d:
            rc = Path(d) / "resolv.conf"
            rc.write_text("nameserver 10.255.255.254\n")
            env = {**os.environ, "VSKR_RESOLV_CONF": str(rc), "VSKR_EGRESS_ALLOW": "8.8.8.8,evil.com"}
            r = subprocess.run(["bash", str(SCRIPT), "plan"], capture_output=True, text=True, env=env)
            self.assertNotEqual(r.returncode, 0)

    def test_valid_allow_values_are_normalised(self):
        r = _plan("nameserver 10.255.255.254\n", "--allow", "192.168.1.5", "--allow", "fd00::/8")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ip daddr { 192.168.1.5 } accept", r.stdout)
        self.assertIn("ip6 daddr { fd00::/8 } accept", r.stdout)

    def test_apply_requires_root(self):
        if os.geteuid() == 0:
            self.skipTest("đang chạy bằng root")
        r = subprocess.run(["bash", str(SCRIPT), "apply"], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("root", r.stderr)


if __name__ == "__main__":
    unittest.main()
