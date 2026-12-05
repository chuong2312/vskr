"""Lập chỉ mục với chunk.use_code_text: thêm chữ Qwen chép từ màn hình code vào đoạn theo thời gian."""
import io
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.test_integration import FakeEmbedder
from vskr.config import load_config, video_dir
from vskr.retrieval import index as index_mod
from vskr.retrieval.index import chunk_signature
from vskr.util import write_json


class TestCodeTextIndex(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.cfg = load_config()
        self.cfg["paths"]["data_dir"] = str(self.tmp)
        self.cfg["chunk"]["min_chars"] = 5
        self.cfg["knowledge_graph"]["extract_relations"] = False
        v1 = video_dir(self.cfg, "v1")
        write_json(v1 / "meta.json", {"video_id": "v1", "title": "SQL", "duration": 120, "url": "u"})
        write_json(v1 / "transcript.json", {"segments": [
            {"start": 0, "end": 40, "text": "mở SQL Server Management Studio"},
            {"start": 60, "end": 100, "text": "gõ lệnh tạo cơ sở dữ liệu mới"},
        ]})
        write_json(v1 / "scenes.json", {"scene_starts": [0, 60]})
        write_json(v1 / "code_text.diff.json", {"rows": [
            {"start": 60, "end": 100, "text": "CREATE DATABASE SQLDBQuery1", "type": "code", "lines": ["CREATE DATABASE SQLDBQuery1"]},
            {"start": 0, "end": 40, "text": "", "type": "code", "lines": [], "error": "không có ảnh đại diện"},
        ]})
        v2 = video_dir(self.cfg, "v2")
        write_json(v2 / "meta.json", {"video_id": "v2", "title": "Bài 2", "duration": 30, "url": "u"})
        write_json(v2 / "transcript.json", {"segments": [{"start": 0, "end": 20, "text": "bài hai nói về bộ nhớ ảo"}]})

    def _build(self, **chunk):
        self.cfg["chunk"].update(chunk)
        with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            info = index_mod.build(self.cfg, FakeEmbedder())
        return info, index_mod.load(self.cfg), out.getvalue()

    def test_models_yaml_enables_code_text(self):
        # Chủ dự án bật chữ code ngày 2026-12-05 (DECISIONS): thay EasyOCR bằng chữ Qwen trên màn hình code.
        self.assertTrue(self.cfg["chunk"]["use_code_text"])
        self.assertTrue(self.cfg["chunk"]["code_text_replaces_ocr"])

    def test_code_text_can_be_turned_off(self):
        info, idx, _log = self._build(use_code_text=False)
        self.assertEqual(info["code_text"], {})
        self.assertFalse(any("SQLDBQuery1" in c["text"] for c in idx.chunks))

    def test_code_text_joins_the_chunk_of_its_time_span(self):
        info, idx, log = self._build(use_code_text=True, code_text_method="diff")
        self.assertEqual(info["code_text"], {"v1": 1, "v2": 0})  # bỏ dòng rỗng (nhóm bị lỗi)
        chunk = next(c for c in idx.chunks if c["video_id"] == "v1" and c["start"] >= 60)
        self.assertIn("[Trên màn hình] CREATE DATABASE SQLDBQuery1", chunk["text"])
        self.assertIn("code", chunk["source_types"])
        self.assertNotIn("SQLDBQuery1", next(c for c in idx.chunks if c["video_id"] == "v1" and c["start"] < 60)["text"])
        self.assertIn("v2: chưa có code_text.diff.json", log)

    def test_code_text_can_replace_easyocr_only_on_code_screens(self):
        v1 = video_dir(self.cfg, "v1")
        write_json(v1 / "screen_text.json", [
            {"start": 65, "end": 95, "text": "CREAIE DATABASE SQLDBQuerv1", "type": "ocr"},  # EasyOCR đọc sai trên màn hình code
            {"start": 5, "end": 30, "text": "Microsoft SQL Server Management Studio", "type": "ocr"},  # ngoài nhóm code: giữ
        ])
        _info, idx, _log = self._build(use_code_text=True, code_text_method="diff", code_text_replaces_ocr=True,
                                       use_screen_text=True)
        text = " ".join(c["text"] for c in idx.chunks if c["video_id"] == "v1")
        self.assertNotIn("CREAIE", text)
        self.assertIn("CREATE DATABASE SQLDBQuery1", text)
        self.assertIn("Microsoft SQL Server Management Studio", text)

    def test_replace_has_no_effect_without_code_text(self):
        v1 = video_dir(self.cfg, "v1")
        write_json(v1 / "screen_text.json", [{"start": 65, "end": 95, "text": "CREAIE DATABASE", "type": "ocr"}])
        (v1 / "code_text.diff.json").unlink()
        for chunk in ({"use_code_text": False, "code_text_replaces_ocr": True},  # replaces bật nhưng chữ code tắt
                      {"use_code_text": True, "code_text_method": "diff", "code_text_replaces_ocr": True}):  # thiếu file
            with self.subTest(chunk=chunk):
                _info, idx, _log = self._build(use_screen_text=True, **chunk)
                self.assertIn("CREAIE DATABASE", " ".join(c["text"] for c in idx.chunks))

    def test_invalid_method_is_refused(self):
        with self.assertRaises(ValueError):
            self._build(use_code_text=True, code_text_method="abc")

    def test_signature_ignores_the_method_while_off(self):
        old = {"window_s": 50, "overlap_s": 10, "min_chars": 20}
        off = dict(old, mode="scene", use_code_text=False, code_text_method="diff")
        on = dict(off, use_code_text=True)
        self.assertEqual(chunk_signature(old), chunk_signature(off))  # chỉ mục cũ vẫn nạp được
        self.assertEqual(chunk_signature(off), chunk_signature(dict(off, code_text_method="knn")))
        self.assertNotEqual(chunk_signature(on), chunk_signature(off))
        self.assertNotEqual(chunk_signature(on), chunk_signature(dict(on, code_text_method="knn")))
        self.assertNotEqual(chunk_signature(on), chunk_signature(dict(on, code_text_replaces_ocr=True)))
        self.assertEqual(chunk_signature(off), chunk_signature(dict(off, code_text_replaces_ocr=True)))
        legacy_on = {k: v for k, v in on.items() if k != "code_text_replaces_ocr"}
        self.assertEqual(chunk_signature(legacy_on), chunk_signature(dict(on, code_text_replaces_ocr=False)))


if __name__ == "__main__":
    unittest.main()
