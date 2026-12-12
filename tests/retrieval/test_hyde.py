"""HyDE: tìm thêm bằng đoạn giả định rồi gộp RRF; xếp hạng lại theo câu hỏi gốc; Ollama lỗi thì tìm như cũ."""
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import yaml

from tests.test_integration import FakeEmbedder
from vskr.config import load_config, video_dir
from vskr.retrieval import hyde as hyde_mod
from vskr.retrieval import index as index_mod
from vskr.retrieval.bm25 import BM25, tokenize
from vskr.retrieval.retriever import Retriever
from vskr.util import write_json

ROOT = Path(__file__).parents[2]
CHUNKS = [
    {"chunk_id": "c0", "video_id": "a", "text": "lời chào đầu buổi"},
    {"chunk_id": "c1", "video_id": "a", "text": "khoá chính xác định bản ghi"},
    {"chunk_id": "c2", "video_id": "b", "text": "bí mật chỉ video b"},
]


class TwoQueryEmbedder:
    """Câu hỏi gốc gần c0; đoạn giả định (nhúng như passage) gần c1."""
    def __init__(self):
        self.calls = []

    def encode_query(self, text):
        self.calls.append(("query", text))
        return np.array([1.0, 0.0], dtype=np.float32)

    def encode_passage(self, text):
        self.calls.append(("passage", text))
        return np.array([0.0, 1.0], dtype=np.float32)


def make_retriever(rerank_model=None):
    vectors = np.array([[1.0, 0.0], [0.0, 1.0], [0.0, 1.0]], dtype=np.float32)
    index = mock.Mock(vectors=vectors, chunks=CHUNKS, bm25=BM25([tokenize(c["text"]) for c in CHUNKS]), graph={})
    rcfg = {"mode": "hybrid", "top_k": 2, "candidate_k": 3, "rrf_k": 60,
            "rerank": {"enabled": rerank_model is not None, "candidates": 3}}
    retriever = Retriever(index, TwoQueryEmbedder(), rcfg)
    if rerank_model is not None:
        retriever._reranker = rerank_model
    return retriever


class TestRetrieverHyde(unittest.TestCase):
    def test_without_hyde_only_original_query_is_embedded(self):
        retriever = make_retriever()
        hits = retriever.search("câu hỏi gốc")
        self.assertEqual(retriever.embedder.calls, [("query", "câu hỏi gốc")])
        self.assertEqual([h["chunk"]["chunk_id"] for h in hits][0], "c0")

    def test_hyde_adds_a_passage_search_and_fuses(self):
        retriever = make_retriever()
        hits = retriever.search("câu hỏi gốc", hyde_passage="khoá chính xác định bản ghi")
        self.assertEqual(retriever.embedder.calls,
                         [("query", "câu hỏi gốc"), ("passage", "khoá chính xác định bản ghi")])
        ids = [h["chunk"]["chunk_id"] for h in hits]
        self.assertIn("c1", ids)  # chỉ đoạn giả định mới kéo c1 lên
        self.assertEqual(ids[0], "c1")  # c1 có mặt ở cả hai bảng (vector của đoạn giả định + BM25)

    def test_hyde_respects_allowed_sources(self):
        hits = make_retriever().search("câu hỏi gốc", hyde_passage="bí mật chỉ video b", allowed_sources={"a"})
        self.assertNotIn("c2", [h["chunk"]["chunk_id"] for h in hits])

    def test_hyde_only_applies_to_hybrid(self):
        retriever = make_retriever()
        retriever.search("câu hỏi gốc", mode="vector", hyde_passage="đoạn giả định")
        self.assertEqual(retriever.embedder.calls, [("query", "câu hỏi gốc")])

    def test_reranker_scores_the_original_question(self):
        model = mock.Mock()
        model.score.return_value = [0.1, 0.9, 0.5]
        retriever = make_retriever(model)
        hits = retriever.search("câu hỏi gốc", hyde_passage="ĐOẠN GIẢ ĐỊNH")
        self.assertEqual(model.score.call_args.args[0], "câu hỏi gốc")
        self.assertEqual(len(hits), 2)
        # đoạn giả định không lọt vào kết quả
        self.assertNotIn("ĐOẠN GIẢ ĐỊNH", repr(hits))
        self.assertTrue(all("ĐOẠN GIẢ ĐỊNH" not in text for text in model.score.call_args.args[1]))


class TestHydeGate(unittest.TestCase):
    def _retriever(self, threshold):
        retriever = make_retriever()
        retriever.cfg["min_vector_score"] = threshold
        retriever.embedder.encode_passage = lambda text: np.array([0.0, 2.0], dtype=np.float32)  # cosine "cao hơn" như passage-passage
        return retriever

    def test_hyde_cannot_rescue_a_question_below_min_vector_score(self):
        retriever = self._retriever(1.5)
        self.assertEqual(retriever.search("câu hỏi gốc", hyde_passage="đoạn giả định"), [])

    def test_gate_off_keeps_hyde_results(self):
        # min_vector_score: null giữ nguyên hành vi: đoạn giả định vẫn tìm thêm.
        self.assertTrue(self._retriever(None).search("câu hỏi gốc", hyde_passage="khoá chính xác định bản ghi"))


class TestGeneratePassage(unittest.TestCase):
    CFG = {"llm": {"model": "m", "num_ctx": 100}, "retrieval": {"hyde_model": "hm", "hyde_max_tokens": 50}}

    def test_returns_passage_and_uses_hyde_model(self):
        with mock.patch("vskr.qa.call_ollama", return_value="  Đoạn  giả\nđịnh. ") as call:
            passage, seconds = hyde_mod.generate_passage(self.CFG, "Khoá chính là gì?")
        self.assertEqual(passage, "Đoạn giả định.")
        lcfg, messages = call.call_args.args
        self.assertEqual((lcfg["model"], lcfg["num_predict"]), ("hm", 50))
        self.assertIn("Khoá chính là gì?", messages[0]["content"])
        self.assertGreaterEqual(seconds, 0)

    def test_ollama_error_gives_none(self):
        with mock.patch("vskr.qa.call_ollama", side_effect=RuntimeError("tắt")):
            self.assertIsNone(hyde_mod.generate_passage(self.CFG, "q")[0])


class HydeEmbedder(FakeEmbedder):
    def encode_passage(self, text):
        return self._vec(text)


class TestServiceHyde(unittest.TestCase):
    def setUp(self):
        from vskr.service import Service

        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.cfg = load_config()
        self.cfg["paths"]["data_dir"] = str(self.tmp)
        self.cfg["chunk"]["min_chars"] = 5
        self.cfg["knowledge_graph"]["extract_relations"] = False
        self.cfg["retrieval"]["rerank"] = {**self.cfg["retrieval"]["rerank"], "enabled": False}
        vd = video_dir(self.cfg, "v")
        write_json(vd / "meta.json", {"video_id": "v", "title": "T", "duration": 60, "url": "u"})
        write_json(vd / "transcript.json", {"segments": [{"start": 0, "end": 30, "text": "khoá chính xác định bản ghi duy nhất"}]})
        with mock.patch("sys.stdout"):
            index_mod.build(self.cfg, HydeEmbedder())
        with mock.patch("vskr.service.Embedder", return_value=HydeEmbedder()):
            self.service = Service(self.cfg)
        self.lock = threading.Lock()

    def _ask(self, hyde=None):
        with mock.patch("vskr.service.generate_passage", return_value=("ĐOẠN GIẢ ĐỊNH BÍ MẬT", 0.5)) as gen, \
                mock.patch("vskr.service.answer_question",
                           return_value={"answer": "ok", "found": True, "cited": True, "no_sources": False,
                                         "source_ns": [1]}) as answer, \
                mock.patch.object(self.service.retriever, "search", wraps=self.service.retriever.search) as search:
            result = self.service.ask("khoá chính là gì", llm_lock=self.lock, hyde=hyde, admin=True)
        return result, gen, answer, search

    def test_off_by_default_and_never_calls_ollama(self):
        self.assertIs(self.cfg["retrieval"]["hyde"], False)
        result, gen, _answer, search = self._ask()
        gen.assert_not_called()
        self.assertNotIn("hyde_passage", search.call_args.kwargs)
        self.assertNotIn("hyde_s", result["timing"])

    def test_per_call_flag_enables_and_passage_never_leaks(self):
        result, gen, answer, search = self._ask(hyde=True)
        gen.assert_called_once()
        self.assertEqual(search.call_args.kwargs["hyde_passage"], "ĐOẠN GIẢ ĐỊNH BÍ MẬT")
        self.assertEqual(result["timing"]["hyde_s"], 0.5)
        self.assertNotIn("BÍ MẬT", repr(result))
        self.assertNotIn("BÍ MẬT", repr(answer.call_args))
        self.assertFalse(self.lock.locked())  # khoá đã nhả, không giữ lồng

    def test_lock_is_held_while_generating_and_released_before_answer(self):
        seen = {}

        def fake_generate(cfg, question):
            seen["locked"] = self.lock.locked()
            return "đoạn", 0.1

        def fake_answer(*_a, **_k):
            seen["locked_at_answer"] = self.lock.locked()
            return {"answer": "ok", "found": True, "cited": True, "no_sources": False, "source_ns": [1]}

        with mock.patch("vskr.service.generate_passage", side_effect=fake_generate), \
                mock.patch("vskr.service.answer_question", side_effect=fake_answer):
            self.service.ask("khoá chính là gì", llm_lock=self.lock, hyde=True, admin=True)
        self.assertTrue(seen["locked"])
        self.assertTrue(seen["locked_at_answer"])  # lần lấy khoá trả lời riêng
        self.assertFalse(self.lock.locked())

    def test_busy_lock_skips_hyde_without_calling_ollama(self):
        busy = threading.Lock()
        busy.acquire()
        with mock.patch("vskr.service.generate_passage") as gen:
            passage, _seconds = self.service._hyde_passage("q", busy, 0)
        self.assertIsNone(passage)
        gen.assert_not_called()

    def test_chunk_context_never_reaches_sources_or_answer_prompt(self):
        self.service.index.chunks[0]["context"] = "NGỮ CẢNH RIÊNG"
        # Dựng prompt thật (chỉ giả lời gọi Ollama) để kiểm ngữ cảnh không lọt vào tin nhắn gửi model trả lời.
        with mock.patch("vskr.qa.call_ollama", return_value="Trả lời [1]") as llm:
            result = self.service.ask("khoá chính là gì", llm_lock=self.lock, hyde=False, admin=True)
        self.assertNotIn("NGỮ CẢNH RIÊNG", repr(result))
        self.assertEqual(result["sources"][0]["text"], self.service.index.chunks[0]["text"])
        self.assertTrue(llm.called)
        self.assertNotIn("NGỮ CẢNH RIÊNG", repr(llm.call_args))
        self.assertIn(self.service.index.chunks[0]["text"][:20], repr(llm.call_args))

    def test_config_flag_enables(self):
        self.service.cfg["retrieval"]["hyde"] = True
        _result, gen, _answer, _search = self._ask()
        gen.assert_called_once()

    def test_ollama_failure_searches_as_before(self):
        with mock.patch("vskr.qa.call_ollama", side_effect=RuntimeError("tắt")), \
                mock.patch("vskr.service.answer_question",
                           return_value={"answer": "ok", "found": True, "cited": True, "no_sources": False,
                                         "source_ns": [1]}), \
                mock.patch.object(self.service.retriever, "search", wraps=self.service.retriever.search) as search:
            result = self.service.ask("khoá chính là gì", llm_lock=self.lock, hyde=True, admin=True)
        self.assertNotIn("hyde_passage", search.call_args.kwargs)
        self.assertTrue(result["found"])

    def test_time_questions_skip_hyde(self):
        with mock.patch("vskr.service.generate_passage") as gen, \
                mock.patch("vskr.service.answer_question",
                           return_value={"answer": "ok", "found": True, "cited": True, "no_sources": False,
                                         "source_ns": [1]}):
            self.service.ask("Tại 0:10 nói gì", llm_lock=self.lock, hyde=True, admin=True, time_video_id="v")
        gen.assert_not_called()

    def test_config_defaults_are_off_and_complete(self):
        cfg = yaml.safe_load((ROOT / "configs" / "models.yaml").read_text(encoding="utf-8"))["retrieval"]
        self.assertIs(cfg["hyde"], False)
        self.assertTrue(cfg["hyde_model"])
        self.assertGreater(cfg["hyde_max_tokens"], 0)


if __name__ == "__main__":
    unittest.main()
