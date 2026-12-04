"""Gộp bản dựng dần của cùng một slide theo chữ OCR (quy tắc dòng đầu/dòng cuối của Yang & Meinel)."""
import unittest

from vskr.pipeline.slide_merge import (
    chrome_lines, content_lines, group_states, is_build, line_found, merge_payload, normalize,
)

PARAMS = {"line_match": 0.8, "chrome_ratio": 0.5}


def state(i, start, kind="partial", blank=False):
    return {"id": i, "start": float(start), "end": float(start + 10), "frame_t": float(start + 2),
            "kind": kind, "blank": blank}


def lines(*texts):
    return [{"text": t, "score": 0.9, "box": None} for t in texts]


class TestLineRules(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(normalize("  Hệ   Điều\tHành "), "hệ điều hành")
        # Cùng chữ nhưng dựng dấu kiểu tổ hợp (NFD) vẫn khớp.
        self.assertEqual(normalize("Ho\u0302\u0301"), normalize("Hố"))

    def test_line_found_tolerates_ocr_errors_and_unfinished_typing(self):
        self.assertTrue(line_found("select * from users", ["select * from usres"], 0.8))
        self.assertTrue(line_found("select * fr", ["select * from users"], 0.8))
        self.assertFalse(line_found("tiến trình", ["bộ nhớ ảo"], 0.8))

    def test_short_lines_need_a_close_match_not_just_a_prefix(self):
        # "Bài" là tiền tố của mọi dòng bắt đầu bằng "Bài ..." ở slide khác: không được coi là đã tìm thấy.
        self.assertFalse(line_found("bài", ["bài toán người bán hàng"], 0.8))
        self.assertFalse(is_build(["bài"], ["bài toán người bán hàng"], PARAMS))
        # Dòng code đang gõ dở (đủ dài) vẫn khớp với dòng đã gõ xong ở khung sau.
        self.assertTrue(line_found("create table sinh", ["create table sinhvien ("], 0.8))

    def test_chrome_lines_need_enough_states(self):
        texts = [["google chrome", f"slide {i}"] for i in range(9)] + [["khác"], ["khác nữa"]]
        self.assertEqual(chrome_lines(texts, 0.5), {"google chrome"})
        # Ít hơn 10 trạng thái có chữ thì không xét: một slide dựng qua vài bước cũng chiếm quá nửa.
        self.assertEqual(chrome_lines(texts[:9], 0.5), set())

    def test_content_lines_drop_chrome_and_tiny_lines(self):
        self.assertEqual(content_lines(lines("Google Chrome", "ab", "Tiến trình"), {"google chrome"}),
                         ["tiến trình"])

    def test_is_build_uses_first_and_last_line(self):
        prev = ["bài 1: tiến trình", "định nghĩa"]
        self.assertTrue(is_build(prev, prev + ["trạng thái của tiến trình"], PARAMS))
        # Tiêu đề (dòng đầu) đổi: slide mới.
        self.assertFalse(is_build(prev, ["bài 2: luồng", "định nghĩa"], PARAMS))
        # Dòng cuối không còn: slide mới.
        self.assertFalse(is_build(prev, ["bài 1: tiến trình", "lập lịch"], PARAMS))
        # Không thêm dòng nào (con trỏ, tô sáng) vẫn cùng slide.
        self.assertTrue(is_build(prev, prev, PARAMS))
        self.assertFalse(is_build([], prev, PARAMS))


class TestGroupStates(unittest.TestCase):
    def test_bullets_appearing_one_by_one_form_one_slide(self):
        states = [state(0, 0, "start"), state(1, 10), state(2, 20), state(3, 30, "slide")]
        texts = {
            0: lines("Bài 1: Tiến trình", "Định nghĩa"),
            1: lines("Bài 1: Tiến trình", "Định nghĩa", "Trạng thái"),
            2: lines("Bài 1: Tiến trình", "Định nghĩa", "Trạng thái", "Khối PCB"),
            3: lines("Bài 2: Luồng", "Đa luồng"),
        }
        groups = group_states(states, texts, PARAMS)
        self.assertEqual([g["state_ids"] for g in groups], [[0, 1, 2], [3]])
        first = groups[0]
        self.assertEqual((first["start"], first["end"], first["rep_id"], first["frame_t"]), (0.0, 30.0, 2, 22.0))

    def test_code_typed_line_by_line_is_one_slide(self):
        states = [state(0, 0, "slide"), state(1, 10), state(2, 20)]
        texts = {
            0: lines("query.sql", "SELECT name"),
            1: lines("query.sql", "SELECT name", "FROM stu"),
            2: lines("query.sql", "SELECT name", "FROM students", "WHERE age > 18"),
        }
        self.assertEqual([g["state_ids"] for g in group_states(states, texts, PARAMS)], [[0, 1, 2]])

    def test_blank_and_textless_states_stand_alone(self):
        states = [state(0, 0, "start"), state(1, 10, "slide", blank=True), state(2, 20), state(3, 30)]
        texts = {0: lines("Bài 1", "Ý một"), 2: lines("Bài 1", "Ý một"), 3: []}
        groups = group_states(states, texts, PARAMS)
        self.assertEqual([g["state_ids"] for g in groups], [[0], [1], [2], [3]])
        self.assertEqual([g["blank"] for g in groups], [False, True, False, False])
        self.assertEqual([g["has_text"] for g in groups], [True, False, True, False])

    def test_browser_title_bar_does_not_glue_different_slides(self):
        bar = "Google Chrome - bai giang"
        # Thanh tiêu đề trình duyệt ở cuối mọi khung, tiêu đề slide giống nhau: không bỏ thanh đó thì
        # dòng đầu và dòng cuối đều "còn" và mọi slide bị dính vào nhau.
        topics = ["Tiến trình", "Luồng", "Lập lịch CPU", "Đồng bộ hoá", "Bế tắc", "Bộ nhớ chính",
                  "Phân trang", "Bộ nhớ ảo", "Hệ thống tệp", "Thiết bị vào ra", "Bảo vệ", "An ninh"]
        states = [state(i, i * 10, "slide") for i in range(12)]
        texts = {i: lines("Chương 3", topics[i], bar) for i in range(12)}
        groups = group_states(states, texts, PARAMS)
        self.assertEqual(len(groups), 12)

    def test_lines_differing_by_one_character_count_as_the_same(self):
        # Giới hạn đã biết của so gần đúng (ngưỡng 0,8): "Ví dụ 1" và "Ví dụ 2" bị coi là một dòng, nên
        # hai slide chỉ khác số thứ tự bị gộp. Cần đo trên nhãn thật trước khi đổi ngưỡng.
        states = [state(0, 0, "slide"), state(1, 10, "slide")]
        texts = {0: lines("Ví dụ về truy vấn số 1"), 1: lines("Ví dụ về truy vấn số 2")}
        self.assertEqual(len(group_states(states, texts, PARAMS)), 1)

    def test_merge_payload_summary(self):
        states_payload = {"video_id": "v1", "states": [state(0, 0, "start"), state(1, 10)]}
        text_payload = {"method": "diff", "states": [
            {"id": 0, "lines": lines("Bài 1", "Ý một")}, {"id": 1, "lines": lines("Bài 1", "Ý một", "Ý hai")}]}
        payload = merge_payload(states_payload, text_payload, PARAMS)
        self.assertEqual((payload["state_count"], payload["group_count"], payload["merged_states"]), (2, 1, 1))
        self.assertEqual(payload["method"], "diff")
        self.assertEqual(payload["merge_params"], PARAMS)


if __name__ == "__main__":
    unittest.main()
