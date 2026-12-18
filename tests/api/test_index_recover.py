"""Khôi phục thư mục chỉ mục khi tiến trình chết giữa hai lệnh ``os.replace`` lúc thay chỉ mục."""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from vskr.api.handlers import jobs


class TestRecoverIndexDir(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.idir = self.root / "index"
        patcher = mock.patch.object(jobs, "index_dir", return_value=self.idir)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _make(self, name, marker="m"):
        path = self.root / name
        path.mkdir()
        (path / marker).write_text("x")
        return path

    def test_thieu_index_thi_dua_ban_sao_luu_moi_nhat_ve(self):
        old = self._make(".index.backup-cu", "cu")
        new = self._make(".index.backup-moi", "moi")
        os.utime(old, (time.time() - 100, time.time() - 100))
        staging = self._make(".index.staging-dang-do")
        jobs._recover_index_dir()
        self.assertTrue((self.idir / "moi").is_file())
        self.assertFalse(staging.exists())
        self.assertFalse(new.exists())

    def test_da_co_index_thi_khong_dung_vao_index_va_xoa_sao_luu_thua(self):
        self._make("index", "hien-tai")
        backup = self._make(".index.backup-thua")
        staging = self._make(".index.staging-thua")
        jobs._recover_index_dir()
        self.assertTrue((self.idir / "hien-tai").is_file())
        self.assertFalse(backup.exists())
        self.assertFalse(staging.exists())

    def test_khong_co_gi_thi_khong_loi(self):
        jobs._recover_index_dir()
        self.assertFalse(self.idir.exists())

    def test_restore_jobs_goi_khoi_phuc_va_khong_vo_khi_khoi_phuc_loi(self):
        with mock.patch.object(jobs, "_recover_index_dir", side_effect=OSError("hỏng")) as recover:
            jobs.restore_jobs()
        recover.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
