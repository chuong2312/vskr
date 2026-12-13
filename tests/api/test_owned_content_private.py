"""Nội dung mới do người học/khách tải lên phải là ``private`` (chỉ chủ sở hữu thấy) cho tới khi admin duyệt.

``ingest``/``ingest_file``/``ingest_document`` ghi ``visibility: public`` (dùng cho học liệu admin nạp bằng CLI);
job có ``owner_id`` phải đổi thành ``private``, nếu không video của người học hiện cho mọi người (lỗi có từ 2026-11-19).
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from vskr.access import audit
from vskr.access.visibility import is_visible
from vskr.api import handlers
from vskr.api.handlers import job_store


class TestOwnedContentIsPrivate(unittest.TestCase):
    def _run(self, temp_dir, source, patches):
        cfg = {"paths": {"data_dir": temp_dir}, "ocr": {"enabled": False}, "vlm": {"enabled": False},
               "code_text": {"ingest": False}}
        with mock.patch.object(handlers.jobs, "load_config", return_value=cfg), \
                mock.patch("vskr.pipeline.frames.detect_scenes_only", return_value={"detection_status": "ok"}), \
                mock.patch("vskr.pipeline.asr.run", side_effect=lambda _c, ids, progress=None: Path(
                    temp_dir, "videos", ids[0], "transcript.json").write_text("[]", encoding="utf-8")), \
                mock.patch.object(handlers.jobs, "_rebuild_index"), \
                mock.patch.object(handlers.jobs, "_init_service"), \
                mock.patch.object(handlers.jobs, "_update_job"), \
                mock.patch.object(audit, "write_event"), mock.patch.object(job_store, "save_job"), \
                mock.patch.dict(handlers.runtime.state, {"service": object(), "error": None}), \
                mock.patch.dict(handlers.runtime._jobs, {"job1": {"job_id": "job1", "status": "queued"}}):
            for patch in patches:
                patch.start()
            try:
                handlers.jobs._process_ingest_job("job1", source)
            finally:
                for patch in patches:
                    patch.stop()

    def test_owned_video_upload_is_private(self):
        meta = {"video_id": "vid1", "title": "Bài 1", "has_video_file": False, "visibility": "public"}
        for owner, expected in (("learner-a", "private"), (None, "public")):
            with tempfile.TemporaryDirectory() as temp_dir:
                Path(temp_dir, "videos", "vid1").mkdir(parents=True)
                source = {"kind": "file", "path": str(Path(temp_dir) / "up.mp4"), "video_id": "vid1", "title": "Bài 1"}
                if owner:
                    source["owner_id"] = owner
                self._run(temp_dir, source, [mock.patch.object(handlers.jobs, "ingest_file", return_value=dict(meta))])
                saved = json.loads(Path(temp_dir, "videos", "vid1", "meta.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["visibility"], expected, owner)
            if owner:
                self.assertFalse(is_visible(saved, "learner-b"))
                self.assertTrue(is_visible(saved, owner))

    def test_owned_document_upload_is_private(self):
        meta = {"document_id": "doc1", "title": "Tài liệu", "visibility": "public"}
        with tempfile.TemporaryDirectory() as temp_dir:
            Path(temp_dir, "documents", "doc1").mkdir(parents=True)
            source = {"kind": "document", "path": str(Path(temp_dir) / "a.md"), "document_id": "doc1",
                      "owner_id": "g:guest-a"}
            self._run(temp_dir, source, [mock.patch("vskr.pipeline.documents.ingest_document", return_value=dict(meta))])
            saved = json.loads(Path(temp_dir, "documents", "doc1", "meta.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["visibility"], "private")
        self.assertFalse(is_visible(saved, "learner-b"))


if __name__ == "__main__":
    unittest.main()
