"""Bước code_text: Qwen chép nguyên văn màn hình code/terminal (giả lập model, không cần GPU)."""
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from vskr.pipeline import code_text, vlm
from vskr.pipeline.code_text import answer_lines, code_text_path, collapse_repeats, is_looping

GROUPS = {"groups": [
    {"id": 0, "start": 0.0, "end": 20.0, "state_ids": [0], "rep_id": 0, "frame_t": 5.0, "blank": False},
    {"id": 1, "start": 20.0, "end": 60.0, "state_ids": [1, 2], "rep_id": 2, "frame_t": 50.0, "blank": False},
    {"id": 2, "start": 60.0, "end": 90.0, "state_ids": [3], "rep_id": 3, "frame_t": 70.0, "blank": False},
    {"id": 3, "start": 90.0, "end": 99.0, "state_ids": [4], "rep_id": 4, "frame_t": 95.0, "blank": True},
]}
KINDS = {"source": {"groups": [[0, 0, 5.0], [1, 2, 50.0], [2, 3, 70.0], [3, 4, 95.0]]}, "groups": [
    {"group_id": 0, "label": "slide"}, {"group_id": 1, "label": "code"}, {"group_id": 2, "label": "terminal"},
    {"group_id": 3, "label": "code"},
]}
TEXTS = {"states": [
    {"id": 0, "path": "slide_frames/diff/s_0000.jpg", "lines": []},
    {"id": 2, "path": "slide_frames/diff/s_0002.jpg", "lines": []},
    {"id": 3, "path": "slide_frames/diff/s_0003.jpg", "lines": []},
]}


class TestHelpers(unittest.TestCase):
    def test_collapse_repeats_keeps_short_runs(self):
        self.assertEqual(collapse_repeats(["GO", "GO", "GO", "x", "0", "0", "0", "0"], 2), ["GO", "GO", "x", "0", "0"])
        self.assertEqual(collapse_repeats(["END", "a", "END"], 1), ["END", "a", "END"])  # lặp không liền nhau thì giữ

    def test_is_looping_needs_complete_identical_lines(self):
        self.assertTrue(is_looping("SELECT 1\n" + "| | |\n" * 6))
        self.assertFalse(is_looping("| | |\n" * 5 + "| | "))  # dòng cuối đang viết dở không tính
        self.assertFalse(is_looping("a\nb\nc\nd\ne\nf\n"))

    def test_stopping_criteria_fires_on_a_loop(self):
        import torch

        class Processor:
            def __init__(self):
                self.text = "SELECT 1\n"

            def batch_decode(self, ids, skip_special_tokens=True):
                return [self.text]

        processor = Processor()
        stop = code_text._stopping(processor)[0]
        ids = torch.zeros((1, 10), dtype=torch.long)
        self.assertFalse(any(bool(stop(ids, None)[0]) for _ in range(16)))  # chưa lặp
        processor.text = "SELECT 1\n" + "0\n" * 6
        flags = [bool(stop(ids, None)[0]) for _ in range(16)]
        self.assertEqual(flags.count(True), 1)  # cứ 16 token mới kiểm một lần

    def test_answer_lines(self):
        self.assertEqual(answer_lines("```sql\nCREATE DATABASE A\n\n```"), ["CREATE DATABASE A"])


class TestRun(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vdir = self.tmp / "videos" / "v1"
        self.vdir.mkdir(parents=True)
        for name, payload in (("slide_groups.diff.json", GROUPS), ("slide_kinds.diff.json", KINDS),
                              ("slide_text.diff.json", TEXTS)):
            (self.vdir / name).write_text(json.dumps(payload), encoding="utf-8")
        self.cfg = {"paths": {"data_dir": str(self.tmp)}, "slide_change": {"method": "diff"},
                    "vlm": {"model": "Qwen/Qwen2.5-VL-3B-Instruct", "load_in_4bit": True},
                    "code_text": {"labels": ["code", "terminal"], "max_new_tokens": 64, "max_pixels": 921600, "max_repeat": 2}}

    def _run(self, answers=None, **kwargs):
        answers = answers or {"s_0002.jpg": "CREATE DATABASE SQLDBQuery1\n-- Tạo DB 2", "s_0003.jpg": "C:\\> dir\n0\n0\n0\n0"}
        asked = []

        def transcribe(_loaded, image_path, _max_pixels, _max_tokens):
            asked.append(Path(image_path).name)
            answer = answers[Path(image_path).name]
            if isinstance(answer, Exception):
                raise answer
            return answer

        fake_torch = mock.MagicMock()
        fake_torch.cuda.is_available.return_value = False
        with mock.patch.object(vlm, "_load", return_value=(fake_torch, "processor", "model")) as load, \
             mock.patch.object(code_text, "_transcribe", side_effect=transcribe), \
             mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            result = code_text.run(self.cfg, ["v1"], **kwargs)
        return result, load, asked, out.getvalue()

    def test_only_code_and_terminal_groups_are_transcribed_and_loops_trimmed(self):
        result, load, asked, _log = self._run()
        load.assert_called_once()
        self.assertEqual(asked, ["s_0002.jpg", "s_0003.jpg"])  # bỏ slide và nhóm trống
        saved = json.loads(code_text_path(self.vdir, "diff").read_text(encoding="utf-8"))
        rows = saved["rows"]
        self.assertEqual([(r["group_id"], r["label"]) for r in rows], [(1, "code"), (2, "terminal")])
        self.assertEqual(rows[0]["text"], "CREATE DATABASE SQLDBQuery1 -- Tạo DB 2")
        self.assertEqual((rows[0]["start"], rows[0]["end"], rows[0]["type"]), (20.0, 60.0, "code"))
        self.assertEqual(rows[1]["lines"], ["C:\\> dir", "0", "0"])
        self.assertEqual((rows[1]["dropped_repeats"], saved["dropped_repeats"]), (2, 2))
        self.assertEqual(len(result), 1)

    def test_same_input_is_reused_but_errors_are_retried(self):
        self._run({"s_0002.jpg": RuntimeError("ảnh hỏng"), "s_0003.jpg": "dir"})
        saved = json.loads(code_text_path(self.vdir, "diff").read_text(encoding="utf-8"))
        self.assertEqual(saved["error_count"], 1)
        _result, _load, asked, _log = self._run()
        self.assertEqual(asked, ["s_0002.jpg", "s_0003.jpg"])  # có lỗi thì chép lại
        _result, load, asked, log = self._run()
        self.assertEqual(asked, [])
        load.assert_not_called()
        self.assertIn("dùng lại", log)

    def test_kinds_from_an_older_grouping_are_not_used(self):
        stale = dict(KINDS, source={"groups": [[0, 0, 5.0]]})
        (self.vdir / "slide_kinds.diff.json").write_text(json.dumps(stale), encoding="utf-8")
        result, load, asked, log = self._run()
        self.assertEqual((result, asked), ([], []))
        load.assert_not_called()
        self.assertIn("vskr slide_classify --video v1 --method diff", log)

    def test_missing_kinds_are_reported(self):
        (self.vdir / "slide_kinds.diff.json").unlink()
        result, _load, _asked, log = self._run()
        self.assertEqual(result, [])
        self.assertIn("chưa có slide_kinds.diff.json", log)

    def test_model_load_failure_stops_without_writing(self):
        with mock.patch.object(vlm, "_load", side_effect=RuntimeError("CUDA out of memory")), \
             mock.patch("sys.stdout", new_callable=io.StringIO):
            with self.assertRaises(RuntimeError):
                code_text.run(self.cfg, ["v1"])
        self.assertFalse(code_text_path(self.vdir, "diff").exists())

    def test_cli_runs_the_step_per_method(self):
        from vskr import cli

        seen = []
        argv = ["vskr", "code_text", "--video", "v1", "--method", "diff", "--method", "knn"]
        with mock.patch.object(sys, "argv", argv), \
             mock.patch.object(cli, "load_config", return_value=self.cfg), \
             mock.patch("vskr.pipeline.steps.run_step",
                        side_effect=lambda cfg, step, ids, force=False: seen.append((cfg["slide_change"]["method"], step))):
            cli.main()
        self.assertEqual(seen, [("diff", "code_text"), ("knn", "code_text")])

    def test_models_yaml_has_the_section_and_a_step_venv(self):
        from vskr.config import load_config
        from vskr.pipeline.steps import step_python

        cfg = load_config()
        self.assertIsNotNone(step_python(cfg, "code_text"))
        self.assertIn("code", cfg["code_text"]["labels"])
        self.assertGreater(int(cfg["code_text"]["max_repeat"]), 0)


if __name__ == "__main__":
    unittest.main()
