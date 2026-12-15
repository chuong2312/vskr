"""Cache vector nhúng: dựng lại chỉ mục chỉ nhúng đoạn mới, kết quả vẫn y hệt."""
import io
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from tests.test_integration import FakeEmbedder
from vskr.config import index_dir, load_config, video_dir
from vskr.retrieval import embedding_cache as ec
from vskr.retrieval import index as index_mod
from vskr.util import read_json, write_json


class CountingEmbedder(FakeEmbedder):
    """Ghi lại từng lần gọi ``encode_passages`` để đếm số chữ được nhúng."""

    def __init__(self):
        self.calls = []

    def encode_passages(self, texts):
        self.calls.append(list(texts))
        return super().encode_passages(texts)

    @property
    def encoded(self):
        return [t for call in self.calls for t in call]


class TestEmbeddingCache(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.cfg = load_config()
        self.cfg["paths"]["data_dir"] = str(self.tmp)
        self.cfg["chunk"].update(min_chars=5, contextual=False)
        self.cfg["embedding"] = {**self.cfg["embedding"], "cache": True}
        self.cfg["knowledge_graph"]["extract_relations"] = False
        self._video("v1", ["mở công cụ quản trị", "gõ lệnh tạo cơ sở dữ liệu"])

    def _video(self, vid, texts):
        vdir = video_dir(self.cfg, vid)
        write_json(vdir / "meta.json", {"video_id": vid, "title": vid, "duration": 60 * len(texts), "url": "u"})
        write_json(vdir / "transcript.json", {"segments": [
            {"start": 60 * i, "end": 60 * i + 40, "text": t} for i, t in enumerate(texts)]})
        write_json(vdir / "scenes.json", {"scene_starts": [60 * i for i in range(len(texts))]})

    def _build(self, output_dir=None):
        emb = CountingEmbedder()
        with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            info = index_mod.build(self.cfg, emb, output_dir=output_dir)
        return info, emb, out.getvalue()

    def _vectors(self, idir=None):
        return np.load((idir or index_dir(self.cfg)) / "vectors.npy")

    def test_second_build_encodes_nothing(self):
        info1, emb1, _ = self._build()
        v1 = self._vectors()
        info2, emb2, out = self._build()
        self.assertEqual(len(emb1.encoded), 2)
        self.assertEqual(emb2.encoded, [])
        self.assertEqual(info2["embedding_cache"], {"enabled": True, "hits": 2, "computed": 0})
        self.assertIn("2 đoạn dùng lại", out)
        np.testing.assert_array_equal(self._vectors(), v1)

    def test_only_new_chunks_are_encoded(self):
        self._build()
        self._video("v2", ["một video mới hoàn toàn"])
        info, emb, _ = self._build()
        self.assertEqual(len(emb.encoded), 1)
        self.assertEqual(info["embedding_cache"], {"enabled": True, "hits": 2, "computed": 1})
        self.assertEqual(self._vectors().shape[0], 3)

    def test_namespace_change_reencodes_all(self):
        self._build()
        self.cfg["embedding"]["max_seq_length"] = 128
        _, emb, out = self._build()
        self.assertEqual(len(emb.encoded), 2)
        self.assertIn("bỏ cache", out)
        for key, value in (("passage_prefix", "passage: "), ("revision", "abc"), ("model", "model/khac")):
            with self.subTest(key=key):
                self._build()  # ghi lại cache cho cấu hình hiện tại
                self.cfg["embedding"][key] = value
                _, emb, _ = self._build()
                self.assertEqual(len(emb.encoded), 2)

    def test_edited_text_is_reencoded_even_with_same_prefix(self):
        self._video("v1", ["mở công cụ quản trị mạng", "gõ lệnh tạo cơ sở dữ liệu"])
        self._build()
        self._video("v1", ["mở công cụ quản trị máy chủ", "gõ lệnh tạo cơ sở dữ liệu"])
        info, emb, _ = self._build()
        self.assertEqual(len(emb.encoded), 1)
        self.assertIn("máy chủ", emb.encoded[0])
        self.assertEqual(info["embedding_cache"], {"enabled": True, "hits": 1, "computed": 1})

    def test_context_change_reencodes_chunk_with_same_text(self):
        self.cfg["chunk"]["contextual"] = True
        replies = {"a": "ngữ cảnh một"}
        def build():
            emb = CountingEmbedder()
            with mock.patch("vskr.qa.call_ollama", side_effect=lambda *a, **k: replies["a"]), \
                    mock.patch("sys.stdout", new_callable=io.StringIO):
                info = index_mod.build(self.cfg, emb)
            return info, emb
        build()
        _, emb = build()
        self.assertEqual(emb.encoded, [])
        # xoá cache ngữ cảnh và đổi câu ngữ cảnh: chữ đoạn (text) giữ nguyên, chữ nhúng đổi
        (index_dir(self.cfg) / "chunk_context.json").unlink()
        replies["a"] = "ngữ cảnh hai"
        info, emb = build()
        self.assertEqual(info["embedding_cache"]["computed"], 2)
        self.assertTrue(all("ngữ cảnh hai" in t for t in emb.encoded))

    def test_cache_written_after_index_files(self):
        order = []
        real_save = ec.save
        real_save_np = np.save
        with mock.patch.object(ec, "save", side_effect=lambda *a, **k: (order.append("cache"), real_save(*a, **k))), \
                mock.patch("numpy.save", side_effect=lambda *a, **k: (order.append("vectors"), real_save_np(*a, **k))):
            self._build()
        self.assertEqual(order, ["vectors", "cache"])

    def test_flag_off_removes_stale_cache(self):
        self._build()
        shutil.rmtree(video_dir(self.cfg, "v1"))
        self._video("v3", ["video khác hẳn"])
        self.cfg["embedding"]["cache"] = False
        _, _, out = self._build()
        self.assertFalse((index_dir(self.cfg) / ec.CACHE_FILE).exists())
        self.assertIn("đã xoá", out)

    def test_library_version_change_reencodes_all(self):
        self._build()
        with mock.patch.object(ec, "_library_version", return_value="999.0"):
            _, emb, _ = self._build()
        self.assertEqual(len(emb.encoded), 2)

    def test_no_fixed_tmp_file_left(self):
        self._build()
        self.assertEqual([p.name for p in index_dir(self.cfg).glob("vector_cache*")], [ec.CACHE_FILE])

    def test_batch_size_and_device_do_not_invalidate(self):
        self._build()
        self.cfg["embedding"]["batch_size"] = 99
        self.cfg["embedding"]["device"] = "cuda"
        _, emb, _ = self._build()
        self.assertEqual(emb.encoded, [])

    def test_removed_chunks_are_pruned(self):
        self._video("v2", ["video sẽ bị xoá đi"])
        self._build()
        path = index_dir(self.cfg) / ec.CACHE_FILE
        self.assertEqual(len(np.load(path, allow_pickle=False)["keys"]), 3)
        shutil.rmtree(video_dir(self.cfg, "v2"))
        _, emb, _ = self._build()
        self.assertEqual(emb.encoded, [])
        self.assertEqual(len(np.load(path, allow_pickle=False)["keys"]), 2)

    def test_corrupt_cache_recomputes_with_warning(self):
        self._build()
        (index_dir(self.cfg) / ec.CACHE_FILE).write_bytes(b"khong phai npz")
        info, emb, out = self._build()
        self.assertEqual(len(emb.encoded), 2)
        self.assertIn("CẢNH BÁO", out)
        self.assertEqual(info["embedding_cache"]["computed"], 2)
        # cache được ghi lại lành lặn
        _, emb3, _ = self._build()
        self.assertEqual(emb3.encoded, [])

    def test_flag_off_keeps_old_behaviour(self):
        self.cfg["embedding"]["cache"] = False
        info, emb, out = self._build()
        _, emb2, _ = self._build()
        self.assertEqual(len(emb2.encoded), 2)
        self.assertFalse((index_dir(self.cfg) / ec.CACHE_FILE).exists())
        self.assertEqual(info["embedding_cache"]["enabled"], False)
        self.assertNotIn("cache:", out)
        del self.cfg["embedding"]["cache"]  # thiếu khoá cũng là tắt
        self._build()
        self.assertFalse((index_dir(self.cfg) / ec.CACHE_FILE).exists())

    def test_vectors_follow_chunk_order_with_duplicates(self):
        # hai đoạn có chữ giống hệt nhau (khác video), xen giữa đoạn khác
        self._video("v1", ["lặp lại y hệt", "đoạn ở giữa khác hẳn"])
        self._video("v2", ["lặp lại y hệt"])
        self._build()
        _, emb, _ = self._build()
        self.assertEqual(emb.encoded, [])
        idx = index_mod.load(self.cfg)
        fake = FakeEmbedder()
        expected = np.stack([fake.encode_passages([index_mod.retrieval_text(c)])[0] for c in idx.chunks])
        np.testing.assert_allclose(idx.vectors, expected)
        # lần dựng đầu (chưa cache) với chữ trùng chỉ nhúng 1 lần cho mỗi chữ
        shutil.rmtree(index_dir(self.cfg))
        _, emb1, _ = self._build()
        self.assertEqual(len(emb1.encoded), len(set(emb1.encoded)))
        np.testing.assert_allclose(self._vectors(), expected)

    def test_staging_build_seeds_from_live_index(self):
        self._build()
        staging = self.tmp / "staging"
        info, emb, _ = self._build(output_dir=staging)
        self.assertEqual(emb.encoded, [])
        self.assertEqual(info["embedding_cache"]["hits"], 2)
        self.assertTrue((staging / ec.CACHE_FILE).is_file())
        np.testing.assert_array_equal(self._vectors(staging), self._vectors())

    def test_rebuild_index_swap_keeps_cache_in_live_dir(self):
        from vskr.api.handlers import jobs

        self._build()
        self._video("v2", ["đoạn thêm sau khi đã có chỉ mục"])
        emb = CountingEmbedder()
        emb.close = lambda: None
        with mock.patch("vskr.retrieval.embedder.Embedder", return_value=emb), \
                mock.patch("sys.stdout", new_callable=io.StringIO):
            info = jobs._rebuild_index(self.cfg)
        self.assertEqual(info["embedding_cache"]["computed"], 1)
        self.assertEqual(len(emb.encoded), 1)
        live = index_dir(self.cfg)
        self.assertEqual(len(np.load(live / ec.CACHE_FILE, allow_pickle=False)["keys"]), 3)
        self.assertEqual(read_json(live / "index_info.json")["chunk_count"], 3)


if __name__ == "__main__":
    unittest.main()
