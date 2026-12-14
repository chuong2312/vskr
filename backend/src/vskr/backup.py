"""Sao lưu thư mục dữ liệu an toàn khi máy chủ đang chạy.

Mỗi lần sao lưu tạo ``<đích>/vskr-backup-YYYYMMDD-HHMMSS/``: ghi vào thư mục ``.partial`` trước rồi đổi tên
khi mọi thứ đã xong, nên bản dở dang không bao giờ bị nhầm là bản hợp lệ. File SQLite được chép bằng API
sao lưu trực tuyến của SQLite (không chép file thô, vì sẽ lệch với ``-wal``) rồi chạy ``PRAGMA integrity_check``.
File thường giống hệt bản sao lưu trước (cùng kích thước, mtime và hash trong manifest) được nối cứng thay vì chép lại.
"""
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

from .config import ROOT

TOOL = "vskr-backup"
PREFIX = "vskr-backup-"
MANIFEST = "MANIFEST.sha256"
INFO = "backup_info.json"
STATE = "backup_state.json"
SKIP_SUFFIXES = ("-wal", "-shm", "-journal")
STALE_DAYS = 7
_MTIME_TOLERANCE_S = 2.0  # ổ FAT/NTFS làm tròn mtime


class BackupError(Exception):
    """Lỗi sao lưu hoặc kiểm tra, thông báo bằng tiếng Việt."""


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _is_inside(path, parent):
    path, parent = Path(path).resolve(), Path(parent).resolve()
    return path == parent or parent in path.parents


def _check_dest(dest, data, repo_root):
    dest = Path(dest)
    if not dest.is_dir():
        raise BackupError(f"Thư mục đích không tồn tại: {dest}. Hãy cắm ổ ngoài hoặc tạo thư mục trước.")
    if _is_inside(dest, data):
        raise BackupError(f"Thư mục đích nằm trong thư mục dữ liệu ({data}); bản sao sẽ tự chép chính nó.")
    if _is_inside(dest, repo_root):
        raise BackupError(f"Thư mục đích nằm trong mã nguồn ({repo_root}); hãy chọn nơi khác, tốt nhất là ổ ngoài.")
    return dest.resolve()


def _integrity(db_path):
    """Kết quả ``PRAGMA integrity_check`` của file SQLite (mở chỉ đọc); "ok" là tốt."""
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            rows = conn.execute("PRAGMA integrity_check").fetchall()
        finally:
            conn.close()
        return "; ".join(str(r[0]) for r in rows)
    except sqlite3.Error as exc:
        return f"lỗi: {exc}"


def _backup_sqlite(src, dst):
    """Chép DB bằng API sao lưu trực tuyến rồi đưa về journal_mode=DELETE để không sinh ``-wal`` bên bản sao."""
    s = sqlite3.connect(str(src))
    d = sqlite3.connect(str(dst))
    try:
        s.backup(d)
        d.execute("PRAGMA journal_mode=DELETE")
        d.commit()
    finally:
        d.close()
        s.close()


def _read_manifest(directory):
    """Đọc MANIFEST của một bản sao lưu thành {đường dẫn tương đối: hash}."""
    out = {}
    for line in (Path(directory) / MANIFEST).read_text(encoding="utf-8").splitlines():
        if line.strip():
            h, _, rel = line.partition("  ")
            out[rel] = h
    return out


def _is_tool_backup(path):
    """Thư mục do công cụ này tạo: tên ``vskr-backup-*`` (không phải ``.partial``) và có ``backup_info.json`` đúng dấu."""
    p = Path(path)
    if not p.is_dir() or not p.name.startswith(PREFIX) or p.name.endswith(".partial"):
        return False
    try:
        return json.loads((p / INFO).read_text(encoding="utf-8")).get("tool") == TOOL
    except (OSError, ValueError, AttributeError):
        return False


def list_backups(dest):
    """Các bản sao lưu hợp lệ trong ``dest``, cũ nhất trước."""
    return sorted((p for p in Path(dest).iterdir() if _is_tool_backup(p)), key=lambda p: p.name)


def _git_commit(repo_root):
    try:
        r = subprocess.run(["git", "-C", str(repo_root), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=5)
        return r.stdout.strip() or None if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def _reusable(prev_dir, prev_manifest, rel, st):
    """Đường dẫn file trong bản trước nếu giống hệt (kích thước, mtime, có hash trong manifest), không thì None."""
    if prev_dir is None or rel not in prev_manifest:
        return None
    p = prev_dir / rel
    try:
        ps = p.stat()
    except OSError:
        return None
    if ps.st_size == st.st_size and abs(ps.st_mtime - st.st_mtime) <= _MTIME_TOLERANCE_S:
        return p
    return None


def _mkdir_private(path):
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)


def create_backup(data, dest, env_path=None, keep=None, repo_root=ROOT, log=print):
    """Sao lưu ``data`` vào ``dest``; trả về thư mục bản sao lưu. ``env_path`` khác None thì chép thêm ``env/.env``."""
    data = Path(data)
    if not data.is_dir():
        raise BackupError(f"Thư mục dữ liệu không tồn tại: {data}")
    if keep is not None and keep < 1:
        raise BackupError("--keep phải >= 1")
    dest = _check_dest(dest, data, repo_root)
    now = datetime.now(timezone.utc)
    name = PREFIX + now.strftime("%Y%m%d-%H%M%S")
    final, partial = dest / name, dest / (name + ".partial")
    if final.exists() or partial.exists():
        raise BackupError(f"Đã có {name} (hoặc bản .partial) trong đích; đợi một giây rồi chạy lại.")
    previous = list_backups(dest)
    prev_dir = previous[-1] if previous else None
    prev_manifest = {}
    if prev_dir is not None:
        try:
            prev_manifest = _read_manifest(prev_dir)
        except OSError:
            prev_dir = None

    _mkdir_private(partial)
    manifest, integrity, linked, skipped = {}, {}, 0, []
    link_ok = True
    try:
        body = partial / "data"
        _mkdir_private(body)
        for cur, dirs, files in os.walk(data):
            dirs.sort()
            rel_dir = Path(cur).relative_to(data)
            _mkdir_private(body / rel_dir)
            for fname in sorted(files):
                if fname.endswith(SKIP_SUFFIXES):
                    continue
                src = Path(cur) / fname
                rel = "data/" + (rel_dir / fname).as_posix()
                dst = partial / rel
                try:
                    if fname.endswith(".sqlite3"):
                        _backup_sqlite(src, dst)
                        os.chmod(dst, 0o600)
                        result = _integrity(dst)
                        integrity[rel] = result
                        if result != "ok":
                            raise BackupError(f"CSDL {rel} không qua integrity_check: {result}")
                        manifest[rel] = _sha256(dst)
                        continue
                    st = src.stat()
                    old = _reusable(prev_dir, prev_manifest, rel, st) if link_ok else None
                    if old is not None:
                        try:
                            os.link(old, dst)
                            manifest[rel] = prev_manifest[rel]
                            linked += 1
                            continue
                        except OSError:
                            link_ok = False  # ổ không hỗ trợ nối cứng (vd. /mnt/*): chuyển sang chép thường
                    shutil.copy2(src, dst)
                    os.chmod(dst, 0o600)
                    manifest[rel] = _sha256(dst)
                except FileNotFoundError:
                    skipped.append(rel)  # file tạm bị máy chủ xoá giữa lúc quét và lúc chép
        if env_path is not None:
            env_path = Path(env_path)
            if not env_path.is_file():
                raise BackupError(f"Không thấy file .env: {env_path}")
            _mkdir_private(partial / "env")
            shutil.copy2(env_path, partial / "env" / ".env")
            os.chmod(partial / "env" / ".env", 0o600)
            manifest["env/.env"] = _sha256(partial / "env" / ".env")
        lines = "".join(f"{h}  {rel}\n" for rel, h in sorted(manifest.items()))
        (partial / MANIFEST).write_text(lines, encoding="utf-8")
        os.chmod(partial / MANIFEST, 0o600)
        total = sum((partial / rel).stat().st_size for rel in manifest)
        info = {
            "tool": TOOL,
            "created_at": now.isoformat(timespec="seconds"),
            "git_commit": _git_commit(repo_root),
            "file_count": len(manifest),
            "total_bytes": total,
            "linked_files": linked,
            "skipped_vanished": skipped,
            "include_env": env_path is not None,
            "integrity": integrity,
        }
        (partial / INFO).write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
        os.chmod(partial / INFO, 0o600)
        os.rename(partial, final)
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)
        raise

    state = {"time": info["created_at"], "dest": str(dest), "name": name}
    tmp = data / (STATE + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, data / STATE)
    log(f"[backup] {final} | {len(manifest)} file, {total / 1e6:.1f} MB, {linked} file nối cứng")
    if keep is not None:
        for old in list_backups(dest)[:-keep]:
            shutil.rmtree(old)
            log(f"[backup] đã xoá bản cũ {old.name}")
    return final


def verify_backup(directory):
    """Kiểm tra hash từng file theo manifest và integrity_check từng CSDL. Trả về (ok, các dòng báo cáo)."""
    d = Path(directory)
    report, problems = [], 0
    try:
        manifest = _read_manifest(d)
    except OSError as exc:
        return False, [f"Không đọc được {MANIFEST} trong {d}: {exc}"]
    for rel, expected in sorted(manifest.items()):
        p = d / rel
        if not p.is_file():
            report.append(f"THIẾU   {rel}")
            problems += 1
        elif _sha256(p) != expected:
            report.append(f"SAI HASH {rel}")
            problems += 1
        elif rel.endswith(".sqlite3"):
            result = _integrity(p)
            if result != "ok":
                report.append(f"CSDL LỖI {rel}: {result}")
                problems += 1
    known = set(manifest) | {MANIFEST, INFO}
    for p in sorted(d.rglob("*")):
        rel = p.relative_to(d).as_posix()
        if p.is_file() and rel not in known:
            report.append(f"LẠ      {rel} (không có trong manifest)")
            problems += 1
    report.append(f"Đã kiểm {len(manifest)} file: " + ("tất cả đều đúng." if not problems else f"{problems} vấn đề."))
    return problems == 0, report


def last_backup_line(data, now=None):
    """Dòng báo cáo cho ``vskr doctor``: lần sao lưu gần nhất, cảnh báo khi chưa có hoặc quá ``STALE_DAYS`` ngày."""
    try:
        state = json.loads((Path(data) / STATE).read_text(encoding="utf-8"))
        when = datetime.fromisoformat(state["time"])
    except (OSError, ValueError, KeyError, TypeError):
        return "Sao lưu     : CHƯA TỪNG sao lưu (chạy: vskr backup --dest <ổ ngoài>)"
    age = ((now or datetime.now(timezone.utc)) - when).total_seconds() / 86400
    text = f"Sao lưu     : lần cuối {state['time']} ({age:.1f} ngày trước) tại {state.get('dest')}"
    return text + (f"  CẢNH BÁO: quá {STALE_DAYS} ngày chưa sao lưu" if age > STALE_DAYS else "")
