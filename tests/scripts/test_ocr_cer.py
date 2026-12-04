"""scripts/eval/eval_ocr_cer.py: tỉ lệ ký tự sai của OCR và phần sai chỉ do dấu tiếng Việt."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from scripts.eval.eval_ocr_cer import (
    evaluate, format_report, levenshtein, match_lines, normalize, predictions_from_slide_text, score_image,
    strip_diacritics, substring_distance,
)


class TestBasics(unittest.TestCase):
    def test_levenshtein(self):
        self.assertEqual(levenshtein("", ""), 0)
        self.assertEqual(levenshtein("abc", ""), 3)
        self.assertEqual(levenshtein("kitten", "sitting"), 3)
        self.assertEqual(levenshtein("hệ", "he"), 1)

    def test_strip_diacritics_and_normalize(self):
        self.assertEqual(strip_diacritics("Hệ điều hành ĐA"), "He dieu hanh DA")
        decomposed = "hệ"  # "hệ" viết bằng dấu kết hợp
        self.assertEqual(normalize(decomposed + "   thống "), "hệ thống")

    def test_substring_distance(self):
        self.assertEqual(substring_distance("Hệ điều hành", "File Edit Hệ điều hành Help"), 0)
        self.assertEqual(substring_distance("Hệ điều hành", "File He dieu hanh"), 4)
        self.assertEqual(substring_distance("", "abc"), 0)
        self.assertEqual(substring_distance("abc", ""), 3)

    def test_lines_are_matched_one_to_one_best_first(self):
        truth = ["SELECT * FROM sinh_vien", "Hệ điều hành"]
        pred = ["File Edit View", "He dieu hanh", "SELECT * FROM sinh_vien"]
        self.assertEqual(match_lines(truth, pred), [("SELECT * FROM sinh_vien", "SELECT * FROM sinh_vien"),
                                                    ("Hệ điều hành", "He dieu hanh")])
        self.assertEqual(match_lines(["abc"], ["xyz"]), [("abc", None)])  # quá khác: không ghép


class TestScoring(unittest.TestCase):
    def test_diacritic_errors_are_separated(self):
        score = score_image(["Hệ điều hành"], ["He dieu hanh"])
        self.assertEqual((score["chars"], score["errors"], score["errors_base"]), (12, 4, 0))
        self.assertEqual((score["words"], score["words_found"], score["words_found_base"]), (3, 0, 3))

    def test_joined_rows_are_not_punished_by_the_content_measure(self):
        # OCR nối hai cột cùng hàng thành một dòng: theo dòng thì dòng thứ hai mất, theo nội dung thì không lỗi.
        score = score_image(["HKEY_CURRENT_USER", "REG_DWORD"], ["HKEY_CURRENT_USER Value REG_DWORD"])
        self.assertEqual(score["errors"], 0)
        self.assertGreater(score["line_errors"], 0)
        self.assertEqual(score["words_found"], score["words"])

    def test_unsure_and_extra_lines_do_not_count_but_missing_lines_do(self):
        score = score_image(["Tiến trình", "dòng không chắc [?]", "Luồng"],
                            ["Tiến trình", "Menu Trợ giúp"])
        self.assertEqual(score["lines"], 2)  # bỏ dòng có [?]
        self.assertEqual(score["unmatched"], 1)  # "Luồng" không có dòng OCR nào giống
        self.assertEqual(score["line_errors"], len("Luồng"))
        self.assertEqual(score["chars"], len("Tiến trình") + len("Luồng"))

    def test_evaluate_groups_and_report(self):
        truth = {"img_01.jpg": ["Hệ điều hành"], "img_02.jpg": ["CREATE DATABASE"], "img_03.jpg": []}
        pred = {"img_01.jpg": ["He dieu hanh"], "img_02.jpg": ["CREATE DATABASE"]}
        result = evaluate(truth, pred, {"img_01.jpg": "os", "img_02.jpg": "sql", "img_03.jpg": "sql"})
        self.assertEqual(result["overall"]["chars"], 12 + 15)
        self.assertEqual(result["overall"]["cer"], round(4 / 27, 4))
        self.assertEqual(result["overall"]["diacritic_share"], round(4 / 27, 4))
        self.assertEqual(result["by_group"]["sql"]["cer"], 0.0)
        self.assertEqual(result["worst"][0]["image"], "img_01.jpg")
        report = format_report("easyocr", result)
        self.assertIn("CER nội dung 0.148", report)
        self.assertEqual(result["overall"]["word_recall_no_diacritics"], 1.0)
        self.assertIn("'Hệ điều hành' → 'He dieu hanh'", report)

    def test_predictions_come_from_existing_slide_text(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        vdir = tmp / "videos" / "v1"
        vdir.mkdir(parents=True)
        (vdir / "slide_text.diff.json").write_text(json.dumps({"states": [
            {"id": 3, "lines": [{"text": "Bài 1"}, {"text": "Tiến trình"}]}, {"id": 4, "lines": []}]}), encoding="utf-8")
        mapping = [{"image": "img_01.jpg", "video_id": "v1", "state_id": 3},
                   {"image": "img_02.jpg", "video_id": "v1", "state_id": 9}]  # trạng thái không có trong file
        warnings = []
        self.assertEqual(predictions_from_slide_text(mapping, tmp, warn=warnings.append),
                         {"img_01.jpg": ["Bài 1", "Tiến trình"], "img_02.jpg": []})
        self.assertEqual(len(warnings), 1)  # trạng thái 9 không có: cảnh báo thay vì âm thầm tính sai hết
        self.assertIn("img_02.jpg", warnings[0])
        with self.assertRaisesRegex(SystemExit, "vskr slide_ocr --video v2"):
            predictions_from_slide_text([{"image": "x.jpg", "video_id": "v2", "state_id": 1}], tmp)


if __name__ == "__main__":
    unittest.main()
