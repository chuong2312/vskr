"""Nạp lại chỉ mục phải báo đúng kết quả thật, và khôi phục thư mục chỉ mục sau khi tiến trình chết giữa lúc thay."""

import unittest
from unittest import mock

from fastapi import HTTPException

from vskr.api import admin, handlers
from vskr.api.handlers import jobs, library, runtime


class _FakeService:
    def __init__(self, cfg):
        pass

    def start_overview_warmup(self):
        pass


class TestInitServiceResult(unittest.TestCase):
    def setUp(self):
        self.old = _FakeService({})
        patcher = mock.patch.dict(runtime.state, {"service": self.old, "error": None, "failed_at": 0.0})
        patcher.start()
        self.addCleanup(patcher.stop)
        for target in ("migrate_legacy_guest_owners",):
            p = mock.patch.object(runtime.accounts, target)
            p.start()
            self.addCleanup(p.stop)

    def test_nap_loi_tra_false_va_giu_service_cu(self):
        with mock.patch("vskr.service.Service", side_effect=RuntimeError("hỏng")):
            self.assertIs(runtime._init_service(force=True), False)
        self.assertIs(runtime.state["service"], self.old)
        self.assertIn("hỏng", runtime.state["error"])

    def test_nap_thanh_cong_tra_true_va_xoa_loi(self):
        runtime.state["error"] = "RuntimeError: cũ"
        with mock.patch("vskr.service.Service", _FakeService):
            self.assertIs(runtime._init_service(force=True), True)
        self.assertIsNot(runtime.state["service"], self.old)
        self.assertIsNone(runtime.state["error"])


class TestCallersHandleFailure(unittest.TestCase):
    def test_job_nap_loi_ket_thuc_o_trang_thai_loi(self):
        job_id = "job-reload"
        source = {"kind": "document", "path": "/khong/co", "document_id": "d1"}
        with mock.patch.dict(runtime._jobs, {job_id: {"job_id": job_id, "status": "queued"}}), \
                mock.patch.object(jobs.job_store, "save_job"), \
                mock.patch.object(jobs.audit, "write_event") as audit_event, \
                mock.patch("vskr.pipeline.documents.ingest_document", return_value={"document_id": "d1", "title": "T"}), \
                mock.patch.object(jobs, "write_json"), \
                mock.patch.object(jobs, "_rebuild_index", return_value={}), \
                mock.patch.object(jobs, "_init_service", return_value=False), \
                mock.patch.dict(runtime.state, {"service": object(), "error": "RuntimeError: hỏng"}):
            jobs._process_ingest_job(job_id, source)
            job = dict(runtime._jobs[job_id])
        self.assertEqual(job["status"], "error")
        self.assertIn("khởi động lại server", job["message"])
        self.assertNotIn("sẵn sàng để hỏi đáp", job["message"])
        self.assertEqual(audit_event.call_args.kwargs.get("result"), "error")

    def test_xoa_khi_nap_loi_van_thanh_cong_kem_canh_bao(self):
        with mock.patch.object(library, "_rebuild_index"), \
                mock.patch.object(library, "_init_service", return_value=False), \
                mock.patch.dict(runtime.state, {"error": "RuntimeError: hỏng"}):
            warning = library._rebuild_or_clear()
        self.assertTrue(warning)

    def test_xoa_nap_ok_khong_canh_bao(self):
        with mock.patch.object(library, "_rebuild_index"), mock.patch.object(library, "_init_service", return_value=True):
            self.assertFalse(library._rebuild_or_clear())

    def test_reload_loi_ghi_audit_error_va_bao_loi(self):
        with mock.patch.object(handlers.runtime, "_init_service", return_value=False), \
                mock.patch.object(handlers.runtime, "admin_status", return_value={"ready": True, "error": {"type": "X"}}), \
                mock.patch.object(admin.audit, "write_event") as audit_event:
            with self.assertRaises(HTTPException) as ctx:
                admin.reload_index()
        self.assertEqual(audit_event.call_args.kwargs.get("result"), "error")
        self.assertGreaterEqual(ctx.exception.status_code, 500)

    def test_reload_ok_ghi_audit_success(self):
        with mock.patch.object(handlers.runtime, "_init_service", return_value=True), \
                mock.patch.object(handlers.runtime, "admin_status", return_value={"ready": True, "error": None}), \
                mock.patch.object(admin.audit, "write_event") as audit_event:
            result = admin.reload_index()
        self.assertTrue(result["ready"])
        self.assertEqual(audit_event.call_args.kwargs.get("result"), "success")


if __name__ == "__main__":
    unittest.main()
