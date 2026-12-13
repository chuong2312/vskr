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

    def _many_chunks(self, n=6):
        v1 = video_dir(self.cfg, "v1")
        write_json(v1 / "transcript.json", {"segments": [
            {"start": 60 * i, "end": 60 * i + 40, "text": f"nội dung số {i} của bài giảng"} for i in range(n)]})
        write_json(v1 / "scenes.json", {"scene_starts": [60 * i for i in range(n)]})

    def test_consecutive_failures_stop_calling_ollama(self):
        from vskr.retrieval.contextual import MAX_CONSECUTIVE_FAILURES
        self._many_chunks(6)

        def boom(*_a, **_k):
            raise RuntimeError("Ollama tắt")
        info, _emb, call = self._build(reply=boom)
        self.assertEqual(call.call_count, MAX_CONSECUTIVE_FAILURES)
        self.assertEqual(info["contextual"]["without_context"], 6)

    def test_cache_is_saved_midway_when_build_is_interrupted(self):
        self._many_chunks(4)
        replies = iter(["Một.", "Hai.", KeyboardInterrupt()])

        def flaky(*_a, **_k):
            r = next(replies)
            if isinstance(r, BaseException):
                raise r
            return r
        with self.assertRaises(KeyboardInterrupt):
            self._build(reply=flaky)
        cache = read_json(self.tmp / "index" / "chunk_context.json")
        self.assertEqual(sorted(cache["contexts"].values()), ["Hai.", "Một."])
        _info, _emb, call = self._build(reply="Mới.")
        self.assertEqual(call.call_count, 2)  # chỉ sinh nốt 2 đoạn còn thiếu

    def test_corrupt_cache_is_ignored(self):
        (self.tmp / "index").mkdir(parents=True)
        (self.tmp / "index" / "chunk_context.json").write_text("{không phải json", encoding="utf-8")
        _info, _emb, call = self._build()
        self.assertEqual(call.call_count, 2)

    def test_changing_model_does_not_reuse_cache(self):
        self._build()
        self.cfg["chunk"]["contextual_model"] = "model-khac"
        _info, _emb, call = self._build()
        self.assertEqual(call.call_count, 2)

    def test_final_save_prunes_unused_keys(self):
        self._build()
        path = self.tmp / "index" / "chunk_context.json"
        data = read_json(path)
        data["contexts"]["khoa-cu"] = "thừa"
        write_json(path, data)
        self._build()
        self.assertNotIn("khoa-cu", read_json(path)["contexts"])

    def test_staging_build_reuses_live_index_cache(self):
        self._build()  # chỉ mục đang chạy có cache
        _info, _emb, call = self._build(output_dir=self.tmp / "staging")
        self.assertEqual(call.call_count, 0)

    def test_long_reply_is_cut_to_80_words(self):
        self._build(reply=" ".join(["từ"] * 200))
        self.assertEqual(len(index_mod.load(self.cfg).chunks[0]["context"].split()), 80)

    def test_current_chunk_is_clipped_in_prompt(self):
        self.cfg["chunk"]["contextual_chunk_chars"] = 10
        _info, _emb, call = self._build()
        prompt = call.call_args_list[0].args[1][0]["content"]
        self.assertNotIn("mở SQL Server Management Studio</doan_can", prompt)

    def test_ollama_down_is_reported_as_job_warning(self):
        from vskr.api.handlers import jobs

        def down(*_args, **_kwargs):
            raise ConnectionError("Ollama tắt")

        info, _emb, _call = self._build(reply=down)
        self.assertEqual(info["contextual"]["with_context"], 0)
        self.assertEqual(info["contextual"]["without_context"], 2)
        warning = jobs._missing_context_warning(info)
        self.assertIn("2 đoạn", warning)
        self.assertIn("Ollama", warning)
        ok_info, _emb, _call = self._build()
        self.assertIsNone(jobs._missing_context_warning(ok_info))
        self.assertIsNone(jobs._missing_context_warning({"chunk_count": 2}))  # contextual tắt

    def test_disabled_never_calls_ollama(self):
        self.cfg["chunk"]["contextual"] = False
        info, _emb, call = self._build()
        self.assertEqual(call.call_count, 0)
        self.assertNotIn("contextual", info)
        self.assertTrue(all("context" not in c for c in index_mod.load(self.cfg).chunks))

    def test_signature_unchanged_when_off_and_changes_when_on(self):
        # models.yaml bật contextual từ 2026-12-13; tắt ở đây để kiểm chữ ký khi tắt vẫn bằng chỉ mục dựng trước khi có khoá.
        cfg_off = dict(yaml.safe_load((ROOT / "configs" / "models.yaml").read_text(encoding="utf-8"))["chunk"], contextual=False)
        legacy = {k: v for k, v in cfg_off.items() if not k.startswith("contextual")}
        self.assertEqual(chunk_signature(legacy), chunk_signature(cfg_off))
        on = dict(cfg_off, contextual=True)
        self.assertNotEqual(chunk_signature(on), chunk_signature(cfg_off))
        self.assertNotEqual(chunk_signature(on), chunk_signature(dict(on, contextual_model="x")))
        self.assertEqual(chunk_signature(dict(cfg_off, contextual_model="x")), chunk_signature(cfg_off))
        self.assertNotEqual(chunk_signature(on), chunk_signature(dict(on, contextual_chunk_chars=1)))


if __name__ == "__main__":
    unittest.main()
