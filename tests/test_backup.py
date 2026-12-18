"""Kiểm thử sao lưu dữ liệu (vskr.backup): chỉ dùng thư mục tạm, không đụng dữ liệu thật."""
import json
import os
import shutil
import sqlite3
import tempfile
import threading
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
        cu = time.time() - 3600  # mtime đủ cũ để không bị coi là "vừa sửa" (racy)
        for f in self.data.rglob("*.*"):
            os.utime(f, (cu, cu))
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

    def _chmod_khong_tac_dung(self):
        """Giả lập ổ Windows /mnt/* chưa bật metadata: chmod không giữ được quyền, file luôn hiện 0777."""
        real_chmod = os.chmod
        return mock.patch.object(backup.os, "chmod", side_effect=lambda path, _mode, **kw: real_chmod(path, 0o777, **kw))

    def test_env_bi_tu_choi_khi_dich_khong_giu_quyen_0600(self):
        env = self.tmp / "thu.env"
        env.write_text("BI_MAT=1\n", encoding="utf-8")
        with self._chmod_khong_tac_dung(), \
                mock.patch.object(backup.shutil, "copy2", wraps=shutil.copy2) as copy2, \
                self.assertRaises(backup.BackupError) as raised:
            self.run_backup(env_path=env)
        copy2.assert_not_called()  # bị chặn từ bước thử quyền, trước khi chép bất cứ file nào
        self.assertIn("/etc/wsl.conf", str(raised.exception))
        self.assertIn("metadata", str(raised.exception))
        self.assertEqual(list(self.dest.iterdir()), [])  # không ghi gì, kể cả file thử quyền
        self.assertEqual(list(self.dest.rglob(".env")), [])

    def test_khong_kem_env_van_sao_luu_duoc_tren_o_khong_giu_quyen(self):
        with self._chmod_khong_tac_dung():
            out = self.run_backup(env_path=None)
        self.assertTrue((out / "data" / "notes.txt").is_file())

    def test_env_kiem_lai_quyen_sau_khi_chep(self):
        """Lớp chặn thứ hai: kể cả khi file thử qua được, .env chép xong mà không phải 0600 thì huỷ cả bản sao."""
        env = self.tmp / "thu.env"
        env.write_text("BI_MAT=1\n", encoding="utf-8")
        with mock.patch.object(backup, "_keeps_private_mode", return_value=True), \
                self._chmod_khong_tac_dung(), self.assertRaises(backup.BackupError):
            self.run_backup(env_path=env)
        self.assertEqual(list(self.dest.iterdir()), [])
        self.assertEqual(list(self.dest.rglob(".env")), [])

    def test_env_thanh_cong_khong_de_lai_file_thu_quyen(self):
        env = self.tmp / "thu.env"
        env.write_text("BI_MAT=1\n", encoding="utf-8")
        out = self.run_backup(env_path=env)
        self.assertEqual(oct((out / "env" / ".env").stat().st_mode & 0o777), "0o600")
        self.assertEqual([p.name for p in self.dest.iterdir()], [out.name])

    def test_keep_chi_xoa_thu_muc_do_cong_cu_tao(self):
        cu = []
        for i in range(3):
            d = self.dest / f"vskr-backup-2020010{i + 1}-000000"
            d.mkdir()
            (d / backup.INFO).write_text(json.dumps({"tool": backup.TOOL, "created_at": f"2020-01-0{i + 1}T00:00:00+00:00"}), encoding="utf-8")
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
            with self.assertRaises(backup.BackupError):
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

    def _bak_gia(self, ten, created_at, tool=backup.TOOL):
        d = self.dest / ten
        d.mkdir()
        (d / backup.INFO).write_text(json.dumps({"tool": tool, "created_at": created_at}), encoding="utf-8")
        return d

    def test_keep_khong_bao_gio_xoa_ban_vua_tao(self):
        tuong_lai = self._bak_gia("vskr-backup-29990101-000000", "2999-01-01T00:00:00+00:00")
        moi = self.run_backup(keep=1)
        self.assertTrue(moi.is_dir())
        self.assertTrue(tuong_lai.is_dir())  # mới nhất theo created_at nên được giữ; bản vừa tạo vẫn không bị xoá

    def test_keep_khong_dong_vao_symlink_hay_ten_la(self):
        that = self.tmp / "ngoai"
        that.mkdir()
        (that / backup.INFO).write_text(json.dumps({"tool": backup.TOOL, "created_at": "2000-01-01T00:00:00+00:00"}), encoding="utf-8")
        lien_ket = self.dest / "vskr-backup-20000101-000000"
        lien_ket.symlink_to(that, target_is_directory=True)
        la = self._bak_gia("vskr-backup-abc", "2000-01-01T00:00:00+00:00")
        self.run_backup(keep=1)
        self.assertTrue(that.is_dir() and (that / backup.INFO).is_file())
        self.assertTrue(lien_ket.is_symlink())
        self.assertTrue(la.is_dir())

    @unittest.skipIf(os.geteuid() == 0, "root đọc được mọi thư mục")
    def test_thu_muc_khong_doc_duoc_lam_that_bai(self):
        kho = self.data / "kin"
        kho.mkdir()
        (kho / "a.txt").write_text("a", encoding="utf-8")
        os.chmod(kho, 0)
        self.addCleanup(os.chmod, kho, 0o700)
        with self.assertRaises(backup.BackupError):
            self.run_backup()
        self.assertEqual(list(self.dest.iterdir()), [])

    @unittest.skipIf(os.geteuid() == 0, "root đọc được mọi file")
    def test_file_khong_doc_duoc_lam_that_bai(self):
        f = self.data / "kin.txt"
        f.write_text("x", encoding="utf-8")
        os.chmod(f, 0)
        self.addCleanup(os.chmod, f, 0o600)
        with self.assertRaises(backup.BackupError):
            self.run_backup()
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_symlink_khong_duoc_theo_va_duoc_ghi_lai(self):
        ngoai = self.tmp / "ngoai"
        ngoai.mkdir()
        (ngoai / "bi-mat.txt").write_text("BÍ MẬT", encoding="utf-8")
        (self.data / "lk_dir").symlink_to(ngoai, target_is_directory=True)
        (self.data / "lk_file.txt").symlink_to(ngoai / "bi-mat.txt")
        out = self.run_backup()
        self.assertFalse(list(out.rglob("bi-mat.txt")))
        self.assertFalse((out / "data" / "lk_file.txt").exists() or (out / "data" / "lk_file.txt").is_symlink())
        self.assertFalse((out / "data" / "lk_dir").exists())
        info = json.loads((out / backup.INFO).read_text(encoding="utf-8"))
        self.assertEqual(sorted(info["skipped_symlinks"]), ["lk_dir", "lk_file.txt"])

    def test_ghi_de_cung_kich_thuoc_va_khoi_phuc_mtime_van_chep_lai(self):
        f = self.data / "notes.txt"
        lan1 = self.run_backup()
        time.sleep(0.05)  # ctime của kernel làm tròn theo nhịp ~vài ms
        st = f.stat()
        f.write_text("XIN CHÀO", encoding="utf-8")  # cùng số byte với "xin chào"
        self.assertEqual(f.stat().st_size, st.st_size)
        os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns))
        time.sleep(1.1)
        lan2 = self.run_backup()
        self.assertEqual((lan2 / "data" / "notes.txt").read_text(encoding="utf-8"), "XIN CHÀO")
        self.assertEqual((lan1 / "data" / "notes.txt").read_text(encoding="utf-8"), "xin chào")

    def test_file_doi_trong_luc_chep_duoc_chep_lai_mot_lan(self):
        f = self.data / "notes.txt"
        that = shutil.copy2
        dem = []

        def doi(src, dst, *a, **k):
            r = that(src, dst, *a, **k)
            if Path(src) == f and not dem:
                dem.append(1)
                f.write_text("noi dung moi dai hon", encoding="utf-8")
            return r

        with mock.patch.object(backup.shutil, "copy2", doi):
            out = self.run_backup()
        self.assertEqual((out / "data" / "notes.txt").read_text(encoding="utf-8"), "noi dung moi dai hon")

    def test_file_doi_lien_tuc_thi_bao_loi(self):
        f = self.data / "notes.txt"
        that = shutil.copy2
        n = []

        def doi(src, dst, *a, **k):
            r = that(src, dst, *a, **k)
            if Path(src) == f:
                n.append(1)
                f.write_text("x" * (len(n) + 20), encoding="utf-8")
            return r

        with mock.patch.object(backup.shutil, "copy2", doi):
            with self.assertRaises(backup.BackupError):
                self.run_backup()
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_tu_choi_khi_con_job_dang_chay_tru_khi_force(self):
        conn = sqlite3.connect(self.data / "jobs.sqlite3")
        conn.execute("CREATE TABLE jobs (job_id TEXT, status TEXT)")
        conn.execute("INSERT INTO jobs VALUES ('j1', 'running')")
        conn.commit()
        conn.close()
        with self.assertRaises(backup.BackupError) as cm:
            self.run_backup()
        self.assertIn("job", str(cm.exception))
        self.assertEqual(list(self.dest.iterdir()), [])
        self.assertTrue(self.run_backup(force=True).is_dir())

    def test_loi_ghi_state_chi_canh_bao(self):
        logs = []
        with mock.patch.object(backup.os, "replace", side_effect=OSError("ổ chỉ đọc")):
            out = self.run_backup(log=logs.append)
        self.assertTrue(out.is_dir())
        self.assertTrue(any("CẢNH BÁO" in m for m in logs))

    def test_csdl_nguon_bien_mat_khong_tao_db_rong(self):
        ma = self.tmp / "khong-co.sqlite3"
        with self.assertRaises(sqlite3.Error):
            backup._backup_sqlite(ma, self.tmp / "dich.sqlite3")
        self.assertFalse(ma.exists())

    def test_verify_tu_choi_duong_dan_xau_va_sai_so_file(self):
        out = self.run_backup()
        with open(out / backup.MANIFEST, "a", encoding="utf-8") as f:
            f.write("0" * 64 + "  ../ngoai.txt\n")
        ok, lines = backup.verify_backup(out)
        self.assertFalse(ok)
        self.assertTrue(any("KHÔNG HỢP LỆ" in line for line in lines))
        self.assertTrue(any("SỐ FILE" in line for line in lines))

    def test_chi_bo_qua_file_phu_cua_sqlite(self):
        (self.data / "ghi-chu-wal").write_text("x", encoding="utf-8")
        (self.data / "a.sqlite3-wal").write_text("x", encoding="utf-8")
        out = self.run_backup()
        self.assertTrue((out / "data" / "ghi-chu-wal").is_file())
        self.assertFalse((out / "data" / "a.sqlite3-wal").exists())

    def test_partial_mo_coi_chi_canh_bao_khong_xoa(self):
        mo_coi = self.dest / "vskr-backup-20200101-000000.partial"
        mo_coi.mkdir()
        logs = []
        self.run_backup(log=logs.append)
        self.assertTrue(mo_coi.is_dir())
        self.assertTrue(any("partial" in m for m in logs))

    def test_khong_du_cho_trong_thi_tu_choi(self):
        gia = mock.Mock(free=1000)
        with mock.patch.object(backup.shutil, "disk_usage", return_value=gia):
            with self.assertRaises(backup.BackupError):
                self.run_backup()
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_link_loi_thi_kiem_lai_cho_trong_va_that_bai_som(self):
        self.run_backup()
        time.sleep(1.1)
        goi = []

        def dung_luong(_):
            goi.append(1)
            return mock.Mock(free=10**12 if len(goi) == 1 else 1000)

        with mock.patch.object(backup.os, "link", side_effect=OSError("không hỗ trợ")), \
                mock.patch.object(backup.shutil, "disk_usage", side_effect=dung_luong):
            with self.assertRaises(backup.BackupError) as cm:
                self.run_backup()
        self.assertIn("nối cứng", str(cm.exception))
        self.assertEqual(len(list(self.dest.iterdir())), 1)  # chỉ còn bản đầu, bản dở bị dọn

    def _jobs_db(self, status="done"):
        conn = sqlite3.connect(self.data / "jobs.sqlite3")
        conn.execute("CREATE TABLE jobs (job_id TEXT, status TEXT)")
        conn.execute("INSERT INTO jobs VALUES ('j1', ?)", (status,))
        conn.commit()
        return conn

    def test_jobs_db_bi_khoa_thi_tu_choi_tru_khi_force(self):
        conn = self._jobs_db()
        conn.execute("BEGIN EXCLUSIVE")
        try:
            with mock.patch.object(backup, "JOBS_BUSY_TIMEOUT_S", 0.2), mock.patch.object(backup, "DB_LOCK_TIMEOUT_S", 0.5):
                with self.assertRaises(backup.BackupError) as cm:
                    self.run_backup()
            self.assertIn("jobs.sqlite3 đang bị khoá", str(cm.exception))
        finally:
            conn.rollback()
            conn.close()

    def test_jobs_db_thieu_bang_chi_canh_bao(self):
        sqlite3.connect(self.data / "jobs.sqlite3").close()
        logs = []
        out = self.run_backup(log=logs.append)
        self.assertTrue(out.is_dir())
        self.assertTrue(any("CẢNH BÁO" in m and "job" in m for m in logs))

    def test_job_dang_xoa_cung_chan_sao_luu(self):
        self._jobs_db("deleting").close()
        with self.assertRaises(backup.BackupError):
            self.run_backup()

    def test_csdl_nguon_bi_khoa_het_han_cho(self):
        db = self.data / "x.sqlite3"
        conn = _tao_db(db, wal=False)
        conn.execute("INSERT INTO t VALUES ('a')")
        conn.commit()
        conn.execute("BEGIN EXCLUSIVE")
        kq = {}

        def chay():
            try:
                self.run_backup()
            except BaseException as exc:  # noqa: BLE001
                kq["loi"] = exc

        t0 = time.monotonic()
        try:
            with mock.patch.object(backup, "DB_LOCK_TIMEOUT_S", 1.0):
                t = threading.Thread(target=chay, daemon=True)
                t.start()
                t.join(10)
            self.assertFalse(t.is_alive(), "sao lưu không dừng khi CSDL bị khoá (hạn chờ hỏng?)")
        finally:
            conn.rollback()
            conn.close()
        self.assertLess(time.monotonic() - t0, 10)
        self.assertIsInstance(kq.get("loi"), backup.BackupError)
        self.assertIn("x.sqlite3", str(kq["loi"]))
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_file_vua_sua_khong_ghi_dau_nhan_biet_nen_khong_nối_cung(self):
        moi = self.data / "vua-sua.txt"
        moi.write_text("a", encoding="utf-8")  # mtime = bây giờ, trong cửa sổ racy
        lan1 = self.run_backup()
        info = json.loads((lan1 / backup.INFO).read_text(encoding="utf-8"))
        self.assertNotIn("data/vua-sua.txt", info["sources"])
        self.assertIn("data/notes.txt", info["sources"])
        time.sleep(1.1)
        lan2 = self.run_backup()
        self.assertFalse(os.path.samefile(lan1 / "data" / "vua-sua.txt", lan2 / "data" / "vua-sua.txt"))
        self.assertTrue(os.path.samefile(lan1 / "data" / "notes.txt", lan2 / "data" / "notes.txt"))

    def test_file_bien_mat_giua_quet_va_lap_ke_hoach_duoc_ghi_lai(self):
        ma = self.data / "ma.txt"
        ma.write_text("x", encoding="utf-8")
        that = backup._scan

        def quet(d):
            r = that(d)
            ma.unlink()
            return r

        with mock.patch.object(backup, "_scan", quet):
            out = self.run_backup()
        info = json.loads((out / backup.INFO).read_text(encoding="utf-8"))
        self.assertIn("data/ma.txt", info["skipped_vanished"])

    def test_loi_os_khi_liet_ke_dich_thanh_backup_error(self):
        with mock.patch.object(Path, "iterdir", side_effect=PermissionError(13, "Permission denied")):
            with self.assertRaises(backup.BackupError):
                self.run_backup()


if __name__ == "__main__":
    unittest.main()
