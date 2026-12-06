"""Chia lại đoạn chép lời theo câu bằng mốc từng từ (``asr.split_words``, ``asr.word_timestamps``).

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


def _w(start, end, text):
    return (start, end, text)


class TestSplitWords(unittest.TestCase):
    def test_cuts_after_sentence_ends(self):
        words = [_w(0, 1, " Xin"), _w(1, 2, " chào."), _w(2, 3, " Hôm"), _w(3, 4, " nay?"), _w(4, 5, " Được")]
        self.assertEqual(asr.split_words(words, 10), [(0, 2, "Xin chào."), (2, 4, "Hôm nay?"), (4, 5, "Được")])

    def test_long_sentence_is_cut_at_the_comma_nearest_the_middle(self):
        words = [_w(0, 2, " a,"), _w(2, 5, " b"), _w(5, 9, " c,"), _w(9, 12, " d"), _w(12, 16, " e,"), _w(16, 20, " f")]
        self.assertEqual(asr.split_words(words, 12), [(0, 9, "a, b c,"), (9, 20, "d e, f")])

    def test_without_commas_it_cuts_at_the_longest_pause(self):
        # Chỗ ngắt dài nhất (9 → 11 giây) không nằm giữa câu.
        words = [_w(0, 3, " một"), _w(3.1, 6, " hai"), _w(6.1, 9, " ba"), _w(11, 14, " bốn")]
        self.assertEqual(asr.split_words(words, 10), [(0, 9, "một hai ba"), (11, 14, "bốn")])

    def test_keeps_cutting_until_every_piece_fits(self):
        words = [_w(i * 3, i * 3 + 2.9, f" w{i}") for i in range(10)]  # 30 giây, không dấu câu, ngắt đều
        pieces = asr.split_words(words, 8)
        self.assertTrue(all(end - start <= 8 for start, end, _ in pieces))
        self.assertEqual(" ".join(text for _, _, text in pieces), " ".join(f"w{i}" for i in range(10)))

    def test_a_single_long_word_stays_whole(self):
        self.assertEqual(asr.split_words([_w(0, 15, " dàiii")], 10), [(0, 15, "dàiii")])


class _FakeModel:
    instances = []

    def __init__(self, name, device, compute_type):
        self.calls = []
        _FakeModel.instances.append(self)

    def transcribe(self, path, **kwargs):
        self.calls.append(kwargs)
        words = [SimpleNamespace(start=1.0, end=2.0, word=" Xin"), SimpleNamespace(start=2.0, end=3.0, word=" chào."),
                 SimpleNamespace(start=4.0, end=5.0, word=" Bắt"), SimpleNamespace(start=5.0, end=6.0, word=" đầu.")]
        segment = SimpleNamespace(start=1.0, end=6.0, text=" Xin chào. Bắt đầu.", avg_logprob=-0.2, no_speech_prob=0.01,
                                  words=words if kwargs.get("word_timestamps") else None)
        return [segment], SimpleNamespace(language="vi", language_probability=0.99)


class TestRunWithWordTimestamps(unittest.TestCase):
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
        saved = sys.modules.get("faster_whisper")
        module = types.ModuleType("faster_whisper")
        module.WhisperModel = _FakeModel
        sys.modules["faster_whisper"] = module
        self.addCleanup(lambda: sys.modules.pop("faster_whisper") if saved is None
                        else sys.modules.__setitem__("faster_whisper", saved))
        patch = mock.patch.object(asr, "probe_duration", return_value=100.0)
        patch.start()
        self.addCleanup(patch.stop)
        _FakeModel.instances.clear()

    def _run(self, **kwargs):
        with contextlib.redirect_stdout(io.StringIO()):
            asr.run(self.cfg, ["v1"], force=True, **kwargs)
        return json.loads((self.vdir / "transcript.json").read_text(encoding="utf-8"))

    def test_word_timestamps_split_each_segment_into_sentences(self):
        meta = self._run(word_timestamps=True)
        self.assertIs(_FakeModel.instances[0].calls[0]["word_timestamps"], True)
        self.assertEqual([(s["start"], s["end"], s["text"]) for s in meta["segments"]],
                         [(1.0, 3.0, "Xin chào."), (4.0, 6.0, "Bắt đầu.")])
        self.assertEqual([s["id"] for s in meta["segments"]], [0, 1])
        self.assertEqual(meta["segments"][1]["avg_logprob"], -0.2)
        self.assertEqual((meta["word_timestamps"], meta["split_max_s"]), (True, 10.0))

    def test_off_by_default_keeps_whisper_segments(self):
        meta = self._run()
        self.assertIs(_FakeModel.instances[0].calls[0]["word_timestamps"], False)
        self.assertEqual([s["text"] for s in meta["segments"]], ["Xin chào. Bắt đầu."])
        self.assertEqual((meta["word_timestamps"], meta["split_max_s"]), (False, None))

    def test_config_switch_turns_it_on(self):
        self.cfg["asr"]["word_timestamps"] = True
        self.assertEqual(len(self._run()["segments"]), 2)


if __name__ == "__main__":
    unittest.main()
