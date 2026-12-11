import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from scripts.eval import calibrate_retrieval_threshold as calibrate_mod
from scripts.eval.calibrate_retrieval_threshold import (
    calibrate_thresholds,
    percentile,
    validate_unanswerable,
)
from scripts.eval.summarize_answer_eval import (
    summarize_reviews,
    validate_ground_truth,
    validate_reviews,
)


class _FakeEmbedder:
    """Embedder giả lập ánh xạ từng câu hỏi sang vector cố định trong unit test."""

    def __init__(self, vectors_by_query):
        self._vectors = vectors_by_query
        self.closed = False

    def encode_query(self, text):
        return np.asarray(self._vectors[text], dtype=np.float32)

    def close(self):
        self.closed = True


def _fake_index():
    """Tạo chỉ mục giả gồm 2 đoạn video trực giao để kiểm soát chính xác điểm cosine."""
    return SimpleNamespace(
        chunks=[
            {"video_id": "v1", "start": 0.0, "end": 10.0, "text": "chunk 1"},
            {"video_id": "v1", "start": 10.0, "end": 20.0, "text": "chunk 2"},
        ],
        vectors=np.asarray([[1.0, 0.0], [0.0, 1.0]], dtype=np.float32),
    )


class TestAnswerEvaluation(unittest.TestCase):
    def test_retrieval_threshold_candidate_uses_interpolated_percentile(self):
        self.assertEqual(percentile([0.0, 1.0], 0.05), 0.05)

    def test_retrieval_threshold_candidate_rejects_empty_scores(self):
        with self.assertRaisesRegex(ValueError, "At least one score"):
            percentile([], 0.05)

    def test_calibrate_without_unanswerable_keeps_exact_legacy_schema(self):
        questions = [
            {"id": "q1", "question": "Q1", "relevant": [{"video_id": "v1", "start": 1.0, "end": 5.0}]},
            {"id": "q2", "question": "Q2", "relevant": [{"video_id": "v1", "start": 12.0, "end": 15.0}]},
        ]
        embedder = _FakeEmbedder({"Q1": [0.8, 0.2], "Q2": [0.1, 0.9]})
        report = calibrate_thresholds(questions, _fake_index(), embedder)

        self.assertEqual(
            set(report.keys()),
            {
                "question_count",
                "positive_reference_score_quantiles",
                "top_corpus_score_quantiles",
                "recall_oriented_candidate_min_vector_score",
                "warning",
            },
        )
        self.assertEqual(report["question_count"], 2)
        self.assertAlmostEqual(report["recall_oriented_candidate_min_vector_score"], 0.805, places=6)
        self.assertIn("no verified unanswerable queries", report["warning"])

    def test_calibrate_cli_without_and_with_unanswerable(self):
        questions = [
            {"id": "q1", "question": "Q1", "relevant": [{"video_id": "v1", "start": 1.0, "end": 5.0}]},
            {"id": "q2", "question": "Q2", "relevant": [{"video_id": "v1", "start": 12.0, "end": 15.0}]},
        ]
        unanswerable = [
            {"id": "u1", "question": "U1"},
            {"id": "u2", "question": "U2"},
        ]
        vectors = {
            "Q1": [0.85, 0.1],
            "Q2": [0.2, 0.90],
            "U1": [0.40, 0.30],
            "U2": [0.35, 0.45],
        }
        with tempfile.TemporaryDirectory() as tmpdir:
            q_path = Path(tmpdir) / "questions.jsonl"
            u_path = Path(tmpdir) / "unanswerable.jsonl"
            q_path.write_text("\n".join(json.dumps(x) for x in questions), encoding="utf-8")
            u_path.write_text("\n".join(json.dumps(x) for x in unanswerable), encoding="utf-8")

            fake_embedder_1 = _FakeEmbedder(vectors)
            buf_1 = io.StringIO()
            with (
                patch.object(calibrate_mod, "load_config", return_value={"embedding": {}}),
                patch.object(calibrate_mod, "load", return_value=_fake_index()),
                patch.object(calibrate_mod, "Embedder", return_value=fake_embedder_1),
                patch.object(sys, "argv", ["calibrate_retrieval_threshold.py", "--questions", str(q_path)]),
                redirect_stdout(buf_1),
            ):
                calibrate_mod.main()
            self.assertTrue(fake_embedder_1.closed)
            legacy_out = json.loads(buf_1.getvalue())
            self.assertNotIn("unanswerable_count", legacy_out)

            fake_embedder_2 = _FakeEmbedder(vectors)
            buf_2 = io.StringIO()
            with (
                patch.object(calibrate_mod, "load_config", return_value={"embedding": {}}),
                patch.object(calibrate_mod, "load", return_value=_fake_index()),
                patch.object(calibrate_mod, "Embedder", return_value=fake_embedder_2),
                patch.object(
                    sys,
                    "argv",
                    [
                        "calibrate_retrieval_threshold.py",
                        "--questions",
                        str(q_path),
                        "--unanswerable",
                        str(u_path),
                    ],
                ),
                redirect_stdout(buf_2),
            ):
                calibrate_mod.main()
            self.assertTrue(fake_embedder_2.closed)
            with_unans = json.loads(buf_2.getvalue())

        self.assertEqual(with_unans["unanswerable_count"], 2)
        self.assertAlmostEqual(with_unans["unanswerable_top_score_quantiles"]["max"], 0.45, places=6)
        self.assertAlmostEqual(with_unans["candidate_evaluation"]["tpr_relevant"], 0.5, places=6)
        self.assertAlmostEqual(with_unans["candidate_evaluation"]["tpr_top1"], 0.5, places=6)
        self.assertAlmostEqual(with_unans["candidate_evaluation"]["fpr_unanswerable"], 0.0, places=6)
        self.assertAlmostEqual(with_unans["youden_j_optimal"]["youden_j"], 1.0, places=6)
        self.assertAlmostEqual(with_unans["low_fpr_candidate"]["fpr_unanswerable"], 0.0, places=6)

    def test_calibrate_overlapping_distributions_reports_warning_and_null_low_fpr(self):
        questions = [
            {"id": "q1", "question": "Q1", "relevant": [{"video_id": "v1", "start": 1.0, "end": 5.0}]},
            {"id": "q2", "question": "Q2", "relevant": [{"video_id": "v1", "start": 12.0, "end": 15.0}]},
        ]
        # Hai câu không đáp án có điểm >= mọi câu có đáp án -> không ngưỡng quan sát nào đạt FPR <= 0.10.
        unanswerable = [
            {"id": "u1", "question": "U1"},
            {"id": "u2", "question": "U2"},
        ]
        embedder = _FakeEmbedder({
            "Q1": [0.70, 0.90],  # relevant chunk 0 có điểm 0.70, top1 = 0.90
            "Q2": [0.10, 0.75],  # relevant chunk 1 có điểm 0.75, top1 = 0.75
            "U1": [0.95, 0.20],  # top1 = 0.95 >= mọi câu có đáp án
            "U2": [0.90, 0.10],  # top1 = 0.90 >= mọi câu có đáp án
        })
        report = calibrate_thresholds(questions, _fake_index(), embedder, unanswerable=unanswerable)

        self.assertAlmostEqual(report["candidate_evaluation"]["fpr_unanswerable"], 1.0, places=6)
        self.assertAlmostEqual(report["candidate_evaluation"]["tpr_relevant"], 0.5, places=6)
        self.assertAlmostEqual(report["candidate_evaluation"]["tpr_top1"], 1.0, places=6)
        self.assertIsNone(report["low_fpr_candidate"])
        self.assertIn("chồng lấn mạnh", report["warning"])

    def test_youden_j_optimizes_tpr_top1_matching_actual_vector_gate(self):
        questions = [
            {"id": "q1", "question": "Q1", "relevant": [{"video_id": "v1", "start": 1.0, "end": 5.0}]},
            {"id": "q2", "question": "Q2", "relevant": [{"video_id": "v1", "start": 12.0, "end": 15.0}]},
        ]
        unanswerable = [
            {"id": "u1", "question": "U1"},
            {"id": "u2", "question": "U2"},
        ]
        embedder = _FakeEmbedder({
            "Q1": [0.60, 0.90],  # relevant = 0.60, nhưng cổng top-1 nhìn thấy 0.90
            "Q2": [0.10, 0.75],  # relevant = 0.75, top-1 = 0.75
            "U1": [0.72, 0.20],  # top-1 = 0.72
            "U2": [0.65, 0.10],  # top-1 = 0.65
        })
        report = calibrate_thresholds(questions, _fake_index(), embedder, unanswerable=unanswerable)
        opt = report["youden_j_optimal"]
        self.assertAlmostEqual(opt["threshold"], 0.75, places=6)
        self.assertAlmostEqual(opt["tpr_top1"], 1.0, places=6)
        self.assertAlmostEqual(opt["tpr_relevant"], 0.5, places=6)
        self.assertAlmostEqual(opt["fpr_unanswerable"], 0.0, places=6)
        self.assertAlmostEqual(opt["youden_j"], 1.0, places=6)
        self.assertAlmostEqual(opt["youden_j_relevant"], 0.5, places=6)

    def test_validate_unanswerable_rejects_invalid_records(self):
        with self.assertRaisesRegex(ValueError, "không chứa bản ghi"):
            validate_unanswerable([])
        with self.assertRaisesRegex(ValueError, "thiếu trường id"):
            validate_unanswerable([{"id": "", "question": "Hỏi gì đó?"}])
        with self.assertRaisesRegex(ValueError, "không được để trống"):
            validate_unanswerable([{"id": "u1", "question": "  "}])
        with self.assertRaisesRegex(ValueError, "Trùng mã"):
            validate_unanswerable([
                {"id": "u1", "question": "Câu 1"},
                {"id": "u1", "question": "Câu 2"},
            ])

    def test_summary_uses_human_judgments_without_claiming_automatic_scoring(self):
        reviews = [
            {"id": "q1", "answer_correct": True, "grounded": True, "citation_correct": True},
            {"id": "q2", "answer_correct": False, "grounded": True, "citation_correct": False},
        ]

        self.assertEqual(summarize_reviews(reviews), {
            "records": 2,
            "answer_correct_rate": 0.5,
            "grounded_rate": 1.0,
            "citation_correct_rate": 0.5,
        })

    def test_reviews_must_cover_exactly_the_ground_truth_ids(self):
        with self.assertRaisesRegex(ValueError, "missing"):
            validate_reviews(
                [{"id": "q1", "answer_correct": True, "grounded": True, "citation_correct": True}],
                ["q1", "q2"],
            )

    def test_ground_truth_requires_a_valid_source_reference(self):
        record = {
            "id": "q1",
            "question": "Question",
            "expected_answer": "Expected answer",
            "relevant": [{"video_id": "video-a", "start": 2, "end": 4}],
        }
        self.assertEqual(validate_ground_truth([record]), ["q1"])

        record["relevant"] = [{"video_id": "video-a", "document_id": "doc-a"}]
        with self.assertRaisesRegex(ValueError, "video_id or document_id"):
            validate_ground_truth([record])

    def test_review_boolean_fields_reject_ambiguous_values(self):
        with self.assertRaisesRegex(ValueError, "boolean"):
            validate_reviews(
                [{"id": "q1", "answer_correct": "yes", "grounded": True, "citation_correct": True}],
                ["q1"],
            )


if __name__ == "__main__":
    unittest.main()
