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

    def test_abbreviations_hesitations_and_lowercase_after_a_dot_are_not_sentence_ends(self):
        words = [_w(0, 1, " Ví"), _w(1, 2, " dụ"), _w(2, 3, " v.v."), _w(3, 4, " là"), _w(4, 5, " à..."),
                 _w(5, 6, " thì"), _w(6, 7, " Windows."), _w(7, 8, " và"), _w(8, 9, " 3.5")]
        self.assertEqual(asr.split_words(words, 20), [(0, 9, "Ví dụ v.v. là à... thì Windows. và 3.5")])

    def test_closing_brackets_and_quotes_after_the_dot_still_end_the_sentence(self):
        words = [_w(0, 1, " (xong.)"), _w(1, 2, " Tiếp"), _w(2, 3, " “hết?”"), _w(3, 4, " Rồi")]
        self.assertEqual(asr.split_words(words, 20), [(0, 1, "(xong.)"), (1, 3, "Tiếp “hết?”"), (3, 4, "Rồi")])

    def test_a_comma_near_the_edge_is_not_used(self):
        # "Vâng," ở giây đầu của câu 20 giây: cắt ở đó sẽ ra mẩu 1 giây, nên cắt ở chỗ ngắt hơi dài nhất (giây 12).
        words = [_w(0, 1, " Vâng,")] + [_w(t, t + 1, f" w{t}") for t in range(1, 12)] + \
                [_w(t + 0.5, t + 1.5, f" w{t}") for t in range(12, 19)]
        pieces = asr.split_words(words, 15)
        self.assertEqual([(start, end) for start, end, _ in pieces], [(0, 12), (12.5, 19.5)])

    def test_words_back_to_back_are_cut_near_the_middle(self):
        # faster-whisper hay cho mốc từ liền nhau (không có chỗ ngắt): khi đó cắt ở từ gần giữa nhất.
        words = [_w(t, t + 1, f" w{t}") for t in range(20)]
        self.assertEqual([(start, end) for start, end, _ in asr.split_words(words, 15)], [(0, 10), (10, 20)])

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

    def test_second_part_keeps_video_time_and_segments_without_words_keep_their_text(self):
        @contextlib.contextmanager
        def two_parts(audio_path, duration, part_duration, temp_root):
            yield [(0.0, Path(audio_path), 900.0), (900.0, Path(audio_path), 900.0)]

        def transcribe(model, path, **kwargs):
            model.calls.append(kwargs)
            with_words = SimpleNamespace(start=1.0, end=6.0, text=" Xin chào. Bắt đầu.", avg_logprob=-0.2,
                                         no_speech_prob=0.01,
                                         words=[SimpleNamespace(start=1.0, end=2.0, word=" Xin"),
                                                SimpleNamespace(start=2.0, end=3.0, word=" chào."),
                                                SimpleNamespace(start=4.0, end=6.0, word=" Bắt đầu.")])
            no_words = SimpleNamespace(start=7.0, end=8.0, text=" ừm", avg_logprob=-0.5, no_speech_prob=0.2, words=[])
            blank = SimpleNamespace(start=8.0, end=9.0, text=" ", avg_logprob=-0.5, no_speech_prob=0.2,
                                    words=[SimpleNamespace(start=8.0, end=9.0, word=" ")])
            return [with_words, no_words, blank], SimpleNamespace(language="vi", language_probability=0.99)

        with mock.patch.object(asr, "_audio_parts", two_parts), mock.patch.object(_FakeModel, "transcribe", transcribe):
            meta = self._run(word_timestamps=True)
        self.assertEqual([(s["start"], s["end"], s["text"]) for s in meta["segments"]],
                         [(1.0, 3.0, "Xin chào."), (4.0, 6.0, "Bắt đầu."), (7.0, 8.0, "ừm"),
                          (901.0, 903.0, "Xin chào."), (904.0, 906.0, "Bắt đầu."), (907.0, 908.0, "ừm")])
        self.assertEqual([s["id"] for s in meta["segments"]], list(range(6)))


if __name__ == "__main__":
    unittest.main()
