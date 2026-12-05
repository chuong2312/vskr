"""Chọn đầu cảnh khi lập chỉ mục: scenes.json tốt, rỗng/định dạng cũ, chỉ có frames.json, không có gì."""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from vskr.retrieval.index import load_scene_starts
from vskr.util import write_json


class TestLoadSceneStarts(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.vdir = Path(self._tmp.name)

    def _load(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            return load_scene_starts(self.vdir, "vid"), buf.getvalue()

    def test_good_scenes_file(self):
        """scenes.json tốt thì dùng nó, không in log dự phòng."""
        write_json(self.vdir / "scenes.json", {"scene_starts": [0.0, 10.5, 30.0]})
        write_json(self.vdir / "frames.json", {"scene_starts": [1.0]})
        starts, log = self._load()
        self.assertEqual(starts, [0.0, 10.5, 30.0])
        self.assertEqual(log, "")

    def test_empty_scenes_falls_back_to_frames(self):
        """scenes.json có scene_starts rỗng (như video PostgreSQL) thì lấy từ frames.json và in log."""
        write_json(self.vdir / "scenes.json", {"scene_starts": [], "scene_count": 0})
        write_json(self.vdir / "frames.json", {"scene_starts": [0.0, 169.5, 174.667]})
        starts, log = self._load()
        self.assertEqual(starts, [0.0, 169.5, 174.667])
        self.assertIn("frames.json", log)

    def test_old_format_scenes_falls_back_to_frames(self):
        """scenes.json không có scene_starts hoặc sai định dạng thì lấy từ frames.json."""
        for body in ({"scenes": [[0, 5]]}, [1, 2, 3], {"scene_starts": "x"}):
            with self.subTest(body=body):
                write_json(self.vdir / "scenes.json", body)
                write_json(self.vdir / "frames.json", {"scene_starts": [0.0, 20.0]})
                starts, log = self._load()
                self.assertEqual(starts, [0.0, 20.0])
                self.assertIn("frames.json", log)

    def test_only_frames_file(self):
        """Chỉ có frames.json thì dùng nó."""
        write_json(self.vdir / "frames.json", {"scene_starts": [0.0, 7.0]})
        starts, _ = self._load()
        self.assertEqual(starts, [0.0, 7.0])

    def test_neither_file(self):
        """Không có cả hai thì trả về rỗng để chia theo cửa sổ thời gian."""
        starts, log = self._load()
        self.assertEqual(starts, [])
        self.assertEqual(log, "")


if __name__ == "__main__":
    unittest.main()
