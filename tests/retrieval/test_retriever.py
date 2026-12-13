from pathlib import Path
import unittest
from types import SimpleNamespace

import numpy as np
import yaml

from vskr.retrieval.bm25 import BM25, tokenize
from vskr.retrieval.knowledge_graph import build_graph
from vskr.retrieval.reranker import Reranker
from vskr.retrieval.retriever import Retriever

ROOT = Path(__file__).parents[2]


class _FakeEmbedder:
    def encode_query(self, _text):
        return np.array([1.0, 0.0], dtype=np.float32)


class _TableRerankModel:
    """Model giả trả điểm cố định theo nội dung đoạn để kiểm thử cổng min_score."""
    def __init__(self, table):
        self.table = table
        self.calls = 0

    def predict(self, pairs, show_progress_bar=False):
        self.calls += 1
        return [self.table.get(text, -5.0) for _, text in pairs]


class TestAllowedMaskCache(unittest.TestCase):
    def test_allowed_mask_cache_isolated_by_permission_source_set(self):
        retriever = Retriever(SimpleNamespace(chunks=[
            {"video_id": "private-a"},
            {"video_id": "private-b"},
        ]), None, {})

        mask_a = retriever._allowed_mask({"private-a"})
        mask_b = retriever._allowed_mask({"private-b"})

        self.assertEqual(mask_a.tolist(), [True, False])
        self.assertEqual(mask_b.tolist(), [False, True])
        self.assertIsNot(mask_a, mask_b)

    def test_allowed_masks_are_cached_with_a_bounded_lru(self):
        retriever = Retriever(SimpleNamespace(chunks=[{"document_id": "doc"}]), None, {})
        for index in range(512):
            retriever._allowed_mask({f"source-{index}"})
        retriever._allowed_mask({"source-0"})
        retriever._allowed_mask({"source-512"})

        self.assertEqual(len(retriever._allowed_mask_cache), 512)
        self.assertIn(frozenset({"source-0"}), retriever._allowed_mask_cache)
        self.assertNotIn(frozenset({"source-1"}), retriever._allowed_mask_cache)


class TestRetrieverFusionAndCleanGraph(unittest.TestCase):
    """Kiểm thử tổ hợp lồi, trọng số đồ thị, cờ lọc đồ thị và cấu hình mặc định."""

    def _make_index(self):
        chunks = [
            {"chunk_id": "c0", "video_id": "v", "text": "sơ đồ tư duy tóm tắt toàn bài giảng"},
            {"chunk_id": "c1", "video_id": "v", "text": "tài liệu chia sẻ phụ thêm"},
            {"chunk_id": "c2", "video_id": "v", "text": "tài liệu tải về ở trang chủ"},
            {"chunk_id": "c3", "video_id": "v", "text": "anh em mở trang khác"},
        ]
        # c0 có điểm vector vượt trội (0.98) nhưng không trùng từ khoá câu hỏi "tài liệu tải".
        vectors = np.array([[0.98, 0.0], [0.72, 0.0], [0.70, 0.0], [0.69, 0.0]], dtype=np.float32)
        bm25 = BM25([tokenize(c["text"]) for c in chunks])
        graph = build_graph(chunks, clean_concepts=False)
        return SimpleNamespace(chunks=chunks, vectors=vectors, bm25=bm25, graph=graph)

    def test_convex_fusion_in_retriever_uses_alpha_and_ranks_strong_semantic_hit_first(self):
        idx = self._make_index()
        convex_ret = Retriever(idx, _FakeEmbedder(), {
            "mode": "hybrid", "fusion": "convex", "convex_alpha": 0.65, "top_k": 3, "candidate_k": 4,
        })
        hits = convex_ret.search("tài liệu tải")
        self.assertEqual(hits[0]["chunk"]["chunk_id"], "c0")
        self.assertAlmostEqual(hits[0]["score"], 0.65)

        # Giá trị fusion sai bị từ chối ngay khi khởi tạo, không đợi tới lần tìm kiếm đầu tiên.
        with self.assertRaisesRegex(ValueError, "fusion"):
            Retriever(idx, _FakeEmbedder(), {"mode": "hybrid", "fusion": "unknown"})

    def test_hybrid_graph_and_graph_modes_apply_clean_concepts_and_graph_weight(self):
        chunks = [
            {"chunk_id": f"c{i}", "video_id": "v",
             "text": "anh em cấu hình pg_wal quan trọng" if i == 0 else "anh em nói chuyện phiếm"}
            for i in range(10)
        ]
        vectors = np.array([[0.9 - i * 0.02, 0.0] for i in range(10)], dtype=np.float32)
        bm25 = BM25([tokenize(c["text"]) for c in chunks])
        legacy_graph = build_graph(chunks, clean_concepts=False)
        idx = SimpleNamespace(chunks=chunks, vectors=vectors, bm25=bm25, graph=legacy_graph)

        ret = Retriever(idx, _FakeEmbedder(), {
            "mode": "hybrid_graph",
            "fusion": "convex",
            "convex_alpha": 0.6,
            "graph_weight": 0.2,
            "clean_graph_concepts": True,
            "top_k": 3,
            "candidate_k": 10,
        })
        graph_only = ret.search("anh em hỏi pg_wal", mode="graph")
        self.assertEqual([h["chunk"]["chunk_id"] for h in graph_only], ["c0"])

        hg_convex = ret.search("anh em hỏi pg_wal", mode="hybrid_graph")
        self.assertEqual(hg_convex[0]["chunk"]["chunk_id"], "c0")
        self.assertEqual(hg_convex[0].get("matched_concepts"), ["pg_wal"])
        # Điểm tối đa 0.6 (vec) + 0.4 (bm25) + 0.2 (graph) = 1.2
        self.assertAlmostEqual(hg_convex[0]["score"], 1.2)

        ret_rrf = Retriever(idx, _FakeEmbedder(), {
            "mode": "hybrid_graph",
            "fusion": "rrf",
            "rrf_k": 60,
            "graph_weight": 0.2,
            "clean_graph_concepts": True,
            "top_k": 3,
            "candidate_k": 10,
        })
        hg_rrf = ret_rrf.search("anh em hỏi pg_wal", mode="hybrid_graph")
        self.assertEqual(hg_rrf[0]["chunk"]["chunk_id"], "c0")
        self.assertAlmostEqual(hg_rrf[0]["score"], (1.0 + 1.0 + 0.2) / 61.0)

    def test_rerank_min_score_gates_low_confidence_results(self):
        chunks = [
            {"chunk_id": "c0", "video_id": "a", "text": "đoạn nhiễu 1"},
            {"chunk_id": "c1", "video_id": "b", "text": "đoạn nhiễu 2"},
        ]
        vectors = np.array([[0.85, 0.0], [0.80, 0.0]], dtype=np.float32)
        rcfg = {
            "mode": "vector",
            "top_k": 2,
            "candidate_k": 4,
            "rerank": {
                "enabled": True, "model": "m", "revision": "r",
                "candidates": 4, "max_length": 512, "min_score": 0.5,
            },
        }
        retriever = Retriever(SimpleNamespace(chunks=chunks, vectors=vectors), _FakeEmbedder(), rcfg)
        reranker = Reranker(rcfg["rerank"])
        reranker._model = _TableRerankModel({"đoạn nhiễu 1": -1.2, "đoạn nhiễu 2": 0.3})
        retriever._reranker = reranker

        # Điểm cao nhất (0.3) < min_score (0.5) -> trả rỗng, kể cả khi lọc còn 1 ứng viên.
        self.assertEqual(retriever.search("câu ngoài lề"), [])
        self.assertEqual(retriever.search("câu ngoài lề", allowed_sources={"b"}), [])

        # Khi ứng viên tốt nhất đạt ngưỡng, giữ lại top_k như bình thường.
        reranker._model = _TableRerankModel({"đoạn nhiễu 1": -1.2, "đoạn nhiễu 2": 1.5})
        hits = retriever.search("câu đúng chủ đề")
        self.assertEqual([h["chunk"]["chunk_id"] for h in hits], ["c1", "c0"])

    def test_models_yaml_declares_backwards_compatible_defaults(self):
        cfg = yaml.safe_load((ROOT / "configs" / "models.yaml").read_text(encoding="utf-8"))
        rcfg = cfg["retrieval"]
        self.assertEqual(rcfg["fusion"], "rrf")
        self.assertEqual(rcfg["convex_alpha"], 0.6)
        self.assertEqual(rcfg["graph_weight"], 1.0)
        self.assertIs(rcfg["clean_graph_concepts"], False)
        rerank = rcfg["rerank"]
        self.assertEqual(rerank["min_score"], 0.0164)  # bật 2026-12-13 (docs/EXPERIMENTS-2026-12-13.md)
        self.assertIs(cfg["knowledge_graph"]["clean_concepts"], False)
        self.assertIs(cfg["knowledge_graph"]["preserve_relations"], False)

    def test_invalid_fusion_is_rejected_at_retriever_init(self):
        with self.assertRaisesRegex(ValueError, "fusion không hợp lệ"):
            Retriever(SimpleNamespace(chunks=[], vectors=np.zeros((0, 2))), _FakeEmbedder(), {"fusion": "bogus"})


if __name__ == "__main__":
    unittest.main()
