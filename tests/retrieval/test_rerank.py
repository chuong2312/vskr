import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np
import yaml

from vskr.retrieval import reranker as reranker_mod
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
        reranker = Reranker({"model": "m", "revision": "r", "max_length": 8, "retry_after_s": 300})
        with mock.patch.object(reranker, "_load", side_effect=OSError("thiếu model")) as load:
            self.assertIsNone(reranker.score("q", ["a"]))
            self.assertIsNone(reranker.score("q", ["a"]))
        self.assertEqual(load.call_count, 1)

    def test_rerank_never_sees_chunks_outside_allowed_sources(self):
        model = FakeModel({"đáp án thật": 9.0})
        hits = make_retriever(True, model).search("hỏi gì đó", allowed_sources={"a"})
        self.assertNotIn("c2", [h["chunk"]["chunk_id"] for h in hits])
        self.assertNotIn("đáp án thật", model.calls[0])

    def test_config_has_all_rerank_keys_and_uses_the_measured_fast8_settings(self):
        cfg = yaml.safe_load((ROOT / "configs" / "models.yaml").read_text(encoding="utf-8"))
        rerank = cfg["retrieval"]["rerank"]
        # Bật với đúng cấu hình đã đo (STATUS 2026-12-12); đổi số nào thì phải đo lại.
        self.assertIs(rerank["enabled"], True)
        for key in ("model", "revision", "candidates", "max_length", "quantize_int8", "batch_size", "snippet_tokens"):
            self.assertIn(key, rerank)
        self.assertEqual(rerank["model"], "BAAI/bge-reranker-v2-m3")
        self.assertEqual(len(rerank["revision"]), 40)
        self.assertEqual((rerank["candidates"], rerank["max_length"]), (8, 256))
        self.assertIs(rerank["quantize_int8"], True)
        self.assertEqual(rerank["batch_size"], 4)
        self.assertEqual(rerank["snippet_tokens"], 256)
        self.assertEqual(rerank["device"], "cpu")

    def test_rerank_false_keeps_original_order_and_skips_model(self):
        model = FakeModel({"đáp án thật": 5.0})
        hits = make_retriever(True, model).search("hỏi gì đó", rerank=False)
        self.assertEqual([h["chunk"]["chunk_id"] for h in hits], ["c0", "c1"])
        self.assertEqual(model.calls, [])

    def test_rerank_keeps_hit_fields_and_records_fused_score(self):
        model = FakeModel({"đáp án thật": 5.0, "đoạn khá giống": 1.0})
        retriever = make_retriever(True, model)
        fused = [{"idx": i, "score": 1.0 - i / 10, "chunk": CHUNKS[i], "matched_concepts": [f"k{i}"]} for i in range(4)]
        with mock.patch.object(retriever, "_search", return_value=fused) as inner:
            hits = retriever.search("hỏi gì đó", mode="graph")
        self.assertEqual(inner.call_args.args[2], 4)  # lấy max(top_k, candidates) ứng viên
        self.assertEqual([h["chunk"]["chunk_id"] for h in hits], ["c2", "c1"])
        self.assertEqual(hits[0]["matched_concepts"], ["k2"])
        self.assertEqual(hits[0]["fused_score"], fused[2]["score"])
        self.assertEqual(hits[0]["score"], 5.0)

    def test_candidates_below_top_k_still_return_top_k(self):
        model = FakeModel({"đáp án thật": 5.0})
        hits = make_retriever(True, model, candidates=1).search("hỏi gì đó")
        self.assertEqual(len(hits), 2)
        self.assertEqual(len(model.calls[0]), 2)

    def test_single_hit_skips_model(self):
        model = FakeModel({"đáp án thật": 5.0})
        hits = make_retriever(True, model).search("hỏi gì đó", allowed_sources={"b"})
        self.assertEqual([h["chunk"]["chunk_id"] for h in hits], ["c2"])
        self.assertEqual(model.calls, [])

    def test_load_uses_pinned_revision_from_disk_only(self):
        reranker = Reranker({"model": "BAAI/bge-reranker-v2-m3", "revision": "abc123", "max_length": 512})
        with mock.patch("sentence_transformers.CrossEncoder") as cross_encoder:
            reranker._load()
        args, kwargs = cross_encoder.call_args
        self.assertEqual(args[0], "BAAI/bge-reranker-v2-m3")
        self.assertEqual(kwargs["revision"], "abc123")
        self.assertIs(kwargs["local_files_only"], True)
        self.assertEqual(kwargs["device"], "cpu")
        self.assertEqual(kwargs["max_length"], 512)

    def test_shared_reranker_is_reused_until_config_changes(self):
        cfg = {"model": "m", "revision": "r1", "max_length": 512}
        with mock.patch.dict(reranker_mod._shared, clear=True), \
                mock.patch.dict(reranker_mod._shared_backend, clear=True):
            first = reranker_mod.shared_reranker(cfg)
            self.assertIs(reranker_mod.shared_reranker(dict(cfg)), first)
            # Đổi batch_size hoặc snippet_tokens tạo vỏ cấu hình mới nhưng dùng lại nguyên trọng số đã nạp.
            first._model = "loaded-weights"
            tuned = reranker_mod.shared_reranker({**cfg, "batch_size": 4, "snippet_tokens": 256})
            self.assertIsNot(tuned, first)
            self.assertEqual(tuned._model, "loaded-weights")
            self.assertEqual(len(reranker_mod._shared_backend), 1)
            # Đổi khoá trọng số (revision, max_length, quantize_int8) mới giải phóng model cũ.
            second = reranker_mod.shared_reranker({**cfg, "revision": "r2"})
            self.assertIsNot(second, first)
            self.assertIsNone(second._model)
            self.assertEqual(len(reranker_mod._shared_backend), 1)
            quantized = reranker_mod.shared_reranker({**cfg, "revision": "r2", "quantize_int8": True})
            self.assertIsNot(quantized._backend, second._backend)
            self.assertEqual(len(reranker_mod._shared_backend), 1)

    def test_batch_size_sorts_by_length_and_restores_original_order(self):
        texts = [
            "đoạn rất dài số không " * 8,
            "ngắn 1",
            "đoạn vừa phải số hai " * 3,
            "ngắn 3",
            "đoạn cực dài số bốn " * 12,
        ]
        expected = {t: float(i * 10 + 1) for i, t in enumerate(texts)}
        model = FakeModel(expected)
        reranker = Reranker({"model": "m", "revision": "r", "max_length": 256, "batch_size": 2})
        reranker._model = model
        scores = reranker.score("câu hỏi", texts)
        self.assertEqual(scores, [1.0, 11.0, 21.0, 31.0, 41.0])
        self.assertEqual([len(call) for call in model.calls], [2, 2, 1])
        flat_lengths = [len(t) for call in model.calls for t in call]
        self.assertEqual(flat_lengths, sorted(flat_lengths))

    def test_snippet_tokens_stays_within_tokenizer_budget_and_keeps_tail_screen_tags(self):
        import re

        class SubwordFakeTokenizer:
            """Tokenizer giả tách dày theo từ và dấu câu, cộng 4 special tokens cho cặp (query, text)."""

            def num_special_tokens_to_add(self, pair=False):
                return 4 if pair else 2

            def encode(self, text, add_special_tokens=True):
                pieces = re.findall(r"\w+|[^\w\s]", text)
                ids = list(range(10, 10 + len(pieces)))
                return ([1] + ids + [2]) if add_special_tokens else ids

            def decode(self, ids, skip_special_tokens=True):
                return " ".join(f"tok{i}" for i in ids)

            def __call__(self, query, text, truncation=False):
                q_ids = self.encode(query, add_special_tokens=False)
                d_ids = self.encode(text, add_special_tokens=False)
                return {"input_ids": [0] + q_ids + [2, 2] + d_ids + [2]}

        filler = " ".join(f"lời_giảng_{i}" for i in range(250))
        screen = " | ".join(["Menu File Edit"] * 30 + ["postgresql.auto.conf shared_buffers = 128MB"] + ["Footer"] * 20)
        code = "[Mã trên màn hình] CREATE INDEX idx_nv_ten ON nhan_vien(ten);"
        long_text = f"Mở đầu bài giảng về cấu hình cơ sở dữ liệu. {filler}\n[Trên màn hình] {screen}\n{code}"
        query = "Tham số trong postgresql.auto.conf và lệnh CREATE INDEX hoạt động thế nào?"
        fake_tok = SubwordFakeTokenizer()

        captured = []

        class RecordingModel:
            tokenizer = fake_tok

            def predict(self, pairs, show_progress_bar=False):
                captured.extend(t for _, t in pairs)
                return [2.5 for _ in pairs]

        reranker = Reranker({"model": "m", "revision": "r", "max_length": 200, "snippet_tokens": 200})
        reranker._model = RecordingModel()
        scores = reranker.score(query, [long_text])
        self.assertEqual(scores, [2.5])
        self.assertEqual(len(captured), 1)
        snippet = captured[0]
        self.assertLessEqual(len(fake_tok(query, snippet)["input_ids"]), 200)
        self.assertTrue(snippet.startswith("Mở đầu bài giảng"))
        self.assertIn("[Trên màn hình]", snippet)
        self.assertIn("postgresql.auto.conf", snippet)
        self.assertIn("[Mã trên màn hình]", snippet)
        self.assertIn("CREATE INDEX", snippet)
        self.assertLess(snippet.index("Mở đầu bài giảng"), snippet.index("[Trên màn hình]"))
        self.assertLess(snippet.index("[Trên màn hình]"), snippet.index("[Mã trên màn hình]"))

    def test_quantize_int8_applies_dynamic_quantization_and_falls_back_on_error(self):
        import torch

        inner_orig = SimpleNamespace(name="fp32")
        inner_quant = SimpleNamespace(name="int8")
        holder = SimpleNamespace(model=inner_orig)
        fake_ce = SimpleNamespace(
            model=inner_orig,
            _first_module=lambda: holder,
        )
        rcfg = {"model": "m", "revision": "r", "max_length": 256, "device": "cpu", "quantize_int8": True}
        reranker = Reranker(rcfg)
        with mock.patch("sentence_transformers.CrossEncoder", return_value=fake_ce), \
                mock.patch("torch.ao.quantization.quantize_dynamic", return_value=inner_quant) as qdyn:
            loaded = reranker._load()
        self.assertIs(loaded, fake_ce)
        qdyn.assert_called_once_with(inner_orig, {torch.nn.Linear}, dtype=torch.qint8, inplace=True)
        self.assertIs(holder.model, inner_quant)

        # Nếu lượng tử hoá lỗi thì giữ nguyên model gốc, không làm hỏng lượt nạp.
        holder_err = SimpleNamespace(model=inner_orig)
        fake_ce_err = SimpleNamespace(model=inner_orig, _first_module=lambda: holder_err)
        with mock.patch("sentence_transformers.CrossEncoder", return_value=fake_ce_err), \
                mock.patch("torch.ao.quantization.quantize_dynamic", side_effect=RuntimeError("không hỗ trợ")):
            loaded_err = Reranker(rcfg)._load()
        self.assertIs(loaded_err, fake_ce_err)
        self.assertIs(holder_err.model, inner_orig)

    def test_new_retriever_uses_the_shared_reranker(self):
        rcfg = {"enabled": True, "model": "m", "revision": "r", "candidates": 4, "max_length": 512}
        with mock.patch.dict(reranker_mod._shared, clear=True), \
                mock.patch.dict(reranker_mod._shared_backend, clear=True):
            a = Retriever(SimpleNamespace(vectors=np.zeros((1, 2), dtype=np.float32), chunks=CHUNKS[:1]),
                          FakeEmbedder(), {"rerank": rcfg})
            b = Retriever(SimpleNamespace(vectors=np.zeros((1, 2), dtype=np.float32), chunks=CHUNKS[:1]),
                          FakeEmbedder(), {"rerank": rcfg})
            self.assertIs(a._get_reranker(), b._get_reranker())


class TestRerankSkippedByAdminTools(unittest.TestCase):
    """Trang đồ thị và trang đánh giá luôn tìm không xếp hạng lại."""

    def _service(self):
        search = mock.Mock(return_value=[])
        service = SimpleNamespace(
            retriever=SimpleNamespace(search=search),
            index=SimpleNamespace(graph={"nodes": [{"id": "concept:x"}], "edges": []}, chunks=[]),
            meta={}, cfg={"retrieval": {"rerank": {"enabled": True}}},
        )
        return service, search

    def test_graph_inspection_disables_rerank(self):
        from vskr.api.handlers import graph

        service, search = self._service()
        with mock.patch.object(graph, "_acquire_service", return_value=service), \
                mock.patch.object(graph, "_release_service"):
            graph.inspect_graph("câu hỏi")
        self.assertIs(search.call_args.kwargs["rerank"], False)

    def test_retrieval_evaluation_disables_rerank(self):
        from vskr.api.handlers import evaluation

        service, search = self._service()
        question = {"id": "q1", "type": "fact", "question": "câu hỏi", "relevant": [{"video_id": "a", "start": 0, "end": 10}]}
        with mock.patch.object(evaluation, "_read_questions", return_value=[question]), \
                mock.patch.object(evaluation, "_acquire_service", return_value=service), \
                mock.patch.object(evaluation, "_release_service"), \
                mock.patch.object(evaluation, "write_json"):
            result = evaluation.run_retrieval_evaluation(evaluation.RetrievalExperiment(ppr=True))
        self.assertTrue(search.call_args_list)
        self.assertTrue(all(call.kwargs.get("rerank") is False for call in search.call_args_list))
        self.assertIs(result["retrieval_config"]["rerank_applied"], False)



class RetryAndWarmupTests(unittest.TestCase):
    RCFG = {"model": "m", "revision": "r", "max_length": 8, "retry_after_s": 300}

    def test_retries_only_after_retry_after_s_and_then_works(self):
        reranker = Reranker(dict(self.RCFG))
        model = FakeModel({"a": 1.0})
        loads = [OSError("thiếu model"), OSError("vẫn thiếu"), model]
        clock = [1000.0]
        with mock.patch.object(reranker_mod.time, "monotonic", side_effect=lambda: clock[0]), \
                mock.patch.object(reranker, "_load", side_effect=loads) as load:
            self.assertIsNone(reranker.score("q", ["a"]))
            self.assertEqual(reranker.status()["state"], "failed")
            self.assertIn("thiếu model", reranker.status()["error"])
            clock[0] += 299
            self.assertIsNone(reranker.score("q", ["a"]))
            self.assertEqual(load.call_count, 1)  # trong thời gian chờ: không thử lại
            self.assertEqual(reranker.status()["retry_in_s"], 1)
            clock[0] += 2
            self.assertIsNone(reranker.score("q", ["a"]))  # thử lại, vẫn lỗi
            self.assertEqual(load.call_count, 2)
            self.assertIn("vẫn thiếu", reranker.status()["error"])
            clock[0] += 301
            self.assertEqual(reranker.score("q", ["a"]), [1.0])  # thử lại thành công
            self.assertEqual(load.call_count, 3)
        self.assertEqual(reranker.status()["state"], "ready")
        self.assertEqual(reranker.status()["error"], "")

    def test_status_idle_before_use_and_does_not_load(self):
        reranker = Reranker(dict(self.RCFG))
        with mock.patch.object(reranker, "_load") as load:
            self.assertEqual(reranker.status()["state"], "idle")
        load.assert_not_called()

    def test_retry_after_s_does_not_change_shared_backend(self):
        base = {**self.RCFG, "quantize_int8": False}
        a = reranker_mod.shared_reranker(base)
        b = reranker_mod.shared_reranker({**base, "retry_after_s": 5})
        self.assertIs(a._backend, b._backend)

    def _cfg(self, enabled, warmup):
        return {"retrieval": {"rerank": {**self.RCFG, "enabled": enabled, "warmup": warmup}}}

    def test_warmup_uses_shared_reranker_in_background(self):
        fake = mock.Mock()
        with mock.patch.object(reranker_mod, "shared_reranker", return_value=fake) as shared:
            thread = reranker_mod.start_warmup(self._cfg(True, True))
            thread.join(5)
        shared.assert_called_once_with(self._cfg(True, True)["retrieval"]["rerank"])
        fake.score.assert_called_once()
        self.assertTrue(thread.daemon)

    def test_warmup_skipped_when_disabled(self):
        with mock.patch.object(reranker_mod, "shared_reranker") as shared:
            self.assertIsNone(reranker_mod.start_warmup(self._cfg(False, True)))
            self.assertIsNone(reranker_mod.start_warmup(self._cfg(True, False)))
        shared.assert_not_called()

    def test_warmup_error_is_only_logged(self):
        with mock.patch.object(reranker_mod, "shared_reranker", side_effect=RuntimeError("hỏng")):
            reranker_mod.start_warmup(self._cfg(True, True)).join(5)


if __name__ == "__main__":
    unittest.main()
