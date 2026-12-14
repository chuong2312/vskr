"""Nhận diện câu hỏi tổng quan: bảng câu dương/âm, bỏ dấu, loại câu có chủ đề cụ thể, và bộ câu hỏi đo."""
import json
import unittest
import unittest.mock
from pathlib import Path

import numpy as np

from vskr.retrieval import question_intent
from vskr.retrieval.question_intent import OverviewRouter, fold, is_overview_question

ROOT = Path(__file__).parents[2]

POSITIVE = [
    "Tóm tắt nội dung chính theo từng phần",
    "Tóm tắt video này",
    "Ý chính của bài giảng là gì?",
    "Giải thích khái niệm quan trọng nhất",
    "tom tat noi dung bai giang",
    "TÓM TẮT BÀI GIẢNG NÀY",
    "Bài giảng nói về gì?",
    "Video này nói về gì vậy?",
    "Video này nói về những gì?",
    "Bài này học những gì?",
    "Tổng quan về video",
    "Các phần chính của bài giảng là gì?",
    "Nội dung chính của video là gì?",
    "Cho mình xin điểm chính của bài giảng",
    "Tóm tắt ngắn gọn bài giảng giúp mình",
    "Tóm lược bài giảng",
    "Tóm tắt tài liệu này",
    "Ý chính của tài liệu là gì?",
    "Tổng kết nội dung video này",
    "Chủ đề chính của video là gì?",
    "Video này về chủ đề gì?",
    "Bài giảng có những gì đã học?",
    "Điều quan trọng nhất trong bài giảng là gì?",
    "Tổng quan về bài học",
    "Tóm tắt giúp mình với",
]

NEGATIVE = [
    "Tóm tắt phần nói về B-tree",
    "Tóm tắt về thuật toán Dijkstra",
    "Ý chính của thuật toán Dijkstra là gì?",
    "Tổng quan về hệ điều hành Linux",
    "Điểm chính của chương này",
    "Khái niệm quan trọng nhất của chỉ mục là gì?",
    "Tóm tắt nội dung chính từ 0:00 đến 1:29",
    "Tóm tắt cách tạo index trong PostgreSQL",
    "Nội dung chính của hàm sigmoid",
    "Video nói gì về JOIN?",
    "Ý chính phần 2",
    "Tóm tắt phần 2",
    "Tóm tắt 10 phút đầu",
    "Tóm tắt bài giảng về B-tree",
    "Tóm tắt phần giải thích overfitting",
    "Ý chính của thuật toán Dijkstra",
    "Tóm tắt SELECT",
    "Tóm tắt tài liệu về B-tree",
    "Nội dung chính của chương 2",
    "Nội dung chính của phần 3",
    "Tóm tắt các bước cài đặt",
    "Chủ đề số3 là gì?",
    "B-tree là gì?",
    "Bài này học về B-tree như thế nào?",
    "Thầy nói gì về khoá chính?",
    "",
]


class TestIsOverviewQuestion(unittest.TestCase):
    def test_overview_questions_are_detected(self):
        for question in POSITIVE:
            with self.subTest(question=question):
                self.assertTrue(is_overview_question(question))

    def test_specific_or_ordinary_questions_are_not_detected(self):
        for question in NEGATIVE:
            with self.subTest(question=question):
                self.assertFalse(is_overview_question(question))

    def test_diacritics_do_not_matter(self):
        self.assertEqual(fold("Tóm tắt Đồ án"), "tom tat do an")
        self.assertTrue(is_overview_question("tom tat video nay"))
        self.assertTrue(is_overview_question("Tóm tắt video này"))

    def test_no_tracked_eval_question_is_an_overview_question(self):
        lines = (ROOT / "data/eval/questions.jsonl").read_text(encoding="utf-8").splitlines()
        questions = [json.loads(line)["question"] for line in lines if line.strip()]
        self.assertGreater(len(questions), 20)
        self.assertEqual([q for q in questions if is_overview_question(q)], [])


class FakeEmbedder:
    """Nhúng giả cố định: câu mẫu tổng quan (hoặc câu chứa 'giong tong quan') về trục 0, câu mẫu cụ thể về trục 1,
    câu chứa 'gan tong quan' nghiêng 0,8 về trục 0, còn lại trục 2."""

    def __init__(self):
        self.overview = {fold(t) for t in question_intent.OVERVIEW_EXAMPLES}
        self.specific = {fold(t) for t in question_intent.SPECIFIC_EXAMPLES}

    def encode_query(self, text):
        folded = fold(text)
        if folded in self.overview or "giong tong quan" in folded:
            return np.array([1.0, 0.0, 0.0], dtype=np.float32)
        if folded in self.specific:
            return np.array([0.0, 1.0, 0.0], dtype=np.float32)
        if "gan tong quan" in folded:
            return np.array([0.8, 0.0, 0.6], dtype=np.float32)
        return np.array([0.0, 0.0, 1.0], dtype=np.float32)


class TestOverviewRouter(unittest.TestCase):
    def _router(self, threshold=0.9, margin=0.05):
        return OverviewRouter(FakeEmbedder(), threshold, margin)

    def test_question_close_to_overview_examples_is_detected(self):
        self.assertTrue(self._router().is_overview("câu giống tổng quan"))

    def test_question_far_from_examples_is_not_detected(self):
        self.assertFalse(self._router().is_overview("câu hỏi lạ hoàn toàn"))

    def test_threshold_comparison_decides(self):
        router = self._router(threshold=0.9)
        # "gan tong quan": cosine 0.8 với câu mẫu tổng quan; dưới ngưỡng 0,9 thì không phải, ngưỡng 0,7 thì phải.
        self.assertFalse(router.is_overview("gan tong quan"))
        router.threshold = 0.7
        self.assertTrue(router.is_overview("gan tong quan"))

    def test_margin_over_specific_examples_decides(self):
        router = self._router(threshold=0.5, margin=0.05)
        with unittest.mock.patch.object(router, "scores", return_value=(0.9, 0.88)):
            self.assertFalse(router.is_overview("x"))
        with unittest.mock.patch.object(router, "scores", return_value=(0.9, 0.5)):
            self.assertTrue(router.is_overview("x"))

    def test_examples_are_encoded_once_with_folded_variants(self):
        calls = []

        class Counting(FakeEmbedder):
            def encode_query(self, text):
                calls.append(text)
                return super().encode_query(text)

        router = OverviewRouter(Counting(), 0.9, 0.05)
        encoded = len(calls)
        self.assertGreaterEqual(encoded, len(question_intent.OVERVIEW_EXAMPLES) + len(question_intent.SPECIFIC_EXAMPLES))
        router.is_overview("một câu hỏi")
        router.is_overview("một câu hỏi khác")
        self.assertEqual(len(calls), encoded + 2)  # mỗi câu hỏi chỉ nhúng một lần, câu mẫu không nhúng lại


if __name__ == "__main__":
    unittest.main()
