"""Contextual Retrieval: câu ngữ cảnh ghép vào chữ nhúng/BM25 nhưng không đổi chữ hiển thị; cache; chữ ký chỉ mục."""
import io
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from tests.test_integration import FakeEmbedder
from vskr.config import load_config, video_dir
from vskr.retrieval import index as index_mod
from vskr.retrieval.bm25 import tokenize
from vskr.retrieval.index import chunk_signature
from vskr.util import read_json, write_json

ROOT = Path(__file__).parents[2]


class RecordingEmbedder(FakeEmbedder):
    """Ghi lại chữ được nhúng làm passage."""
    def __init__(self):
        self.passages = []

    def encode_passages(self, texts):
        self.passages = list(texts)
        return super().encode_passages(texts)


class TestContextualIndex(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.cfg = load_config()
        self.cfg["paths"]["data_dir"] = str(self.tmp)
        self.cfg["chunk"].update(min_chars=5, contextual=True)
        self.cfg["knowledge_graph"]["extract_relations"] = False
        v1 = video_dir(self.cfg, "v1")
        write_json(v1 / "meta.json", {"video_id": "v1", "title": "Bài về SQL", "duration": 120, "url": "u"})
        write_json(v1 / "transcript.json", {"segments": [
            {"start": 0, "end": 40, "text": "mở SQL Server Management Studio"},
            {"start": 60, "end": 100, "text": "gõ lệnh tạo cơ sở dữ liệu mới"},
        ]})
        write_json(v1 / "scenes.json", {"scene_starts": [0, 60]})

    def _build(self, reply="Đoạn mở công cụ SQL ở đầu bài.", output_dir=None):
        emb = RecordingEmbedder()
        with mock.patch("vskr.qa.call_ollama", side_effect=reply if callable(reply) else None,
                        return_value=None if callable(reply) else reply) as call, \
                mock.patch("sys.stdout", new_callable=io.StringIO):
            info = index_mod.build(self.cfg, emb, output_dir=output_dir)
        return info, emb, call

    def test_context_goes_to_embedding_and_bm25_but_text_stays(self):
        info, emb, call = self._build()
        idx = index_mod.load(self.cfg)
        self.assertEqual(call.call_count, 2)
        for chunk in idx.chunks:
            self.assertEqual(chunk["context"], "Đoạn mở công cụ SQL ở đầu bài.")
            self.assertNotIn("Đoạn mở công cụ", chunk["text"])
        self.assertTrue(all(p.startswith("Đoạn mở công cụ SQL") for p in emb.passages))
        # BM25 tìm được chữ chỉ có trong ngữ cảnh.
        self.assertGreater(max(idx.bm25.scores(tokenize("công cụ"))), 0)
        self.assertEqual(info["contextual"]["with_context"], 2)
        self.assertEqual(info["contextual"]["without_context"], 0)

    def test_prompt_has_title_and_neighbours(self):
        _info, _emb, call = self._build()
        prompts = [c.args[1][0]["content"] for c in call.call_args_list]
        self.assertIn("Bài về SQL", prompts[0])
        self.assertIn("gõ lệnh tạo cơ sở dữ liệu mới", prompts[0])  # đoạn sau của đoạn đầu
        self.assertIn("mở SQL Server Management Studio", prompts[1])  # đoạn trước của đoạn hai

    def test_cache_is_reused_on_rebuild(self):
        self._build()
        _info, _emb, call = self._build(reply="Câu khác.")
        self.assertEqual(call.call_count, 0)
        self.assertEqual(index_mod.load(self.cfg).chunks[0]["context"], "Đoạn mở công cụ SQL ở đầu bài.")

    def test_ollama_failure_still_builds(self):
        def boom(*_a, **_k):
            raise RuntimeError("Ollama tắt")
        info, _emb, call = self._build(reply=boom)
        idx = index_mod.load(self.cfg)
        self.assertEqual(len(idx.chunks), 2)
        self.assertTrue(all("context" not in c for c in idx.chunks))
        self.assertEqual((info["contextual"]["with_context"], info["contextual"]["without_context"]), (0, 2))
        self.assertEqual(call.call_count, 2)

    def test_failures_are_not_cached(self):
        def boom(*_a, **_k):
            raise RuntimeError("Ollama tắt")
        self._build(reply=boom)
        _info, _emb, call = self._build()
        self.assertEqual(call.call_count, 2)

    def test_output_dir_keeps_real_index_untouched(self):
        out = self.tmp / "do"
        self._build(output_dir=out)
        self.assertTrue((out / "chunk_context.json").is_file())
        self.assertFalse((self.tmp / "index").exists())

    def test_disabled_never_calls_ollama(self):
        self.cfg["chunk"]["contextual"] = False
        info, _emb, call = self._build()
        self.assertEqual(call.call_count, 0)
        self.assertNotIn("contextual", info)
        self.assertTrue(all("context" not in c for c in index_mod.load(self.cfg).chunks))

    def test_signature_unchanged_when_off_and_changes_when_on(self):
        cfg_off = yaml.safe_load((ROOT / "configs" / "models.yaml").read_text(encoding="utf-8"))["chunk"]
        legacy = {k: v for k, v in cfg_off.items() if not k.startswith("contextual")}
        self.assertIs(cfg_off["contextual"], False)
        self.assertEqual(chunk_signature(legacy), chunk_signature(cfg_off))
        on = dict(cfg_off, contextual=True)
        self.assertNotEqual(chunk_signature(on), chunk_signature(cfg_off))
        self.assertNotEqual(chunk_signature(on), chunk_signature(dict(on, contextual_model="x")))
        self.assertEqual(chunk_signature(dict(cfg_off, contextual_model="x")), chunk_signature(cfg_off))


if __name__ == "__main__":
    unittest.main()
