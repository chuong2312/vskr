"""scripts/eval/export_feedback_drafts.py: chỉ ghi vào data/eval/drafts, không có trường nhận dạng,
không đụng questions.jsonl."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts.eval import export_feedback_drafts as export
from vskr.access import accounts


class TestExportFeedbackDrafts(unittest.TestCase):
    def setUp(self):
        self.data_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.data_dir.cleanup)
        env = mock.patch.dict(os.environ, {"VSKR__PATHS__DATA_DIR": self.data_dir.name})
        env.start()
        self.addCleanup(env.stop)
        self.root = Path(self.data_dir.name)

    def rate(self, name, question, rating):
        user = accounts.register(name, "a-long-test-password")
        saved = accounts.save_exchange(user["user_id"], None, question, {
            "answer": "A", "found": True, "cited": True,
            "sources": [{"n": 1, "title": "Bài 1", "label": "00:10", "text": "nội dung"}]})
        accounts.set_feedback(user["user_id"], saved["turn_id"], rating)
        return user["user_id"], saved

    def test_writes_only_down_rated_drafts_without_identifiers(self):
        user_id, saved = self.rate("exp-a", "Hàm sigmoid là gì?", -1)
        self.rate("exp-b", "Câu được khen", 1)
        self.rate("exp-c", "Hàm sigmoid là gì?", -1)
        path = export.write_drafts("2026-12-05")
        self.assertEqual(path, self.root / "eval" / "drafts" / "feedback-2026-12-05.jsonl")
        raw = path.read_text(encoding="utf-8")
        lines = [json.loads(line) for line in raw.splitlines()]
        self.assertEqual(len(lines), 1)
        draft = lines[0]
        self.assertEqual((draft["question"], draft["status"], draft["source"]),
                         ("Hàm sigmoid là gì?", "draft", "feedback"))
        self.assertEqual(draft["retrieved"], [{"title": "Bài 1", "label": "00:10"}])
        for forbidden in (user_id, saved["turn_id"], saved["conversation_id"], "user_id", "conversation_id", "turn_id"):
            self.assertNotIn(forbidden, raw)
        self.assertFalse((self.root / "eval" / "questions.jsonl").exists())
        self.assertEqual(sorted(p.relative_to(self.root).as_posix() for p in self.root.rglob("*.jsonl")),
                         ["eval/drafts/feedback-2026-12-05.jsonl"])

    def test_second_export_on_the_same_day_does_not_overwrite(self):
        self.rate("exp-e", "Câu thứ nhất?", -1)
        first = export.write_drafts("2026-12-05")
        first.write_text('{"note": "chủ dự án đã sửa tay"}\n', encoding="utf-8")
        second = export.write_drafts("2026-12-05")
        self.assertEqual(second.name, "feedback-2026-12-05-2.jsonl")
        self.assertIn("đã sửa tay", first.read_text(encoding="utf-8"))
        self.assertEqual(export.write_drafts("2026-12-05").name, "feedback-2026-12-05-3.jsonl")

    def test_no_down_votes_writes_nothing(self):
        self.rate("exp-d", "Câu được khen", 1)
        self.assertIsNone(export.write_drafts("2026-12-05"))
        self.assertFalse((self.root / "eval").exists())


if __name__ == "__main__":
    unittest.main()
