"""Ingest phải ghi ``meta.json`` đúng quyền xem ngay lần ghi đầu tiên (không có khe public rồi mới đổi private)."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from vskr.config import load_config
from vskr.pipeline import ingest as ingest_mod
from vskr.pipeline.documents import ingest_document


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


class TestIngestFileOwnerMeta(unittest.TestCase):
    def _run(self, **kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = {"paths": {"data_dir": tmp}, "ingest": {"max_duration_s": 3600}}
            src = Path(tmp) / "up.mp4"
            src.write_bytes(b"x")
            with mock.patch.object(ingest_mod, "probe_duration", return_value=10.0), \
                    mock.patch.object(ingest_mod, "_extract_audio"):
                ingest_mod.ingest_file(src, cfg, "vid1", title="Bài 1", **kwargs)
            return _read(Path(tmp) / "videos" / "vid1" / "meta.json")

    def test_owner_is_private_immediately(self):
        saved = self._run(owner_id="learner-a", project_id="p1")
        self.assertEqual(saved["visibility"], "private")
        self.assertEqual(saved["owner_id"], "learner-a")
        self.assertEqual(saved["project_id"], "p1")

    def test_without_owner_stays_public(self):
        saved = self._run()
        self.assertEqual(saved["visibility"], "public")
        self.assertNotIn("owner_id", saved)
        self.assertNotIn("project_id", saved)


class TestIngestUrlOwnerMeta(unittest.TestCase):
    def _run(self, **kwargs):
        class FakeYdl:
            def __init__(self, opts):
                self.opts = opts

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def extract_info(self, url, download=True):
                info = {"id": "abc", "title": "T", "uploader": "U", "duration": 10, "webpage_url": url}
                if download:
                    info["requested_downloads"] = [{"filepath": str(Path(self.opts["outtmpl"]).parent / "source.mp4")}]
                return info

        with tempfile.TemporaryDirectory() as tmp:
            cfg = {"paths": {"data_dir": tmp}, "ingest": {"max_duration_s": 3600, "max_upload_bytes": 10**9}}
            with mock.patch("vskr.pipeline.safe_ytdlp.make_safe_youtube_dl", return_value=FakeYdl), \
                    mock.patch.object(ingest_mod, "ytdlp_js_runtimes", return_value=None), \
                    mock.patch.object(ingest_mod, "_extract_audio"):
                ingest_mod.ingest("https://youtube.com/watch?v=abc", cfg, with_video=True, **kwargs)
            return _read(Path(tmp) / "videos" / "abc" / "meta.json")

    def test_owner_is_private_immediately(self):
        saved = self._run(owner_id="g:guest-a", project_id="p2")
        self.assertEqual(saved["visibility"], "private")
        self.assertEqual(saved["owner_id"], "g:guest-a")
        self.assertEqual(saved["project_id"], "p2")

    def test_without_owner_stays_public(self):
        saved = self._run()
        self.assertEqual(saved["visibility"], "public")
        self.assertNotIn("owner_id", saved)


class TestIngestDocumentOwnerMeta(unittest.TestCase):
    def _run(self, **kwargs):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = {"paths": {"data_dir": tmp},
                   "ingest": {"document_limits": load_config()["ingest"]["document_limits"]}}
            src = Path(tmp) / "a.md"
            src.write_text("Đoạn một.\n\nĐoạn hai.", encoding="utf-8")
            ingest_document(src, cfg, document_id="doc1", **kwargs)
            return _read(Path(tmp) / "documents" / "doc1" / "meta.json")

    def test_owner_is_private_immediately(self):
        saved = self._run(owner_id="learner-a", project_id="p3")
        self.assertEqual(saved["visibility"], "private")
        self.assertEqual(saved["owner_id"], "learner-a")
        self.assertEqual(saved["project_id"], "p3")

    def test_without_owner_stays_public(self):
        saved = self._run()
        self.assertEqual(saved["visibility"], "public")
        self.assertNotIn("owner_id", saved)


if __name__ == "__main__":
    unittest.main()
