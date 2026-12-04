"""scripts/eval/label_slide_changes.py và eval_slide_states.py: trang gán nhãn và phép đo P/R/F1."""
import json
import re
import unittest

from scripts.eval.eval_slide_states import (
    evaluate, format_comparison, format_report, groups_as_states, match_changes, slide_labels,
)
from scripts.eval.label_slide_changes import build_label_page, initial_labels, thumb_times, thumbnail_cmd


class TestMatchChanges(unittest.TestCase):
    def test_exact_and_tolerant_matches(self):
        result = match_changes([10.0, 40.0, 90.0], [11.0, 43.0, 200.0], tolerance=3.0)
        self.assertEqual((result["tp"], result["fp"], result["fn"]), (2, 1, 1))
        self.assertEqual(result["missed"], [90.0])
        self.assertEqual(result["extra"], [200.0])
        self.assertAlmostEqual(result["precision"], 0.667)
        self.assertAlmostEqual(result["recall"], 0.667)

    def test_each_label_matches_at_most_one_detection(self):
        result = match_changes([10.0], [9.0, 10.5], tolerance=3.0)
        self.assertEqual(result["matched"], [(10.0, 10.5)])
        self.assertEqual(result["extra"], [9.0])

    def test_closest_pairs_win(self):
        # Ghép tham lam theo thứ tự nhãn sẽ lấy 12 cho nhãn 10 rồi bỏ sót nhãn 13.
        result = match_changes([10.0, 13.0], [9.0, 12.0], tolerance=3.0)
        self.assertEqual(result["tp"], 2)

    def test_empty_inputs(self):
        self.assertEqual(match_changes([], [], 3.0)["f1"], 0.0)
        self.assertEqual(match_changes([5.0], [], 3.0)["recall"], 0.0)


class TestEvaluate(unittest.TestCase):
    def setUp(self):
        self.states = {"states": [
            {"start": 0.0, "kind": "start", "blank": False},
            {"start": 12.0, "kind": "slide", "blank": False, "change_area": 0.4, "bbox": [0, 0, 1, 1]},
            {"start": 30.0, "kind": "slide", "blank": True, "change_area": 0.9, "bbox": [0, 0, 1, 1]},
            {"start": 33.0, "kind": "partial", "blank": False, "change_area": 0.01, "bbox": [0.5, 0.5, 0.6, 0.6]},
            {"start": 700.0, "kind": "slide", "blank": False, "change_area": 0.5, "bbox": [0, 0, 1, 1]},
        ]}
        self.labels = {"video_id": "v1", "start": 0, "end": 600, "every": 2, "changes": [12, 34, 650]}

    def test_only_counts_inside_the_labelled_range_and_skips_blank(self):
        result = evaluate(self.states, self.labels)
        self.assertEqual(result["label_count"], 2)
        self.assertEqual(result["detected_count"], 2)
        self.assertEqual((result["tp"], result["fp"], result["fn"]), (2, 0, 0))

    def test_label_at_range_start_is_not_a_change(self):
        labels = dict(self.labels, changes=[0, 12, 34])
        result = evaluate(self.states, labels)
        self.assertEqual(result["label_count"], 2)
        self.assertEqual(result["fn"], 0)

    def test_blank_states_can_be_counted(self):
        result = evaluate(self.states, self.labels, count_blank=True)
        self.assertEqual(result["fp"], 1)
        self.assertEqual(result["extra_states"][0]["start"], 30.0)
        report = format_report("v1", result)
        self.assertIn("Dò thừa", report)
        self.assertIn("00:30", report)


class TestLabelPage(unittest.TestCase):
    def test_thumbnail_times_and_command(self):
        self.assertEqual(thumb_times(3, 600, 2), [600.0, 602.0, 604.0])
        cmd = thumbnail_cmd("lecture.mp4", 0, 600, 2, 320, "thumbs/t_%05d.jpg")
        self.assertLess(cmd.index("-protocol_whitelist"), cmd.index("-i"))
        self.assertLess(cmd.index("-ss"), cmd.index("-i"))
        self.assertIn("fps=1/2.0,scale=320:-2", cmd)

    def test_page_escapes_title_and_lists_every_thumbnail(self):
        items = [(0.0, "thumbs/t_00001.jpg"), (2.0, "thumbs/t_00002.jpg")]
        page = build_label_page("v1", "Bài <script>alert(1)</script>", items, 0.0, 600.0, 2.0)
        self.assertNotIn("<script>alert(1)", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertIn('src="thumbs/t_00002.jpg"', page)
        self.assertIn('data-t="2.0"', page)
        self.assertIn("Tải file nhãn", page)
        self.assertNotIn("http", page)  # trang chạy trên máy, không tải gì từ mạng
        settings = re.search(r"const SETTINGS = (\{.*?\});", page).group(1)
        self.assertEqual(json.loads(settings)["video_id"], "v1")
        self.assertEqual(json.loads(re.search(r"const PRESET = (.*?);", page).group(1)), [])

    def test_page_offers_both_kinds_and_embeds_the_preset(self):
        preset = [[2.0, None], [14.0, "partial"]]
        page = build_label_page("v1", "Bài", [(0.0, "a.jpg")], 0.0, 600.0, 2.0, preset)
        self.assertIn("slide mới", page)
        self.assertIn("thêm nội dung", page)
        self.assertIn("chưa chọn loại", page)
        self.assertIn("Nạp lại từ file nhãn", page)
        self.assertEqual(json.loads(re.search(r"const PRESET = (.*?);", page).group(1)), preset)
        self.assertIn("kinds", page)

    def test_initial_labels_from_an_old_file(self):
        old = {"start": 0, "end": 600, "changes": [0, 2, 14]}
        self.assertEqual(initial_labels(old, 0.0, 600.0), [[0.0, None], [2.0, None], [14.0, None]])
        typed = dict(old, kinds={"14": "partial", "2.0": "slide", "0": "lạ"})
        self.assertEqual(initial_labels(typed, 0.0, 600.0), [[0.0, None], [2.0, "slide"], [14.0, "partial"]])
        # Đoạn thời gian khác thì không nạp, để không đặt nhãn lên nhầm ảnh.
        self.assertEqual(initial_labels(old, 600.0, 1200.0), [])
        self.assertEqual(initial_labels(None, 0.0, 600.0), [])


class TestKindsAndMethods(unittest.TestCase):
    def setUp(self):
        self.states = {"method": "knn", "states": [
            {"start": 0.0, "kind": "start", "blank": False, "duplicate_of": None},
            {"start": 12.0, "kind": "slide", "blank": False, "duplicate_of": None},
            {"start": 34.0, "kind": "slide", "blank": False, "duplicate_of": None},
            {"start": 60.0, "kind": "slide", "blank": False, "duplicate_of": 0,
             "change_area": 0.5, "bbox": [0, 0, 1, 1]},
        ]}
        self.labels = {"start": 0, "end": 600, "changes": [12, 34, 80, 90],
                       "kinds": {"12": "slide", "34": "partial", "80": "partial"}}

    def test_recall_by_kind_and_kind_agreement(self):
        result = evaluate(self.states, self.labels)
        by_kind = result["by_kind"]
        self.assertEqual((by_kind["slide"]["found"], by_kind["slide"]["labels"]), (1, 1))
        self.assertEqual((by_kind["partial"]["found"], by_kind["partial"]["labels"]), (1, 2))
        self.assertEqual(by_kind["partial"]["missed"], [80.0])
        self.assertEqual(by_kind["untyped_labels"], 1)
        # Nhãn 34 là "thêm nội dung" nhưng bộ dò đoán "slide": 1/2 cặp đúng loại.
        self.assertEqual(by_kind["kind_agreement"], {"matched_typed": 2, "same_kind": 1, "ratio": 0.5})
        report = format_report("v1", result)
        self.assertIn("cách dò knn", report)
        self.assertIn("slide mới 1/1 · thêm nội dung 1/2 · chưa chọn loại 1", report)
        self.assertIn("Đoán đúng loại: 1/2", report)

    def test_revisits_are_counted_and_shown(self):
        result = evaluate(self.states, self.labels)
        self.assertEqual(result["revisit_count"], 1)
        self.assertIn("(quay lại trạng thái 0)", format_report("v1", result))

    def test_labels_without_kinds_keep_the_old_report(self):
        labels = {k: v for k, v in self.labels.items() if k != "kinds"}
        result = evaluate(self.states, labels)
        self.assertNotIn("by_kind", result)
        self.assertNotIn("Recall theo loại", format_report("v1", result))

    def test_comparison_table(self):
        a = evaluate(self.states, self.labels)
        table = format_comparison([("diff", a), ("knn", a)])
        self.assertEqual(len(table.splitlines()), 3)
        self.assertTrue(table.splitlines()[2].startswith("knn | 3 | 2 |"))


class TestGroupEvaluation(unittest.TestCase):
    def test_group_starts_are_scored_against_new_slide_labels_only(self):
        groups = {"method": "diff", "groups": [
            {"start": 0.0, "blank": False}, {"start": 12.0, "blank": False}, {"start": 90.0, "blank": False}]}
        labels = {"start": 0, "end": 600, "changes": [0, 12, 34, 90],
                  "kinds": {"12": "slide", "34": "partial", "90": "slide"}}
        only = slide_labels(labels)
        self.assertEqual(only["changes"], [12.0, 90.0])
        result = evaluate(groups_as_states(groups), only)
        self.assertEqual((result["tp"], result["fp"], result["fn"]), (2, 0, 0))

    def test_untyped_labels_block_group_scoring(self):
        labels = {"start": 0, "end": 600, "changes": [0, 12, 34], "kinds": {"12": "slide"}}
        self.assertIsNone(slide_labels(labels))
        # Nhãn ở giây đầu đoạn không phải lần đổi nên không cần loại.
        self.assertIsNotNone(slide_labels(dict(labels, changes=[0, 12])))


if __name__ == "__main__":
    unittest.main()
