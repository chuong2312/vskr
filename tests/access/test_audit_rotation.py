"""Xoay vòng audit.jsonl khi chạm ngưỡng dung lượng, đọc sự kiện xuyên các bản đã xoay."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from vskr.access import audit


class TestAuditRotation(unittest.TestCase):
    """Xoay vòng audit.jsonl khi vượt ngưỡng và đọc xuyên các bản."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def _patch(self, max_bytes, keep):
        cfg = {"audit": {"max_bytes": max_bytes, "keep": keep}}
        for target, value in (("load_config", lambda: cfg), ("data_dir", lambda _cfg: self.dir)):
            patcher = mock.patch.object(audit, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _write(self, count):
        for number in range(count):
            audit.write_event(f"e{number}")

    def test_no_rotation_below_the_limit(self):
        self._patch(10_000_000, 3)
        self._write(5)
        self.assertEqual([p.name for p in self.dir.iterdir()], ["audit.jsonl"])

    def test_rotates_when_the_limit_is_reached(self):
        self._patch(1, 3)
        self._write(3)
        self.assertTrue((self.dir / "audit.jsonl.1").is_file())
        self.assertEqual(len((self.dir / "audit.jsonl").read_text(encoding="utf-8").splitlines()), 1)

    def test_keeps_only_keep_old_files(self):
        self._patch(1, 2)
        self._write(8)
        names = sorted(p.name for p in self.dir.iterdir())
        self.assertEqual(names, ["audit.jsonl", "audit.jsonl.1", "audit.jsonl.2"])

    def test_recent_events_read_across_files(self):
        self._patch(1, 3)
        self._write(4)  # mỗi file một sự kiện: e3 | .1=e2 | .2=e1 | .3=e0
        self.assertEqual([e["event"] for e in audit.recent_events(3)], ["e1", "e2", "e3"])
        self.assertEqual([e["event"] for e in audit.recent_events(200)], ["e0", "e1", "e2", "e3"])


    def test_keep_one_and_reading_when_only_the_rotated_file_exists(self):
        self._patch(1, 1)
        self._write(3)
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["audit.jsonl", "audit.jsonl.1"])
        (self.dir / "audit.jsonl").unlink()  # file hiện tại chưa có (vừa xoay xong, chưa ghi) nhưng .1 có
        self.assertEqual([e["event"] for e in audit.recent_events(5)], ["e1"])

    def test_visibility_is_kept_as_an_allowed_field(self):
        self._patch(10_000_000, 3)
        audit.write_event("content.visibility", target_id="v1", kind="video", visibility="public")
        self.assertEqual(audit.recent_events(1)[-1]["visibility"], "public")


if __name__ == "__main__":
    unittest.main()
