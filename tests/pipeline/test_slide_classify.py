"""Bước slide_classify: hỏi Qwen2.5-VL loại màn hình của ảnh đại diện từng nhóm (giả lập model, không cần GPU)."""
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from vskr.pipeline import slide_classify, vlm
from vskr.pipeline.slide_classify import build_prompt, kinds_path, ocr_text_of, parse_label, source_signature
from vskr.pipeline.slide_ocr import groups_path, text_path


class TestHelpers(unittest.TestCase):
    def test_parse_label_takes_the_first_label_word(self):
        self.assertEqual(parse_label("Slide."), "slide")
        self.assertEqual(parse_label(" terminal\n"), "terminal")
        self.assertEqual(parse_label("This is a code editor"), "code")
        self.assertEqual(parse_label("OTHER"), "other")

    def test_parse_label_without_a_label_is_unknown(self):
        self.assertEqual(parse_label("Tôi không chắc"), "unknown")
        self.assertEqual(parse_label("slideshow"), "unknown")  # không nhận từ ghép, tránh khớp nhầm
        self.assertEqual(parse_label("Slides"), "slide")  # số nhiều vẫn nhận
        self.assertEqual(parse_label(None), "unknown")

    def test_prompt_lists_every_label_and_adds_ocr_text(self):
        prompt = build_prompt("  SELECT *\n FROM sinh_vien ")
        for label in slide_classify.LABELS:
            self.assertIn(label, prompt)
        self.assertTrue(prompt.endswith("(for reference only): SELECT * FROM sinh_vien"))
        self.assertNotIn("for reference only", build_prompt(""))

    def test_ocr_text_is_joined_and_cut(self):
        row = {"lines": [{"text": "Bài 3"}, {"text": "JOIN  hai bảng"}]}
        self.assertEqual(ocr_text_of(row, 100), "Bài 3 JOIN hai bảng")
        self.assertEqual(ocr_text_of(row, 5), "Bài 3")
        self.assertEqual(ocr_text_of(None, 5), "")


class TestRun(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vdir = self.tmp / "videos" / "v1"
        (self.vdir / "slide_frames" / "diff").mkdir(parents=True)
        self.groups = {"video_id": "v1", "method": "diff", "groups": [
            {"id": 0, "start": 0.0, "end": 5.0, "state_ids": [0], "rep_id": 0, "frame_t": 0.0, "blank": True},
            {"id": 1, "start": 5.0, "end": 40.0, "state_ids": [1, 2], "rep_id": 2, "frame_t": 30.0, "blank": False},
            {"id": 2, "start": 40.0, "end": 60.0, "state_ids": [3], "rep_id": 3, "frame_t": 45.0, "blank": False},
        ]}
        self.texts = {"video_id": "v1", "method": "diff", "source": {"sig": 1}, "states": [
            {"id": 1, "frame_t": 7.0, "path": "slide_frames/diff/s_0001.jpg", "lines": [{"text": "Bài 3"}]},
            {"id": 2, "frame_t": 30.0, "path": "slide_frames/diff/s_0002.jpg", "lines": [{"text": "Bài 3"}]},
            {"id": 3, "frame_t": 45.0, "path": "slide_frames/diff/s_0003.jpg", "lines": [{"text": "$ ls -la"}]},
        ]}
        self._write()
        self.cfg = {"paths": {"data_dir": str(self.tmp)},
                    "slide_change": {"method": "diff"},
                    "vlm": {"model": "Qwen/Qwen2.5-VL-3B-Instruct", "load_in_4bit": True, "max_pixels": 602112},
                    "slide_classify": {"max_new_tokens": 8, "ocr_chars": 300}}

    def _write(self):
        groups_path(self.vdir, "diff").write_text(json.dumps(self.groups), encoding="utf-8")
        text_path(self.vdir, "diff").write_text(json.dumps(self.texts), encoding="utf-8")

    def _run(self, answers=None, **kwargs):
        answers = answers or {"s_0002.jpg": "Slide", "s_0003.jpg": "terminal"}
        asked = []

        def ask(_loaded, image_path, prompt, _max_pixels, _max_tokens):
            asked.append((Path(image_path).name, prompt))
            answer = answers[Path(image_path).name]
            if isinstance(answer, Exception):
                raise answer
            return answer

        fake_torch = mock.MagicMock()
        fake_torch.cuda.is_available.return_value = False
        with mock.patch.object(vlm, "_load", return_value=(fake_torch, "processor", "model")) as load, \
             mock.patch.object(slide_classify, "_ask_model", side_effect=ask), \
             mock.patch("sys.stdout", new_callable=io.StringIO):
            result = slide_classify.run(self.cfg, ["v1"], **kwargs)
        return result, load, asked

    def test_asks_once_per_group_on_its_representative_frame(self):
        result, load, asked = self._run()
        load.assert_called_once()
        self.assertEqual([name for name, _ in asked], ["s_0002.jpg", "s_0003.jpg"])
        self.assertIn("$ ls -la", asked[1][1])
        saved = json.loads(kinds_path(self.vdir, "diff").read_text(encoding="utf-8"))
        self.assertEqual([g["label"] for g in saved["groups"]], ["other", "slide", "terminal"])
        self.assertTrue(saved["groups"][0]["blank"])
        self.assertEqual(saved["groups"][1]["answer"], "Slide")
        self.assertEqual(saved["groups"][1]["rep_id"], 2)
        self.assertEqual(saved["counts"]["terminal"], 1)
        self.assertEqual(saved["error_count"], 0)
        self.assertEqual(len(result), 1)

    def test_same_input_is_not_asked_again_but_changes_are(self):
        self._run()
        _result, load, asked = self._run()
        load.assert_not_called()  # không nạp model khi không có gì để hỏi
        self.assertEqual(asked, [])
        self.texts["source"] = {"sig": 2}  # chạy lại slide_ocr với cấu hình khác
        self._write()
        _result, _load, asked = self._run()
        self.assertEqual(len(asked), 2)
        self.cfg["slide_classify"]["ocr_chars"] = 100
        _result, _load, asked = self._run()
        self.assertEqual(len(asked), 2)
        _result, _load, asked = self._run(force=True)
        self.assertEqual(len(asked), 2)

    def test_one_failing_frame_does_not_lose_the_others(self):
        self._run({"s_0002.jpg": RuntimeError("ảnh hỏng"), "s_0003.jpg": "code"})
        saved = json.loads(kinds_path(self.vdir, "diff").read_text(encoding="utf-8"))
        self.assertEqual(saved["groups"][1]["label"], "unknown")
        self.assertIn("ảnh hỏng", saved["groups"][1]["error"])
        self.assertEqual(saved["groups"][2]["label"], "code")
        self.assertEqual(saved["error_count"], 1)
        self.assertEqual(saved["counts"]["unknown"], 1)

    def test_frame_missing_because_slide_ocr_failed_is_recorded_without_asking(self):
        self.texts["states"][1]["error"] = "RuntimeError: ffmpeg lỗi"
        self._write()
        _result, _load, asked = self._run()
        self.assertEqual([name for name, _ in asked], ["s_0003.jpg"])
        saved = json.loads(kinds_path(self.vdir, "diff").read_text(encoding="utf-8"))
        self.assertIn("ffmpeg lỗi", saved["groups"][1]["error"])

    def test_model_load_failure_stops_without_writing_results(self):
        with mock.patch.object(vlm, "_load", side_effect=RuntimeError("CUDA out of memory")) as load, \
             mock.patch("sys.stdout", new_callable=io.StringIO):
            with self.assertRaises(RuntimeError):
                slide_classify.run(self.cfg, ["v1"])
        load.assert_called_once()  # không thử nạp lại cho từng nhóm
        self.assertFalse(kinds_path(self.vdir, "diff").exists())

    def test_results_with_errors_are_asked_again(self):
        self._run({"s_0002.jpg": RuntimeError("ảnh hỏng"), "s_0003.jpg": "code"})
        _result, _load, asked = self._run()
        self.assertEqual([name for name, _ in asked], ["s_0002.jpg", "s_0003.jpg"])
        saved = json.loads(kinds_path(self.vdir, "diff").read_text(encoding="utf-8"))
        self.assertEqual(saved["error_count"], 0)
        _result, _load, asked = self._run()
        self.assertEqual(asked, [])  # hết lỗi thì dùng lại

    def test_missing_slide_ocr_output_is_skipped_with_a_hint(self):
        groups_path(self.vdir, "diff").unlink()
        with mock.patch.object(vlm, "_load") as load, mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(slide_classify.run(self.cfg, ["v1"]), [])
        load.assert_not_called()
        self.assertIn("vskr slide_ocr --video v1 --method diff", out.getvalue())

    def test_unknown_method_is_refused(self):
        self.cfg["slide_change"]["method"] = "abc"
        with self.assertRaises(ValueError):
            slide_classify.run(self.cfg, ["v1"])

    def test_signature_covers_model_prompt_and_frames(self):
        sig = source_signature(self.groups, self.texts, self.cfg["vlm"], self.cfg["slide_classify"])
        self.assertEqual(sig["groups"], [[0, 0, 0.0], [1, 2, 30.0], [2, 3, 45.0]])
        self.assertEqual(sig["vlm"]["model"], "Qwen/Qwen2.5-VL-3B-Instruct")
        self.assertEqual(sig["prompt_version"], slide_classify.PROMPT_VERSION)
        self.assertEqual(sig["text_source"], {"sig": 1})

    def test_cli_runs_the_step_per_method(self):
        from vskr import cli

        seen = []
        argv = ["vskr", "slide_classify", "--video", "v1", "--method", "diff", "--method", "knn"]
        with mock.patch.object(sys, "argv", argv), \
             mock.patch.object(cli, "load_config", return_value=self.cfg), \
             mock.patch("vskr.pipeline.steps.run_step",
                        side_effect=lambda cfg, step, ids, force=False: seen.append((cfg["slide_change"]["method"], step))):
            cli.main()
        self.assertEqual(seen, [("diff", "slide_classify"), ("knn", "slide_classify")])

    def test_models_yaml_has_the_section_and_a_step_venv(self):
        from vskr.config import load_config
        from vskr.pipeline.steps import step_python

        cfg = load_config()
        self.assertIsNotNone(step_python(cfg, "slide_classify"))
        self.assertGreater(int(cfg["slide_classify"]["max_new_tokens"]), 0)
        self.assertGreater(int(cfg["slide_classify"]["ocr_chars"]), 0)


if __name__ == "__main__":
    unittest.main()
