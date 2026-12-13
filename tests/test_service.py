"""Service từ chối chỉ mục được dựng bằng model nhúng khác với cấu hình hiện tại."""
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from vskr.config import load_config


class TestIndexEmbeddingMismatch(unittest.TestCase):
    def test_service_refuses_stale_index(self):
        from tests.test_integration import FakeEmbedder
        from vskr.retrieval import index as index_mod
        from vskr.config import video_dir
        from vskr.service import Service
        from vskr.util import write_json

        tmp = Path(tempfile.mkdtemp())
        try:
            cfg = load_config()
            cfg["paths"]["data_dir"] = str(tmp)
            vd = video_dir(cfg, "v")
            write_json(vd / "meta.json", {"video_id": "v", "title": "T", "duration": 60, "url": "u"})
            write_json(vd / "transcript.json", {"segments": [{"start": 0, "end": 30, "text": "nội dung đủ dài để thành chunk"}]})
            cfg["chunk"]["min_chars"] = 5
            index_mod.build(cfg, FakeEmbedder())
            cfg["embedding"] = dict(cfg["embedding"], model="intfloat/multilingual-e5-small")  # đổi model mà chưa index lại
            with mock.patch("vskr.service.Embedder", return_value=FakeEmbedder()):
                with self.assertRaises(RuntimeError) as cm:
                    Service(cfg)
            self.assertIn("index", str(cm.exception))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_service_refuses_index_built_with_another_revision(self):
        from tests.test_integration import FakeEmbedder
        from vskr.retrieval import index as index_mod
        from vskr.config import video_dir
        from vskr.service import Service
        from vskr.util import write_json

        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        cfg = load_config()
        cfg["paths"]["data_dir"] = str(tmp)
        cfg["chunk"]["min_chars"] = 5
        cfg["chunk"]["contextual"] = False
        cfg["knowledge_graph"]["extract_relations"] = False
        vd = video_dir(cfg, "v")
        write_json(vd / "meta.json", {"video_id": "v", "title": "T", "duration": 60, "url": "u"})
        write_json(vd / "transcript.json", {"segments": [{"start": 0, "end": 30, "text": "nội dung đủ dài để thành chunk"}]})
        cfg["embedding"] = dict(cfg["embedding"], revision="aaa")
        index_mod.build(cfg, FakeEmbedder())
        cfg["embedding"] = dict(cfg["embedding"], revision="bbb")  # cùng tên model, khác bản đã ghim
        with mock.patch("vskr.service.Embedder", return_value=FakeEmbedder()):
            with self.assertRaises(RuntimeError) as cm:
                Service(cfg)
        self.assertIn("vskr index", str(cm.exception))

    def test_unpinned_index_still_loads_without_revision(self):
        """Chỉ mục dựng trước khi có khoá revision vẫn nạp được khi cấu hình không ghim (kể cả revision rỗng)."""
        from tests.test_integration import FakeEmbedder
        from vskr.retrieval import index as index_mod
        from vskr.config import video_dir
        from vskr.service import Service
        from vskr.util import write_json

        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        cfg = load_config()
        cfg["paths"]["data_dir"] = str(tmp)
        cfg["chunk"]["min_chars"] = 5
        cfg["chunk"]["contextual"] = False
        cfg["knowledge_graph"]["extract_relations"] = False
        vd = video_dir(cfg, "v")
        write_json(vd / "meta.json", {"video_id": "v", "title": "T", "duration": 60, "url": "u"})
        write_json(vd / "transcript.json", {"segments": [{"start": 0, "end": 30, "text": "nội dung đủ dài để thành chunk"}]})
        cfg["embedding"] = {k: v for k, v in cfg["embedding"].items() if k != "revision"}
        index_mod.build(cfg, FakeEmbedder())
        for revision in (None, ""):
            run_cfg = dict(cfg, embedding=dict(cfg["embedding"], revision=revision))
            with mock.patch("vskr.service.Embedder", return_value=FakeEmbedder()):
                self.assertEqual(len(Service(run_cfg).index.chunks), 1)


class TestEmbedderRevision(unittest.TestCase):
    """Embedder truyền ``revision`` cho sentence-transformers khi cấu hình có ghim, không truyền khi bỏ trống."""

    def _kwargs(self, ecfg):
        from vskr.retrieval.embedder import Embedder

        with mock.patch("sentence_transformers.SentenceTransformer") as st:
            Embedder(ecfg)
        return st.call_args.kwargs

    def test_pinned_revision_is_passed(self):
        kwargs = self._kwargs({"model": "BAAI/bge-m3", "revision": "abc123", "device": "cpu"})
        self.assertEqual(kwargs.get("revision"), "abc123")

    def test_no_revision_keeps_old_behaviour(self):
        kwargs = self._kwargs({"model": "intfloat/multilingual-e5-small", "device": "cpu"})
        self.assertNotIn("revision", kwargs)


class TestIndexChunkCompatibility(unittest.TestCase):
    """Chỉ mục dựng trước khi có chunk.mode vẫn nạp được; đổi sang chia theo slide thì phải lập lại chỉ mục."""

    def setUp(self):
        from tests.test_integration import FakeEmbedder
        from vskr.config import video_dir
        from vskr.retrieval import index as index_mod
        from vskr.util import read_json, write_json

        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.cfg = load_config()
        self.cfg["paths"]["data_dir"] = str(self.tmp)
        self.cfg["chunk"]["min_chars"] = 5
        self.cfg["knowledge_graph"]["extract_relations"] = False
        vd = video_dir(self.cfg, "v")
        write_json(vd / "meta.json", {"video_id": "v", "title": "T", "duration": 60, "url": "u"})
        write_json(vd / "transcript.json", {"segments": [{"start": 0, "end": 30, "text": "nội dung đủ dài để thành chunk"}]})
        index_mod.build(self.cfg, FakeEmbedder())
        info_path = self.tmp / "index" / "index_info.json"
        info = read_json(info_path)
        for key in ("mode", "slide_method", "slide_unit", "slide_window_s"):
            info["chunk"].pop(key)  # giống chỉ mục dựng bằng bản code cũ
        write_json(info_path, info)
        self.embedder = FakeEmbedder()

    def _service(self, cfg):
        from vskr.service import Service

        with mock.patch("vskr.service.Embedder", return_value=self.embedder):
            return Service(cfg)

    def test_old_index_loads_with_the_scene_default(self):
        self.assertEqual(len(self._service(self.cfg).index.chunks), 1)

    def test_switching_to_slide_mode_needs_a_new_index(self):
        self.cfg["chunk"]["mode"] = "slide"
        with self.assertRaises(RuntimeError) as cm:
            self._service(self.cfg)
        self.assertIn("vskr index", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
