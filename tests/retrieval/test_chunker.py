"""Chia transcript thành đoạn có chồng lấn, theo slide, và gộp chữ trên màn hình theo thời gian."""
import json
import unittest

from vskr.retrieval.chunker import make_chunks, make_slide_chunks


def segs(n, step=10, length=10):
    return [{"start": i * step, "end": i * step + length, "text": f"câu số {i} nói về biến"} for i in range(n)]


class TestChunker(unittest.TestCase):
    def test_window_overlap(self):
        ch = make_chunks("v", segs(12), window_s=50, overlap_s=10, min_chars=1)
        # mỗi chunk tối đa 50s, chunk sau bắt đầu sau chunk trước đúng 40s
        self.assertTrue(all(c["end"] - c["start"] <= 50 for c in ch))
        starts = [c["start"] for c in ch]
        self.assertEqual(starts[:3], [0, 40, 80])
        self.assertEqual(ch[0]["chunk_id"], "v:0000")

    def test_covers_everything_no_infinite_loop(self):
        ch = make_chunks("v", segs(50), window_s=30, overlap_s=10, min_chars=1)
        self.assertEqual(ch[0]["start"], 0)
        self.assertEqual(ch[-1]["end"], 500)
        covered = set()
        for c in ch:
            covered.update(range(int(c["start"]), int(c["end"])))
        self.assertEqual(len(covered), 500)

    def test_long_single_segment(self):
        ch = make_chunks("v", [{"start": 0, "end": 120, "text": "một đoạn rất dài " * 5}], 50, 10, 1)
        self.assertEqual(len(ch), 1)

    def test_empty_and_short_dropped(self):
        self.assertEqual(make_chunks("v", [], 50, 10), [])
        ch = make_chunks("v", [{"start": 0, "end": 2, "text": "ừ"}], 50, 10, min_chars=20)
        self.assertEqual(ch, [])

    def test_bad_overlap(self):
        with self.assertRaises(ValueError):
            make_chunks("v", segs(3), 30, 30)

    def test_extras_merged_by_time(self):
        extras = [
            {"start": 5, "end": 8, "text": "x = 10", "type": "ocr"},
            {"start": 6, "end": 9, "text": "x = 10", "type": "ocr"},
            {"start": 300, "end": 301, "text": "ngoài khoảng", "type": "ocr"},
        ]
        ch = make_chunks("v", segs(3), 50, 10, 1, extras=extras)
        self.assertIn("[Trên màn hình] x = 10", ch[0]["text"])
        self.assertEqual(ch[0]["text"].count("x = 10"), 1)
        self.assertNotIn("ngoài khoảng", ch[0]["text"])
        self.assertEqual(ch[0]["source_types"], ["speech", "ocr"])


def speech(*items):
    return [{"start": a, "end": b, "text": t} for a, b, t in items]


def slide(sid, start, blank=False, **extra):
    return {"id": sid, "start": start, "blank": blank, **extra}


class TestSlideChunks(unittest.TestCase):
    SEGMENTS = speech(
        (0, 10, "giới thiệu môn hệ điều hành"), (12, 25, "tiến trình là chương trình đang chạy"),
        (31, 45, "lệnh fork tạo tiến trình con"), (50, 65, "tiến trình con chép bộ nhớ của cha"),
        (72, 90, "lập lịch theo vòng tròn"),
    )
    SLIDES = [slide(0, 0.0), slide(1, 30.0, screen_kind="code"), slide(2, 70.0)]

    def test_one_segment_per_slide_with_slide_fields(self):
        ch = make_slide_chunks("v", self.SEGMENTS, self.SLIDES, 50, 10, 5)
        self.assertEqual([c["slide_id"] for c in ch], ["v:group:0000", "v:group:0001", "v:group:0002"])
        self.assertEqual([c["chunk_id"] for c in ch], ["v:slide:0000", "v:slide:0001", "v:slide:0002"])
        self.assertEqual([(c["slide_start"], c["slide_end"]) for c in ch], [(0.0, 30.0), (30.0, 70.0), (70.0, 90.0)])
        self.assertIn("fork", ch[1]["text"])
        self.assertIn("chép bộ nhớ", ch[1]["text"])
        self.assertEqual(ch[1]["screen_kind"], "code")
        self.assertNotIn("screen_kind", ch[0])
        for c in ch:
            self.assertEqual((c["scene_id"], c["scene_start"], c["scene_end"]),
                             (c["slide_id"], c["slide_start"], c["slide_end"]))
            self.assertEqual(c["source_types"], ["speech", "slide"])
        json.dumps(ch, allow_nan=False)  # slide cuối không được ghi mốc vô cực

    def test_blank_screen_and_lead_in_belong_to_a_slide(self):
        slides = [slide(0, 0.0, blank=True), slide(1, 10.0), slide(2, 40.0, blank=True), slide(3, 50.0)]
        segs = speech((2, 8, "lời mở đầu trước slide"), (12, 30, "nội dung slide một"),
                      (42, 48, "nói trong lúc màn hình đen"), (52, 60, "nội dung slide hai"))
        ch = make_slide_chunks("v", segs, slides, 50, 10, 5)
        self.assertEqual([c["slide_id"] for c in ch], ["v:group:0001", "v:group:0003"])
        self.assertIn("lời mở đầu", ch[0]["text"])
        self.assertIn("màn hình đen", ch[0]["text"])
        self.assertEqual((ch[0]["slide_start"], ch[0]["slide_end"]), (0.0, 50.0))

    def test_slide_with_too_little_speech_joins_the_previous_one(self):
        slides = [slide(0, 0.0), slide(1, 20.0), slide(2, 25.0), slide(3, 60.0)]
        segs = speech((0, 15, "định nghĩa tiến trình và luồng"), (21, 23, "ừ"),
                      (26, 40, "luồng dùng chung bộ nhớ"), (61, 70, "đồng bộ bằng khoá"))
        ch = make_slide_chunks("v", segs, slides, 50, 10, 10)
        self.assertEqual([c["slide_id"] for c in ch], ["v:group:0000", "v:group:0002", "v:group:0003"])
        self.assertTrue(ch[0]["text"].endswith(" ừ"))  # lời của slide quá ngắn không bị bỏ
        self.assertEqual(ch[0]["slide_end"], 25.0)

    def test_first_slide_with_too_little_speech_joins_the_next_one(self):
        segs = speech((2, 4, "à"), (11, 30, "bắt đầu bài học về bộ nhớ ảo"))
        ch = make_slide_chunks("v", segs, [slide(0, 0.0), slide(1, 10.0)], 50, 10, 10)
        self.assertEqual(len(ch), 1)
        self.assertEqual(ch[0]["slide_id"], "v:group:0001")
        self.assertEqual(ch[0]["slide_start"], 0.0)
        self.assertTrue(ch[0]["text"].startswith("à "))

    def test_long_slide_is_split_by_the_window(self):
        ch = make_slide_chunks("v", segs(13), [slide(0, 0.0)], 50, 10, 1)
        self.assertGreater(len(ch), 1)
        self.assertEqual({c["slide_id"] for c in ch}, {"v:group:0000"})
        self.assertEqual(len({c["chunk_id"] for c in ch}), len(ch))
        self.assertEqual(ch[-1]["slide_end"], 130.0)

    def test_unit_name_and_extras(self):
        extras = [{"start": 31, "end": 40, "text": "fork()", "type": "ocr"}]
        ch = make_slide_chunks("v", self.SEGMENTS, self.SLIDES, 50, 10, 5, extras=extras, unit="state")
        self.assertEqual(ch[1]["slide_id"], "v:state:0001")
        self.assertIn("[Trên màn hình] fork()", ch[1]["text"])
        self.assertEqual(ch[1]["source_types"], ["speech", "ocr", "slide"])

    def test_nothing_to_split_returns_empty(self):
        self.assertEqual(make_slide_chunks("v", self.SEGMENTS, [slide(0, 0.0, blank=True)], 50, 10, 5), [])
        self.assertEqual(make_slide_chunks("v", [], self.SLIDES, 50, 10, 5), [])


if __name__ == "__main__":
    unittest.main()
