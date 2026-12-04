"""Bước slide_ocr: đọc chữ trên ảnh đại diện của trạng thái slide (giả lập ffmpeg và EasyOCR, không cần GPU)."""
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from vskr.pipeline import frames, ocr, slide_ocr
from vskr.pipeline.slide_change import states_path
from vskr.pipeline.slide_ocr import groups_path, source_signature, states_to_read, text_path

SLIDE_PARAMS = {
    "method": "diff", "sample_fps": 1.0, "work_width": 256, "pixel_threshold": 25, "min_blob_area": 0.0015,
    "min_change_area": 0.002, "stable_frames": 3, "stable_area": 0.001, "busy_ratio": 0.2,
    "slide_area": 0.3, "ignore_top": 0.0, "ignore_bottom": 0.0,
    "knn_history": 15, "knn_dist2_threshold": 100, "knn_warmup": 5, "knn_still_ratio": 0.001,
    "knn_motion_ratio": 0.03, "dedup_hash_dist": 6, "dedup_ssim": 0.95,
}


class TestSlideOcr(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vdir = self.tmp / "videos" / "v1"
        self.vdir.mkdir(parents=True)
        (self.vdir / "source.mp4").write_bytes(b"video")
        meta = {"video_id": "v1", "source_file": "source.mp4", "has_video_file": True, "duration": 60}
        (self.vdir / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        self.states = {"algorithm_version": 2, "params": SLIDE_PARAMS, "states": [
            {"id": 0, "start": 0.0, "end": 5.0, "frame_t": 0.0, "kind": "start", "blank": True},
            {"id": 1, "start": 5.0, "end": 20.0, "frame_t": 7.0, "kind": "slide", "blank": False},
            {"id": 2, "start": 20.0, "end": 60.0, "frame_t": 22.0, "kind": "partial", "blank": False},
        ]}
        states_path(self.vdir, "diff").write_text(json.dumps(self.states), encoding="utf-8")
        self.cfg = {"paths": {"data_dir": str(self.tmp)}, "slide_change": dict(SLIDE_PARAMS),
                    "ocr": {"engine": "easyocr", "lang": ["vi", "en"], "score_threshold": 0.4,
                            "unload_ollama_first": False},
                    "frames": {"max_width": 1280},
                    "slide_ocr": {"line_match": 0.8, "chrome_ratio": 0.5}}

    def _run(self, **kwargs):
        def read(path):
            return [{"text": f"chữ {Path(path).stem}", "score": 0.9, "box": [[0, 0], [1, 0], [1, 1], [0, 1]]}]

        with mock.patch.object(frames, "grab_frame") as grab, \
             mock.patch.object(ocr, "_engine", return_value=read) as engine, \
             mock.patch("sys.stdout", new_callable=io.StringIO):
            result = slide_ocr.run(self.cfg, ["v1"], **kwargs)
        return result, grab, engine

    def test_reads_every_non_blank_state_at_its_frame_time(self):
        result, grab, engine = self._run()
        engine.assert_called_once()
        self.assertEqual([c.args[1] for c in grab.call_args_list], [7.0, 22.0])
        self.assertEqual(grab.call_args_list[0].args[2].name, "s_0001.jpg")
        saved = json.loads(text_path(self.vdir, "diff").read_text(encoding="utf-8"))
        self.assertEqual(saved["method"], "diff")
        self.assertEqual([s["id"] for s in saved["states"]], [1, 2])
        self.assertEqual(saved["states"][0]["path"], "slide_frames/diff/s_0001.jpg")
        self.assertEqual(saved["states"][1]["lines"][0]["text"], "chữ s_0002")
        self.assertEqual(len(result), 1)
        groups = json.loads(groups_path(self.vdir, "diff").read_text(encoding="utf-8"))
        self.assertEqual(groups["state_count"], 3)
        self.assertEqual(groups["merge_params"], {"line_match": 0.8, "chrome_ratio": 0.5})

    def test_grouping_is_redone_without_reading_again(self):
        self._run()
        groups_path(self.vdir, "diff").unlink()
        self.cfg["slide_ocr"]["line_match"] = 0.9
        _result, grab, _engine = self._run()
        grab.assert_not_called()
        groups = json.loads(groups_path(self.vdir, "diff").read_text(encoding="utf-8"))
        self.assertEqual(groups["merge_params"]["line_match"], 0.9)

    def test_same_detection_is_not_read_twice_but_a_new_one_is(self):
        self._run()
        _result, grab, engine = self._run()
        grab.assert_not_called()
        engine.assert_not_called()  # không nạp model khi không có gì để đọc
        self.states["states"][2]["frame_t"] = 23.0  # chạy lại vskr slides cho mốc khác
        states_path(self.vdir, "diff").write_text(json.dumps(self.states), encoding="utf-8")
        _result, grab, _engine = self._run()
        self.assertEqual(grab.call_count, 2)
        _result, grab, _engine = self._run(force=True)
        self.assertEqual(grab.call_count, 2)

    def test_changed_ocr_settings_read_again(self):
        self._run()
        self.cfg["ocr"]["score_threshold"] = 0.5
        _result, grab, _engine = self._run()
        self.assertEqual(grab.call_count, 2)
        self.cfg["frames"]["max_width"] = 960  # ảnh nhỏ hơn thì chữ đọc được có thể khác
        _result, grab, _engine = self._run()
        self.assertEqual(grab.call_count, 2)

    def test_one_failing_frame_does_not_lose_the_others(self):
        def flaky(_video, t, _out, _width):
            if t == 7.0:
                raise RuntimeError("ffmpeg lỗi")

        with mock.patch.object(frames, "grab_frame", side_effect=flaky), \
             mock.patch.object(ocr, "_engine", return_value=lambda path: [{"text": "Bài 1", "score": 0.9, "box": None}]), \
             mock.patch("sys.stdout", new_callable=io.StringIO):
            slide_ocr.run(self.cfg, ["v1"])
        saved = json.loads(text_path(self.vdir, "diff").read_text(encoding="utf-8"))
        self.assertEqual(saved["error_count"], 1)
        self.assertIn("ffmpeg lỗi", saved["states"][0]["error"])
        self.assertEqual(saved["states"][0]["lines"], [])
        self.assertEqual(saved["states"][1]["lines"][0]["text"], "Bài 1")

    def test_missing_states_file_is_skipped_with_a_hint(self):
        states_path(self.vdir, "diff").unlink()
        with mock.patch.object(ocr, "_engine") as engine, mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(slide_ocr.run(self.cfg, ["v1"]), [])
        engine.assert_not_called()
        self.assertIn("vskr slides --video v1 --method diff", out.getvalue())

    def test_method_comes_from_config(self):
        self.cfg["slide_change"]["method"] = "knn"
        states_path(self.vdir, "knn").write_text(json.dumps(self.states), encoding="utf-8")
        self._run()
        self.assertTrue(text_path(self.vdir, "knn").is_file())
        self.assertFalse(text_path(self.vdir, "diff").is_file())

    def test_helpers(self):
        self.assertEqual([s["id"] for s in states_to_read(self.states)], [1, 2])
        sig = source_signature(self.states, self.cfg["ocr"], 1280)
        self.assertEqual(sig["frame_times"], [0.0, 7.0, 22.0])
        self.assertEqual(sig["max_width"], 1280)
        self.assertEqual(sig["ocr"], {"engine": "easyocr", "lang": ["vi", "en"], "score_threshold": 0.4})

    def test_cli_delegates_to_the_step_venv(self):
        from vskr import cli

        with mock.patch.object(sys, "argv", ["vskr", "slide_ocr", "--video", "v1"]), \
             mock.patch.object(cli, "load_config", return_value=self.cfg), \
             mock.patch("vskr.pipeline.steps.run_step") as run_step:
            cli.main()
        run_step.assert_called_once_with(self.cfg, "slide_ocr", ["v1"], force=False)

    def test_cli_method_reaches_the_child_through_the_environment(self):
        from vskr import cli

        seen = []

        def fake_run_step(cfg, step, video_ids, force=False):
            seen.append((cfg["slide_change"]["method"], os.environ.get(slide_ocr.METHOD_ENV), step))

        argv = ["vskr", "slide_ocr", "--video", "v1", "--method", "diff", "--method", "knn"]
        os.environ.pop(slide_ocr.METHOD_ENV, None)
        with mock.patch.object(sys, "argv", argv), \
             mock.patch.object(cli, "load_config", return_value=self.cfg), \
             mock.patch("vskr.pipeline.steps.run_step", side_effect=fake_run_step):
            cli.main()
        self.assertEqual(seen, [("diff", "diff", "slide_ocr"), ("knn", "knn", "slide_ocr")])
        self.assertNotIn(slide_ocr.METHOD_ENV, os.environ)  # trả lại môi trường như cũ
        self.assertEqual(self.cfg["slide_change"]["method"], "diff")  # cấu hình gốc không bị sửa

    def test_environment_override_selects_the_method_in_the_child(self):
        from vskr.config import load_config

        with mock.patch.dict(os.environ, {slide_ocr.METHOD_ENV: "knn"}):
            self.assertEqual(load_config()["slide_change"]["method"], "knn")

    def test_models_yaml_has_a_step_venv(self):
        from vskr.config import load_config
        from vskr.pipeline.steps import step_python

        self.assertIsNotNone(step_python(load_config(), "slide_ocr"))


if __name__ == "__main__":
    unittest.main()
