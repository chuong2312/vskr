import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np
import yaml

from vskr.retrieval.reranker import Reranker
from vskr.retrieval.retriever import Retriever

ROOT = Path(__file__).parents[2]
CHUNKS = [
    {"chunk_id": "c0", "video_id": "a", "text": "không liên quan"},
    {"chunk_id": "c1", "video_id": "a", "text": "đoạn khá giống"},
    {"chunk_id": "c2", "video_id": "b", "text": "đáp án thật"},
    {"chunk_id": "c3", "video_id": "a", "text": "đoạn cuối"},
]


class FakeEmbedder:
    def encode_query(self, text):
        return np.array([1.0, 0.0], dtype=np.float32)


class FakeModel:
    """Chấm điểm theo bảng cố định, không nạp model thật."""
    def __init__(self, table, fail=False):
        self.table, self.fail, self.calls = table, fail, []

    def predict(self, pairs, show_progress_bar=False):
        self.calls.append([text for _, text in pairs])
        if self.fail:
            raise RuntimeError("model hỏng")
        return [self.table.get(text, 0.0) for _, text in pairs]


def make_retriever(enabled, model, candidates=4):
    # Vector xếp c0 > c1 > c2 > c3 theo điểm giảm dần.
    vectors = np.array([[0.9, 0], [0.8, 0], [0.7, 0], [0.6, 0]], dtype=np.float32)
    rcfg = {"mode": "vector", "top_k": 2, "candidate_k": 4,
            "rerank": {"enabled": enabled, "model": "m", "revision": "r", "candidates": candidates,
                       "max_length": 512}}
    retriever = Retriever(SimpleNamespace(vectors=vectors, chunks=CHUNKS), FakeEmbedder(), rcfg)
    reranker = Reranker(rcfg["rerank"])
    reranker._model = model
    retriever._reranker = reranker
    return retriever


class TestRerank(unittest.TestCase):
    def test_rerank_reorders_candidates(self):
        model = FakeModel({"đáp án thật": 5.0, "đoạn khá giống": 1.0})
        hits = make_retriever(True, model).search("hỏi gì đó")
        self.assertEqual([h["chunk"]["chunk_id"] for h in hits], ["c2", "c1"])
        self.assertEqual(len(model.calls[0]), 4)

    def test_disabled_keeps_original_order_and_skips_model(self):
        model = FakeModel({"đáp án thật": 5.0})
        hits = make_retriever(False, model).search("hỏi gì đó")
        self.assertEqual([h["chunk"]["chunk_id"] for h in hits], ["c0", "c1"])
        self.assertEqual(model.calls, [])

    def test_model_failure_falls_back_to_original_order(self):
        hits = make_retriever(True, FakeModel({}, fail=True)).search("hỏi gì đó")
        self.assertEqual([h["chunk"]["chunk_id"] for h in hits], ["c0", "c1"])

    def test_load_failure_falls_back_and_is_not_retried(self):
        reranker = Reranker({"model": "m", "revision": "r", "max_length": 8})
        with mock.patch.object(reranker, "_load", side_effect=OSError("thiếu model")) as load:
            self.assertIsNone(reranker.score("q", ["a"]))
            self.assertIsNone(reranker.score("q", ["a"]))
        self.assertEqual(load.call_count, 1)

    def test_rerank_never_sees_chunks_outside_allowed_sources(self):
        model = FakeModel({"đáp án thật": 9.0})
        hits = make_retriever(True, model).search("hỏi gì đó", allowed_sources={"a"})
        self.assertNotIn("c2", [h["chunk"]["chunk_id"] for h in hits])
        self.assertNotIn("đáp án thật", model.calls[0])

    def test_config_has_all_rerank_keys_and_is_off_by_default(self):
        cfg = yaml.safe_load((ROOT / "configs" / "models.yaml").read_text(encoding="utf-8"))
        rerank = cfg["retrieval"]["rerank"]
        self.assertFalse(rerank["enabled"])
        for key in ("model", "revision", "candidates", "max_length"):
            self.assertIn(key, rerank)
        self.assertEqual(rerank["model"], "BAAI/bge-reranker-v2-m3")
        self.assertEqual(len(rerank["revision"]), 40)


if __name__ == "__main__":
    unittest.main()
