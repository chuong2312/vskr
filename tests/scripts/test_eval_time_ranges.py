"""scripts/eval/eval_time_ranges.py: chạy hai chế độ xen kẽ có hạt giống, không ghi đè, LLM giả."""
import json
import tempfile
import unittest
from pathlib import Path

from scripts.eval import eval_time_ranges as script


class FakeService:
    """Service giả: ghi lại chế độ khoảng tại mỗi lần ask."""

    def __init__(self):
        self.cfg = {"retrieval": {"time_range_mode": "sample", "time_summary_cache_size": 4, "time_map_model": "mm"},
                    "llm": {"model": "m", "num_ctx": 4096}}
        self.calls = []

    def ask(self, question, admin=False, time_video_id=None, time_from=None, time_to=None):
        mode = self.cfg["retrieval"]["time_range_mode"]
        self.calls.append((question, mode, time_video_id, time_from, time_to, admin))
        return {"answer": f"{mode}: {question}", "found": True, "time_window": {"start": 1.0, "end": 2.0},
                "sources": [{"n": 1, "start": 1.0, "end": 2.0, "text": "t", "cited": True}],
                "timing": {"retrieve_s": 0.0, "llm_s": 0.1}}


QUESTIONS = [
    {"id": "q1", "video_id": "v1", "question": "Tại 05:00: đến đoạn 10:00 làm gì", "reference_notes": ["ý một"]},
    {"id": "q2", "video_id": "v2", "question": "đoạn này làm gì", "time_from": 60, "time_to": 120},
    {"id": "q3", "video_id": "v1", "question": "từ 1:00 đến 2:00 giảng gì"},
]


class TestEvalTimeRanges(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.out = self.dir / "out.jsonl"

    def _questions_file(self, rows=QUESTIONS):
        path = self.dir / "q.jsonl"
        path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
        return path

    def test_every_question_runs_in_both_modes_and_keeps_extra_fields(self):
        service = FakeService()
        rows = script.run(service, QUESTIONS, self.out, seed=1, log=lambda *_: None)
        self.assertEqual(len(rows), 6)
        for q in QUESTIONS:
            self.assertEqual({r["mode"] for r in rows if r["id"] == q["id"]}, {"sample", "map_reduce"})
        first = next(r for r in rows if r["id"] == "q1")
        self.assertEqual(first["reference_notes"], ["ý một"])
        self.assertEqual((first["model"], first["map_model"], first["num_ctx"]), ("m", "mm", 4096))
        self.assertIn("timing", first)
        self.assertEqual(service.cfg["retrieval"]["time_range_mode"], "sample")  # trả lại cấu hình
        written = [json.loads(line) for line in self.out.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(written), 6)

    def test_time_fields_and_video_reach_the_service(self):
        service = FakeService()
        script.run(service, QUESTIONS, self.out, log=lambda *_: None)
        call = next(c for c in service.calls if c[0] == "đoạn này làm gì")
        self.assertEqual(call[2:], ("v2", 60, 120, True))

    def test_order_is_shuffled_with_a_fixed_seed(self):
        def orders(seed, name):
            service = FakeService()
            script.run(service, QUESTIONS, self.dir / name, seed=seed, log=lambda *_: None)
            return [c[1] for c in service.calls]

        self.assertEqual(orders(3, "a.jsonl"), orders(3, "b.jsonl"))
        many = [dict(QUESTIONS[0], id=f"q{i}") for i in range(20)]
        service = FakeService()
        script.run(service, many, self.dir / "c.jsonl", seed=0, log=lambda *_: None)
        firsts = {service.calls[i][1] for i in range(0, 40, 2)}
        self.assertEqual(firsts, {"sample", "map_reduce"})   # không luôn cùng một chế độ chạy trước

    def test_existing_output_is_never_overwritten(self):
        self.out.write_text("cũ", encoding="utf-8")
        with self.assertRaises(FileExistsError):
            script.run(FakeService(), QUESTIONS, self.out, log=lambda *_: None)
        self.assertEqual(self.out.read_text(encoding="utf-8"), "cũ")
        with self.assertRaises(SystemExit):
            script.main(["--questions", str(self._questions_file()), "--out", str(self.out)])

    def test_rows_are_written_as_soon_as_they_finish_so_a_crash_keeps_them(self):
        class Crashing(FakeService):
            def ask(self, question, **kwargs):
                if len(self.calls) == 3:
                    raise RuntimeError("Ollama lỗi")
                return super().ask(question, **kwargs)

        with self.assertRaises(RuntimeError):
            script.run(Crashing(), QUESTIONS, self.out, log=lambda *_: None)
        lines = self.out.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 3)
        self.assertEqual(json.loads(lines[0])["id"], "q1")

    def test_questions_are_validated(self):
        path = self.dir / "bad.jsonl"
        path.write_text(json.dumps({"id": "x", "question": "hỏi"}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "video_id"):
            script.load_questions(path)
        self.assertEqual(len(script.load_questions(self._questions_file())), 3)


if __name__ == "__main__":
    unittest.main()
