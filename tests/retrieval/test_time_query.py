"""Đọc mốc thời gian trong câu hỏi và liệt kê khoảng màn hình code."""
import shutil
import tempfile
import unittest
from pathlib import Path

from vskr.config import load_config, video_dir
from vskr.retrieval.time_query import code_screen_ranges, format_ranges, parse_time_query
from vskr.util import write_json


class TestParseTimeQuery(unittest.TestCase):
    def test_range_with_colon_after_first_mark_from_the_real_question(self):
        got = parse_time_query("Tại 36:59: đến đoạn 1:04:48 là đang làm gì")
        self.assertEqual((got.start, got.end), (2219.0, 3888.0))
        self.assertEqual(got.rest, "là đang làm gì")

    def test_single_marks_in_each_format(self):
        cases = {
            "Tại 38:50: câu lệnh này làm gì?": 2330.0,
            "lúc 1:04:48 thầy nói gì": 3888.0,
            "phút 37 có gì": 2220.0,
            "ở phút thứ 37 giây 20 làm gì": 2240.0,
            "37 phút 20 giây thầy làm gì": 2240.0,
        }
        for question, seconds in cases.items():
            with self.subTest(question=question):
                got = parse_time_query(question)
                self.assertEqual((got.start, got.end), (seconds, None))

    def test_range_connectors(self):
        for question in ("từ 36:59 đến 1:04:48 làm gì", "36:59 - 1:04:48 làm gì", "36:59 – đoạn 1:04:48 làm gì",
                         "từ phút 37 tới phút 40 làm gì"):
            with self.subTest(question=question):
                got = parse_time_query(question)
                self.assertIsNotNone(got.end)
                self.assertEqual(got.rest, "làm gì")

    def test_short_minute_range_after_phut(self):
        cases = {
            "từ phút 5 đến 10 nói gì": (300.0, 600.0, "nói gì"),
            "phút 37 - 40 làm gì?": (2220.0, 2400.0, "làm gì?"),
            "phút 40 tới 37 phút làm gì": (2220.0, 2400.0, "làm gì"),
        }
        for question, (start, end, rest) in cases.items():
            with self.subTest(question=question):
                got = parse_time_query(question)
                self.assertEqual((got.start, got.end, got.rest), (start, end, rest))
        # Số sau từ nối là giây, phần trăm hoặc dính chữ thì không thành khoảng phút.
        for question in ("phút 5 đến 30 giây", "phút 5 đến 10%", "phút 5 đến 10s"):
            with self.subTest(question=question):
                self.assertIsNone(parse_time_query(question).end)

    def test_fraction_of_a_second_is_dropped(self):
        got = parse_time_query("Tại 1:23:45.5: đây là gì")
        self.assertEqual((got.start, got.end, got.rest), (5025.0, None, "đây là gì"))

    def test_reversed_range_is_swapped(self):
        got = parse_time_query("từ 1:04:48 đến 36:59 làm gì")
        self.assertEqual((got.start, got.end), (2219.0, 3888.0))

    def test_text_that_is_not_a_time_mark(self):
        for question in ("1:1 mapping là gì", "tỉ lệ 3:4 là sao", "mất 5 phút để chạy", "12:75 là gì",
                         "so sánh 10:00 và 20:00", "không có mốc nào cả", "địa chỉ 12:34:56:78"):
            with self.subTest(question=question):
                self.assertIsNone(parse_time_query(question))

    def test_known_false_positive_is_a_two_digit_ratio(self):
        # Ghi lại rủi ro đã biết (xem docstring module): "16:09" bị đọc là mốc 16 phút 9 giây.
        self.assertEqual(parse_time_query("khung hình tỉ lệ 16:09 là gì").start, 969.0)

    def test_rest_falls_back_to_the_question_when_nothing_is_left(self):
        self.assertEqual(parse_time_query("38:50").rest, "38:50")


class TestCodeScreenRanges(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.cfg = load_config()
        self.cfg["paths"]["data_dir"] = str(self.tmp)
        self.cfg["chunk"]["code_text_method"] = "diff"
        self.vdir = video_dir(self.cfg, "v")

    def test_ranges_are_clipped_merged_and_skip_rows_without_text(self):
        write_json(self.vdir / "code_text.diff.json", {"rows": [
            {"start": 100, "end": 200, "text": "a"},
            {"start": 2322, "end": 2350, "text": "select 1"},
            {"start": 2350, "end": 2400, "text": "select 2"},
            {"start": 2500, "end": 2600, "text": ""},
            {"start": 3800, "end": 4000, "text": "x"},
        ]})
        got = code_screen_ranges(self.cfg, "v", 2219, 3888, 10)
        self.assertEqual(got, [(2322, 2400), (3800, 3888)])
        self.assertEqual(format_ranges(got), "38:42–40:00, 1:03:20–1:04:48")
        self.assertEqual(code_screen_ranges(self.cfg, "v", 2219, 3888, 2), [(2322, 2400), (3800, 3888)])
        self.assertEqual(len(code_screen_ranges(self.cfg, "v", 2219, 3888, 1)), 1)

    def test_many_ranges_are_spread_not_just_the_first_ones(self):
        write_json(self.vdir / "code_text.diff.json", {"rows": [
            {"start": 100 * i, "end": 100 * i + 50, "text": "x"} for i in range(20)]})
        got = code_screen_ranges(self.cfg, "v", 0, 2000, 4)
        self.assertEqual([a for a, _ in got][0], 0)
        self.assertEqual([a for a, _ in got][-1], 1900)
        self.assertEqual(len(got), 4)

    def test_falls_back_to_slide_kinds_and_groups(self):
        write_json(self.vdir / "slide_kinds.diff.json", {"groups": [
            {"group_id": 0, "label": "slide"}, {"group_id": 1, "label": "code"}]})
        write_json(self.vdir / "slide_groups.diff.json", {"groups": [
            {"id": 0, "start": 0, "end": 50}, {"id": 1, "start": 50, "end": 90}]})
        self.assertEqual(code_screen_ranges(self.cfg, "v", 0, 100, 10), [(50, 90)])

    def test_no_data_means_no_ranges(self):
        self.assertEqual(code_screen_ranges(self.cfg, "v", 0, 100, 10), [])


if __name__ == "__main__":
    unittest.main()
