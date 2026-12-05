"""scripts/eval/blind_time_ranges.py: ẩn chế độ, nhãn A/B có hạt giống, kèm chữ gốc của khoảng, không ghi đè."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts.eval import blind_time_ranges as script
from vskr.util import write_json

QUESTIONS = [
    {"id": f"q{i}", "video_id": "v1", "question": f"câu {i}?", "reference_notes": [f"ý {i}"]} for i in range(12)
]
CHUNKS = [
    {"chunk_id": "v1:0", "video_id": "v1", "start": 0.0, "end": 50.0, "text": "đoạn ngoài khoảng"},
    {"chunk_id": "v1:2", "video_id": "v1", "start": 100.0, "end": 150.0, "text": "đoạn hai"},
    {"chunk_id": "v1:1", "video_id": "v1", "start": 60.0, "end": 110.0, "text": "đoạn một"},
    {"chunk_id": "v2:1", "video_id": "v2", "start": 60.0, "end": 110.0, "text": "video khác"},
]


TAGS = {"sample": "một", "map_reduce": "hai"}   # nội dung câu trả lời không được lộ tên chế độ


def result_rows():
    rows = []
    for q in QUESTIONS:
        for mode in ("sample", "map_reduce"):
            prefix = "Tóm tắt tự động: " if mode == "map_reduce" else ""
            rows.append({**q, "mode": mode, "answer": f"{prefix}trả lời {TAGS[mode]} {q['id']}",
                         "time_window": {"start": 55.0, "end": 120.0}, "timing": {"windows": 3, "calls": 4},
                         "sources": [{"n": 1, "text": "Tóm tắt tự động: x"}], "seconds": 9.0})
    return rows


class TestBlindTimeRanges(unittest.TestCase):
    def test_answers_are_labelled_without_mode_timing_or_sources(self):
        rows, key = script.build(result_rows(), QUESTIONS, CHUNKS, seed=0)
        self.assertEqual(len(rows), len(QUESTIONS))
        for row in rows:
            self.assertEqual(set(row), {"id", "question", "reference_notes", "time_window", "source_chunks", "answers"})
            self.assertEqual(set(row["answers"]), {"A", "B"})
            blob = json.dumps(row, ensure_ascii=False)
            for forbidden in ("map_reduce", "sample", "Tóm tắt tự động", "timing", "windows"):
                self.assertNotIn(forbidden, blob)
        first = rows[0]
        self.assertEqual(first["reference_notes"], ["ý 0"])
        # Khoá khớp: nhãn trỏ đúng câu trả lời của chế độ đó.
        for row in rows:
            for label, mode in key[row["id"]].items():
                self.assertEqual(row["answers"][label], f"trả lời {TAGS[mode]} {row['id']}")

    def test_citation_numbers_are_removed_because_they_reveal_the_mode(self):
        self.assertEqual(script.clean_answer("Mở đầu [1]. Sau đó viết truy vấn [7], [Nguồn 2, 12]."),
                         "Mở đầu. Sau đó viết truy vấn,.")
        self.assertEqual(script.clean_answer("Tóm tắt tự động: Giảng về chỉ mục [3]"), "Giảng về chỉ mục")

    def test_source_chunks_are_the_original_text_of_the_range_in_time_order(self):
        rows, _ = script.build(result_rows(), QUESTIONS, CHUNKS)
        self.assertEqual([c["text"] for c in rows[0]["source_chunks"]], ["đoạn một", "đoạn hai"])

    def test_labels_are_seeded_and_mix_both_orders(self):
        _, key_a = script.build(result_rows(), QUESTIONS, CHUNKS, seed=5)
        _, key_b = script.build(result_rows(), QUESTIONS, CHUNKS, seed=5)
        self.assertEqual(key_a, key_b)
        self.assertEqual({k["A"] for k in key_a.values()}, {"sample", "map_reduce"})

    def test_reads_results_written_once_at_the_end_by_the_old_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = Path(tmp) / "old.jsonl"
            old.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in result_rows()) + "\n", encoding="utf-8")
            self.assertEqual(len(script.read_jsonl(old)), 2 * len(QUESTIONS))

    def test_incomplete_pair_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "thiếu"):
            script.build(result_rows()[:-1], QUESTIONS, CHUNKS)

    def test_main_writes_both_files_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            write_json(tmp / "index" / "chunks.json", CHUNKS)
            results, questions = tmp / "r.jsonl", tmp / "q.jsonl"
            results.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in result_rows()), encoding="utf-8")
            questions.write_text("\n".join(json.dumps(q, ensure_ascii=False) for q in QUESTIONS), encoding="utf-8")
            out, key_out = tmp / "blind.jsonl", tmp / "key.json"
            argv = ["--results", str(results), "--questions", str(questions), "--out", str(out),
                    "--key-out", str(key_out)]
            with mock.patch.dict(os.environ, {"VSKR__PATHS__DATA_DIR": str(tmp)}):
                script.main(argv)
                self.assertEqual(len(out.read_text(encoding="utf-8").splitlines()), len(QUESTIONS))
                self.assertEqual(set(json.loads(key_out.read_text(encoding="utf-8"))["q0"]), {"A", "B"})
                before = out.read_text(encoding="utf-8")
                with self.assertRaises(SystemExit):
                    script.main(argv)
                self.assertEqual(out.read_text(encoding="utf-8"), before)
                key_out.unlink()
                with self.assertRaises(SystemExit):   # --out còn tồn tại thì không ghi khoá mới
                    script.main(argv)
                self.assertFalse(key_out.exists())


if __name__ == "__main__":
    unittest.main()
