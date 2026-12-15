"""Script đo nhận diện câu tổng quan: đọc file nhãn và tính recall/báo nhầm theo nhãn và phạm vi."""
import json
import tempfile
import unittest
from pathlib import Path

from scripts.eval.eval_overview_route import load_rows, summarize


class TestEvalOverviewRoute(unittest.TestCase):
    def test_load_rows_fills_defaults_and_rejects_missing_question(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "q.jsonl"
            path.write_text(json.dumps({"question": "a"}) + "\n\n" + json.dumps({"question": "b", "scope": "library",
                                                                                 "category": "overview"}) + "\n",
                            encoding="utf-8")
            rows = load_rows(path)
            self.assertEqual((rows[0]["scope"], rows[0]["category"]), ("video", "control"))
            self.assertEqual((rows[1]["scope"], rows[1]["category"]), ("library", "overview"))
            path.write_text(json.dumps({"id": "x"}) + "\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_rows(path)

    def test_label_field_maps_to_category_and_explicit_category_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "q.jsonl"
            rows = [{"question": "a", "label": "overview"}, {"question": "b", "label": "specific"},
                    {"question": "c", "label": "overview", "category": "control"}]
            path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
            self.assertEqual([r["category"] for r in load_rows(path)], ["overview", "control", "control"])

    def test_summarize_counts_per_category_and_scope(self):
        results = [
            {"category": "overview", "scope": "video", "detected": True},
            {"category": "overview", "scope": "video", "detected": False},
            {"category": "overview", "scope": "library", "detected": True},
            {"category": "control", "scope": "video", "detected": False},
            {"category": "control", "scope": "video", "detected": True},
        ]
        self.assertEqual(summarize(results), {("overview", "video"): (2, 1), ("overview", "library"): (1, 1),
                                              ("control", "video"): (2, 1)})


if __name__ == "__main__":
    unittest.main()
