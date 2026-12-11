"""ASR với thuật ngữ trên màn hình làm hotwords và tên file kết quả riêng (``vskr.pipeline.asr``).

Dùng model faster-whisper giả nên không cần GPU, không tải model.
"""
import contextlib
import io
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from vskr.pipeline import asr


class _FakeTokenizer:
    def encode(self, text, add_special_tokens=False):
        return SimpleNamespace(ids=text.split())


class _FakeModel:
    instances = []

    def __init__(self, name, device, compute_type):
        self.calls = []
        self.hf_tokenizer = _FakeTokenizer()
        _FakeModel.instances.append(self)

    def transcribe(self, path, **kwargs):
        self.calls.append(kwargs)
        segment = SimpleNamespace(start=1.0, end=2.0, text=" xin chào", avg_logprob=-0.1, no_speech_prob=0.01)
        return [segment], SimpleNamespace(language="vi", language_probability=0.99)


def _fake_whisper():
    module = types.ModuleType("faster_whisper")
    module.WhisperModel = _FakeModel
    return module


@contextlib.contextmanager
def _two_parts(audio_path, duration, part_duration, temp_root):
    yield [(0.0, Path(audio_path), 900.0), (900.0, Path(audio_path), 900.0)]


class TestAsrHotwords(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = {
            "paths": {"data_dir": self.tmp.name},
            "asr": {"engine": "faster-whisper", "model": "fake", "device": "cpu", "compute_type": "int8",
                    "language": "vi", "vad_filter": True, "beam_size": 5, "condition_on_previous_text": False,
                    "segment_duration_s": 900, "initial_prompt": "", "unload_ollama_first": False,
                    "screen_hotwords": False, "hotwords_max_terms": 50, "hotwords_max_tokens": 120,
                    "word_timestamps": False, "split_max_s": 10},
            "chunk": {"code_text_method": "diff", "screen_text_filter": {}},
        }
        self.vdir = Path(self.tmp.name) / "videos" / "v1"
        self.vdir.mkdir(parents=True)
        (self.vdir / "audio.wav").write_bytes(b"")
        rows = [{"start": 100.0, "end": 110.0, "text": "Sử dụng đồ hoạ DBeaver", "box": [[0, 100], [9, 100], [9, 110], [0, 110]]},
                {"start": 1000.0, "end": 1010.0, "text": "pgAdmin 4", "box": [[0, 100], [9, 100], [9, 110], [0, 110]]}]
        (self.vdir / "screen_text.json").write_text(json.dumps(rows), encoding="utf-8")
        (self.vdir / "transcript.json").write_text('{"segments": []}', encoding="utf-8")
        _FakeModel.instances.clear()
        # Chỉ thay đúng khoá faster_whisper: patch.dict(sys.modules) khi trả lại sẽ xoá cả module nạp trong lúc
        # vá (torch), mà torch không nạp lại được trong cùng tiến trình.
        saved = sys.modules.get("faster_whisper")
        sys.modules["faster_whisper"] = _fake_whisper()
        self.addCleanup(self._restore_whisper, saved)
        patches = [mock.patch.object(asr, "probe_duration", return_value=1800.0),
                   mock.patch.object(asr, "_audio_parts", _two_parts)]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    @staticmethod
    def _restore_whisper(saved):
        if saved is None:
            sys.modules.pop("faster_whisper", None)
        else:
            sys.modules["faster_whisper"] = saved

    def _run(self, **kwargs):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            asr.run(self.cfg, ["v1"], **kwargs)
        return out.getvalue()

    def test_each_part_gets_the_terms_on_screen_during_it_and_the_used_transcript_is_untouched(self):
        self._run(screen_hotwords=True, out_stem="transcript.hotwords")
        calls = _FakeModel.instances[0].calls
        self.assertEqual([c["hotwords"] for c in calls], ["DBeaver", "pgAdmin"])
        self.assertEqual((self.vdir / "transcript.json").read_text(encoding="utf-8"), '{"segments": []}')
        for suffix in (".json", ".txt", ".srt"):
            self.assertTrue((self.vdir / f"transcript.hotwords{suffix}").is_file(), suffix)
        meta = json.loads((self.vdir / "transcript.hotwords.json").read_text(encoding="utf-8"))
        self.assertIs(meta["screen_hotwords"], True)
        self.assertEqual(meta["hotwords"], [{"start": 0.0, "end": 900.0, "terms": ["DBeaver"]},
                                            {"start": 900.0, "end": 1800.0, "terms": ["pgAdmin"]}])
        self.assertEqual([s["start"] for s in meta["segments"]], [1.0, 901.0])

    def test_off_by_default_follows_config(self):
        self._run(force=True)
        self.assertEqual([c["hotwords"] for c in _FakeModel.instances[0].calls], [None, None])
        meta = json.loads((self.vdir / "transcript.json").read_text(encoding="utf-8"))
        self.assertIs(meta["screen_hotwords"], False)
        self.assertEqual(meta["hotwords"], [])

    def test_config_switch_turns_it_on(self):
        self.cfg["asr"]["screen_hotwords"] = True
        self._run(force=True)
        self.assertEqual([c["hotwords"] for c in _FakeModel.instances[0].calls], ["DBeaver", "pgAdmin"])

    def test_video_without_screen_text_runs_without_hotwords(self):
        (self.vdir / "screen_text.json").unlink()
        out = self._run(screen_hotwords=True, out_stem="transcript.hotwords")
        self.assertIn("chưa có chữ màn hình", out)
        self.assertEqual([c["hotwords"] for c in _FakeModel.instances[0].calls], [None, None])
        meta = json.loads((self.vdir / "transcript.hotwords.json").read_text(encoding="utf-8"))
        self.assertEqual([part["terms"] for part in meta["hotwords"]], [[], []])

    def test_existing_output_is_skipped_unless_forced(self):
        out = self._run(screen_hotwords=True)
        self.assertIn("đã có transcript.json", out)
        self.assertEqual(_FakeModel.instances, [])

    def test_output_name_must_be_a_transcript_file(self):
        for stem in ("meta", "transcript/../meta", "transcript.", "../transcript", "transcript.a.b"):
            with self.subTest(stem=stem), self.assertRaises(ValueError):
                asr.run(self.cfg, ["v1"], out_stem=stem)
        self.assertEqual(_FakeModel.instances, [])

    def test_initial_prompt_tokens_come_out_of_the_hotword_budget(self):
        rows = [{"start": 100.0, "end": 110.0, "text": "DBeaver pgAdmin", "box": [[0, 100], [9, 100], [9, 110], [0, 110]]}]
        (self.vdir / "screen_text.json").write_text(json.dumps(rows), encoding="utf-8")
        self.cfg["asr"]["hotwords_max_tokens"] = 3  # tokenizer giả: mỗi từ một token, "DBeaver, pgAdmin" là 2
        self._run(screen_hotwords=True, out_stem="transcript.a")
        self.assertEqual(_FakeModel.instances[-1].calls[0]["hotwords"], "DBeaver, pgAdmin")
        self.cfg["asr"]["initial_prompt"] = "bài giảng"  # 2 token, còn 1
        self._run(screen_hotwords=True, out_stem="transcript.b")
        self.assertEqual(_FakeModel.instances[-1].calls[0]["hotwords"], "DBeaver")

    def test_show_hotwords_prints_terms_without_loading_the_model(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            asr.show_hotwords(self.cfg, ["v1"])
        text = out.getvalue()
        self.assertIn("asr.screen_hotwords đang tắt", text)
        self.assertIn("v1 00:00–15:00: 1 thuật ngữ", text)
        self.assertIn("DBeaver", text)
        self.assertIn("pgAdmin", text)
        self.assertEqual(_FakeModel.instances, [])


class TestPartBounds(unittest.TestCase):
    def test_matches_the_parts_asr_cuts(self):
        self.assertEqual(asr._part_bounds(100.0, 900), [(0.0, 100.0)])
        self.assertEqual(asr._part_bounds(2000.0, 900), [(0.0, 900), (900.0, 900), (1800.0, 200.0)])


class TestCli(unittest.TestCase):
    def _main(self, *argv):
        from vskr import cli

        with mock.patch.object(sys, "argv", ["vskr", "asr", "--video", "v1", *argv]), \
                mock.patch.object(asr, "run") as run, mock.patch.object(asr, "show_hotwords") as show:
            cli.main()
        return run, show

    def _main_fails(self, *argv):
        with contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as raised:
            self._main(*argv)
        self.assertEqual(raised.exception.code, 2)
        return err.getvalue()

    def test_flags_do_not_need_out_stem_now_that_config_defaults_on(self):
        # Chạy thường ghi transcript.json theo cấu hình; cờ chỉ ép bật/tắt, không còn bắt buộc --out-stem.
        run, _ = self._main("--screen-hotwords", "--word-timestamps", "--force")
        self.assertEqual(run.call_args.kwargs["out_stem"], "transcript")
        self.assertIs(run.call_args.kwargs["screen_hotwords"], True)
        self.assertIs(run.call_args.kwargs["word_timestamps"], True)

    def test_bad_out_stem_is_a_short_error(self):
        self.assertIn("tên file kết quả phải là transcript", self._main_fails("--out-stem", "meta"))

    def test_flags_reach_asr_run(self):
        run, show = self._main("--screen-hotwords", "--out-stem", "transcript.hotwords", "--force")
        _, kwargs = run.call_args
        self.assertEqual(run.call_args.args[1], ["v1"])
        self.assertEqual(kwargs, {"force": True, "screen_hotwords": True, "out_stem": "transcript.hotwords",
                                  "word_timestamps": None})
        show.assert_not_called()

    def test_without_flag_the_config_decides(self):
        run, _ = self._main()
        self.assertEqual(run.call_args.kwargs, {"force": False, "screen_hotwords": None, "out_stem": "transcript",
                                                "word_timestamps": None})

    def test_word_timestamps_flag_reaches_asr_run(self):
        run, _ = self._main("--word-timestamps", "--out-stem", "transcript.words", "--force")
        self.assertIs(run.call_args.kwargs["word_timestamps"], True)

    def test_no_flags_force_features_off(self):
        run, _ = self._main("--no-screen-hotwords", "--no-word-timestamps")
        self.assertIs(run.call_args.kwargs["screen_hotwords"], False)
        self.assertIs(run.call_args.kwargs["word_timestamps"], False)

    def test_default_config_turns_both_features_on(self):
        from vskr.config import ROOT
        import yaml

        a = yaml.safe_load((ROOT / "configs" / "models.yaml").read_text(encoding="utf-8"))["asr"]
        self.assertIs(a["screen_hotwords"], True)
        self.assertIs(a["word_timestamps"], True)

    def test_show_hotwords_does_not_run_asr(self):
        run, show = self._main("--show-hotwords")
        run.assert_not_called()
        self.assertEqual(show.call_args.args[1], ["v1"])


if __name__ == "__main__":
    unittest.main()
