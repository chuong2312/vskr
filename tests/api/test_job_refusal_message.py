"""Job tải video bị YouTube chặn: người học thấy lời giải thích tiếng Việt (``/api/my/jobs`` dùng ``list_jobs``) thay
cho "Tác vụ thất bại. Xem nhật ký máy chủ.", admin vẫn có loại lỗi và chi tiết đã làm sạch.

Có cả trường hợp ngược: lỗi khác vẫn hiện câu chung, không lộ chi tiết lỗi trong ``message``.
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from yt_dlp.utils import DownloadError

from vskr.access import audit
from vskr.config import load_config
from vskr.api import handlers
from vskr.api.handlers import job_store

BOT = "ERROR: [youtube] WoVgH33LWfM: Sign in to confirm you’re not a bot. Use --cookies for the authentication."


class TestJobRefusalMessage(unittest.TestCase):
    def run_job(self, error):
        jobs = {"job1": {"job_id": "job1", "status": "queued", "owner_id": "learner-a", "title": "Bài 1"}}
        with tempfile.TemporaryDirectory() as temp_dir, \
                mock.patch.object(handlers.jobs, "load_config", return_value={"paths": {"data_dir": temp_dir}}), \
                mock.patch.object(handlers.jobs, "ingest", side_effect=error), \
                mock.patch.object(audit, "write_event"), mock.patch.object(job_store, "save_job"), \
                mock.patch.dict(handlers.runtime._jobs, jobs, clear=True), \
                self.assertLogs(level="ERROR"):
            handlers.jobs._process_ingest_job("job1", {"kind": "url", "url": "https://youtube.com/watch?v=WoVgH33LWfM"})
            raw = dict(handlers.runtime._jobs["job1"])
            listed = handlers.jobs.list_jobs(100, owner_id="learner-a")[0]
            single = handlers.jobs.get_job("job1")
        return raw, listed, single

    def test_youtube_block_is_explained_to_the_learner(self):
        raw, listed, single = self.run_job(DownloadError(BOT))
        self.assertEqual(raw["_error"], job_store.SOURCE_REFUSED_ERROR)
        for view in (listed, single):
            self.assertTrue(view["message"].startswith("YouTube đang chặn tải tự động"), view["message"])
            self.assertIn("Tải tệp lên", view["message"])
            self.assertEqual(view["error_type"], job_store.SOURCE_REFUSED_ERROR)
            self.assertIn("not a bot", view["error_detail"])  # admin vẫn thấy lỗi gốc đã làm sạch

    def test_other_failures_keep_the_generic_message(self):
        raw, listed, single = self.run_job(RuntimeError("ffmpeg lỗi /srv/secret/video.mp4"))
        self.assertEqual(raw["_error"], "RuntimeError")
        for view in (listed, single):
            self.assertEqual(view["message"], "Tác vụ thất bại. Xem nhật ký máy chủ.")
        self.assertNotIn("/srv/secret", listed["error_detail"])

    def run_document_job(self, pages, max_pages):
        """Job tài liệu thật (PDF ``pages`` trang) với ``ingest.document_limits.max_pages`` = ``max_pages``."""
        import pymupdf

        jobs = {"job2": {"job_id": "job2", "status": "queued", "owner_id": "learner-a", "title": "Giáo trình"}}
        with tempfile.TemporaryDirectory() as temp_dir:
            pdf_path = Path(temp_dir) / "upload-bi-mat.pdf"
            doc = pymupdf.open()
            for i in range(pages):
                doc.new_page().insert_text((72, 72), f"Trang {i + 1}")
            doc.save(pdf_path)
            doc.close()
            limits = {**load_config()["ingest"]["document_limits"], "max_pages": max_pages}
            cfg = {"paths": {"data_dir": temp_dir}, "ingest": {"document_limits": limits}}
            with mock.patch.object(handlers.jobs, "load_config", return_value=cfg), \
                    mock.patch.object(audit, "write_event"), mock.patch.object(job_store, "save_job"), \
                    mock.patch.dict(handlers.runtime._jobs, jobs, clear=True), \
                    self.assertLogs(level="ERROR"):
                handlers.jobs._process_ingest_job("job2", {"kind": "document", "path": str(pdf_path),
                                                            "document_id": "doc-giao-trinh"})
                raw = dict(handlers.runtime._jobs["job2"])
                listed = handlers.jobs.list_jobs(100, owner_id="learner-a")[0]
                single = handlers.jobs.get_job("job2")
            self.assertFalse((Path(temp_dir) / "documents" / "doc-giao-trinh").exists())
        return raw, listed, single

    def test_document_over_limit_is_explained_to_the_learner(self):
        raw, listed, single = self.run_document_job(pages=3, max_pages=2)
        self.assertEqual(raw["_error"], "DocumentLimitError")
        for view in (listed, single):
            self.assertEqual(view["message"], "Tệp PDF có 3 trang, vượt giới hạn 2 trang; hãy tách nhỏ tài liệu.")
            self.assertNotIn("upload-bi-mat", view["message"])  # không lộ tên hay đường dẫn tệp tạm
            self.assertEqual(view["error_type"], "DocumentLimitError")

    def test_admin_library_label_uses_the_explanation(self):
        job = {"job_id": "job1", "status": "error", "video_id": "vid1", "message": "YouTube đang chặn tải tự động.",
               "_error": job_store.SOURCE_REFUSED_ERROR}
        with mock.patch.dict(handlers.runtime._jobs, {"job1": job}, clear=True):
            status = handlers.library._video_status({"video_id": "vid1"})
        self.assertEqual(status["label"], "YouTube đang chặn tải tự động.")
        job["_error"] = "RuntimeError"
        with mock.patch.dict(handlers.runtime._jobs, {"job1": job}, clear=True):
            status = handlers.library._video_status({"video_id": "vid1"})
        self.assertEqual(status["label"], "Tác vụ thất bại. Xem nhật ký máy chủ.")

    def test_explanation_survives_a_server_restart(self):
        job = {"job_id": "job1", "status": "error", "phase": "error", "owner_id": "learner-a",
               "message": "YouTube đang chặn tải tự động.", "_error": job_store.SOURCE_REFUSED_ERROR,
               "_error_detail": BOT, "created_at": "2026-12-14T00:00:00+00:00"}
        with tempfile.TemporaryDirectory() as temp_dir, \
                mock.patch.dict(os.environ, {"VSKR__PATHS__DATA_DIR": temp_dir, "VSKR__JOBS__KEEP_DONE_DAYS": "null"}), \
                mock.patch.dict(handlers.runtime._jobs, {}, clear=True):
            job_store.save_job(job)
            handlers.runtime._jobs.clear()  # giả lập khởi động lại: RAM trống, chỉ còn bản ghi trong SQLite
            self.assertEqual(handlers.jobs.restore_jobs(), 1)
            listed = handlers.jobs.list_jobs(100, owner_id="learner-a")[0]
        self.assertEqual(listed["message"], "YouTube đang chặn tải tự động.")
        self.assertEqual(listed["error_type"], job_store.SOURCE_REFUSED_ERROR)


if __name__ == "__main__":
    unittest.main()
