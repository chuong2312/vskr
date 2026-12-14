"""Kiểm thử sao lưu dữ liệu (vskr.backup): chỉ dùng thư mục tạm, không đụng dữ liệu thật."""
import json
import os
import shutil
import sqlite3
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from vskr import backup


def _tao_db(path, wal=True):
    conn = sqlite3.connect(path)
    if wal:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA wal_autocheckpoint=0")
    conn.execute("CREATE TABLE t (v TEXT)")
    conn.commit()
    return conn


class BackupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.data = self.tmp / "data"
        (self.data / "videos" / "v1").mkdir(parents=True)
        (self.data / "videos" / "v1" / "transcript.json").write_text('{"a": 1}', encoding="utf-8")
        (self.data / "notes.txt").write_text("xin chào", encoding="utf-8")
        self.dest = self.tmp / "dest"
        self.dest.mkdir()
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.log = lambda *_: None

    def run_backup(self, **kw):
        kw.setdefault("repo_root", self.repo)
        kw.setdefault("log", self.log)
        return backup.create_backup(self.data, self.dest, **kw)

    def test_db_wal_chua_checkpoint_van_co_trong_ban_sao(self):
        conn = _tao_db(self.data / "accounts.sqlite3")
        conn.execute("INSERT INTO t VALUES ('da-commit')")
        conn.commit()
        self.assertTrue((self.data / "accounts.sqlite3-wal").stat().st_size > 0)
        try:
            out = self.run_backup()
        finally:
            conn.close()
        copy = sqlite3.connect(out / "data" / "accounts.sqlite3")
        self.addCleanup(copy.close)
        self.assertEqual(copy.execute("SELECT v FROM t").fetchall(), [("da-commit",)])
        self.assertFalse(list(out.rglob("*-wal")) + list(out.rglob("*-shm")))

    def test_manifest_va_verify_dung(self):
        out = self.run_backup()
        ok, lines = backup.verify_backup(out)
        self.assertTrue(ok, lines)
        manifest = (out / backup.MANIFEST).read_text(encoding="utf-8")
        self.assertIn("  data/notes.txt", manifest)
        info = json.loads((out / backup.INFO).read_text(encoding="utf-8"))
        self.assertEqual(info["tool"], backup.TOOL)
        self.assertEqual(info["file_count"], 2)
        self.assertEqual(oct(out.stat().st_mode & 0o777), "0o700")
        self.assertEqual(oct((out / "data" / "notes.txt").stat().st_mode & 0o777), "0o600")
        self.assertTrue((self.data / backup.STATE).is_file())

    def test_verify_phat_hien_byte_bi_lat(self):
        out = self.run_backup()
        f = out / "data" / "notes.txt"
        raw = bytearray(f.read_bytes())
        raw[0] ^= 0xFF
        f.write_bytes(bytes(raw))
        ok, lines = backup.verify_backup(out)
        self.assertFalse(ok)
        self.assertTrue(any("SAI HASH" in line for line in lines))

    def test_csdl_hong_lam_that_bai_va_khong_de_lai_thu_muc(self):
        (self.data / "accounts.sqlite3").write_bytes(b"day khong phai sqlite" * 200)
        with self.assertRaises((backup.BackupError, sqlite3.Error)):
            self.run_backup()
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_integrity_khac_ok_lam_that_bai(self):
        _tao_db(self.data / "a.sqlite3", wal=False).close()
        with mock.patch.object(backup, "_integrity", return_value="row 1 missing"):
            with self.assertRaises(backup.BackupError):
                self.run_backup()
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_env_mac_dinh_khong_chep_va_chep_khi_co_co(self):
        env = self.tmp / "thu.env"
        env.write_text("BI_MAT=1\n", encoding="utf-8")
        out = self.run_backup(env_path=None)
        self.assertFalse((out / "env").exists())
        time.sleep(1.1)
        out2 = self.run_backup(env_path=env)
        self.assertEqual((out2 / "env" / ".env").read_text(encoding="utf-8"), "BI_MAT=1\n")
        self.assertIn("env/.env", (out2 / backup.MANIFEST).read_text(encoding="utf-8"))
        self.assertEqual(oct((out2 / "env" / ".env").stat().st_mode & 0o777), "0o600")

    def test_keep_chi_xoa_thu_muc_do_cong_cu_tao(self):
        cu = []
        for i in range(3):
            d = self.dest / f"vskr-backup-2020010{i + 1}-000000"
            d.mkdir()
            (d / backup.INFO).write_text(json.dumps({"tool": backup.TOOL}), encoding="utf-8")
            cu.append(d)
        la = self.dest / "vskr-backup-20190101-000000"  # giống tên nhưng không có dấu công cụ
        la.mkdir()
        khac = self.dest / "anh-cua-toi"
        khac.mkdir()
        (khac / backup.INFO).write_text(json.dumps({"tool": backup.TOOL}), encoding="utf-8")
        moi = self.run_backup(keep=2)
        con_lai = {p.name for p in self.dest.iterdir()}
        self.assertEqual(con_lai, {cu[2].name, moi.name, la.name, khac.name})

    def test_dich_khong_hop_le_bi_tu_choi(self):
        trong_data = self.data / "bak"
        trong_data.mkdir()
        trong_repo = self.repo / "bak"
        trong_repo.mkdir()
        for dich in (trong_data, trong_repo, self.tmp / "khong-ton-tai"):
            with self.assertRaises(backup.BackupError):
                backup.create_backup(self.data, dich, repo_root=self.repo, log=self.log)

    def test_loi_giua_chung_khong_de_lai_thu_muc_hop_le(self):
        (self.data / "b.txt").write_text("b", encoding="utf-8")
        that = shutil.copy2
        goi = []

        def hong(src, dst, *a, **k):
            goi.append(src)
            if len(goi) == 2:
                raise OSError("đĩa đầy")
            return that(src, dst, *a, **k)

        with mock.patch.object(backup.shutil, "copy2", hong):
            with self.assertRaises(OSError):
                self.run_backup()
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_nối_cung_lan_hai_va_chep_thuong_khi_link_loi(self):
        lan1 = self.run_backup()
        time.sleep(1.1)
        lan2 = self.run_backup()
        a, b = lan1 / "data" / "notes.txt", lan2 / "data" / "notes.txt"
        self.assertTrue(os.path.samefile(a, b))
        self.assertEqual(json.loads((lan2 / backup.INFO).read_text(encoding="utf-8"))["linked_files"], 2)
        time.sleep(1.1)
        with mock.patch.object(backup.os, "link", side_effect=OSError("không hỗ trợ")):
            lan3 = self.run_backup()
        self.assertFalse(os.path.samefile(lan2 / "data" / "notes.txt", lan3 / "data" / "notes.txt"))
        self.assertEqual((lan3 / "data" / "notes.txt").read_text(encoding="utf-8"), "xin chào")
        self.assertTrue(backup.verify_backup(lan3)[0])

    def test_file_doi_noi_dung_khong_bi_noi_cung(self):
        lan1 = self.run_backup()
        (self.data / "notes.txt").write_text("đã sửa!!", encoding="utf-8")
        os.utime(self.data / "notes.txt", (time.time() + 100, time.time() + 100))
        time.sleep(1.1)
        lan2 = self.run_backup()
        self.assertEqual((lan2 / "data" / "notes.txt").read_text(encoding="utf-8"), "đã sửa!!")
        self.assertEqual((lan1 / "data" / "notes.txt").read_text(encoding="utf-8"), "xin chào")

    def test_doctor_bao_chua_sao_luu_va_qua_han(self):
        self.assertIn("CHƯA TỪNG", backup.last_backup_line(self.data))
        self.run_backup()
        self.assertNotIn("CẢNH BÁO", backup.last_backup_line(self.data))
        sau = datetime.now(timezone.utc) + timedelta(days=8)
        self.assertIn("CẢNH BÁO", backup.last_backup_line(self.data, now=sau))


if __name__ == "__main__":
    unittest.main()
