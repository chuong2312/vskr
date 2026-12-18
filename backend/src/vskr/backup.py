"""Sao lưu thư mục dữ liệu an toàn khi máy chủ đang chạy.

Mỗi lần sao lưu tạo ``<đích>/vskr-backup-YYYYMMDD-HHMMSS/``: ghi vào thư mục ``.partial`` trước rồi đổi tên
khi mọi thứ đã xong, nên bản dở dang không bao giờ bị nhầm là bản hợp lệ. File SQLite được chép bằng API
sao lưu trực tuyến của SQLite (không chép file thô, vì sẽ lệch với ``-wal``) rồi chạy ``PRAGMA integrity_check``.
File thường giống hệt bản sao lưu trước (cùng kích thước, mtime và hash trong manifest) được nối cứng thay vì chép lại.
"""
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

from .config import ROOT

TOOL = "vskr-backup"
PREFIX = "vskr-backup-"
MANIFEST = "MANIFEST.sha256"
INFO = "backup_info.json"
STATE = "backup_state.json"
SQLITE_SIDECARS = (".sqlite3-wal", ".sqlite3-shm", ".sqlite3-journal")
NAME_RE = re.compile(r"^vskr-backup-\d{8}-\d{6}$")
SPACE_MARGIN = 64 * 1024 * 1024
DB_LOCK_TIMEOUT_S = 30.0  # tổng thời gian chờ tối đa khi CSDL nguồn đang bị khoá
JOBS_BUSY_TIMEOUT_S = 1.0
RACY_WINDOW_S = 2.0  # file sửa gần lúc sao lưu thì không ghi dấu nhận biết (kiểu "racy git")
STALE_DAYS = 7
ENV_UNSAFE_DEST = (
    "Ổ đích không giữ được quyền 0600 (thường là ổ Windows /mnt/* chưa bật metadata), nên không chép .env "
    "(chứa khoá bí mật) vào đó. Bật metadata trong /etc/wsl.conf: [automount] options = \"metadata\", rồi chạy "
    "wsl --shutdown trên Windows; hoặc chọn thư mục đích nằm trong Linux; hoặc bỏ --include-env."
)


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
    try:
        return _check_dest_unsafe(dest, data, repo_root)
    except OSError as exc:
        raise BackupError(f"Không truy cập được thư mục đích {dest}: {exc.strerror or exc}")


def _check_dest_unsafe(dest, data, repo_root):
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
        conn = sqlite3.connect(_ro_uri(db_path), uri=True)
        try:
            rows = conn.execute("PRAGMA integrity_check").fetchall()
        finally:
            conn.close()
        return "; ".join(str(r[0]) for r in rows)
    except sqlite3.Error as exc:
        return f"lỗi: {exc}"


def _ro_uri(path):
    return "file:" + urllib.parse.quote(str(path)) + "?mode=ro"


def _backup_sqlite(src, dst, timeout=None):
    """Chép DB bằng API sao lưu trực tuyến rồi đưa về journal_mode=DELETE để không sinh ``-wal`` bên bản sao.

    Mở nguồn bằng URI chỉ đọc để file nguồn đã biến mất không bị tạo thành DB rỗng. Nguồn bị khoá quá
    ``timeout`` giây (mặc định ``DB_LOCK_TIMEOUT_S``) thì báo ``BackupError`` thay vì chờ mãi.
    """
    timeout = DB_LOCK_TIMEOUT_S if timeout is None else timeout
    deadline = time.monotonic() + timeout

    def progress(status, remaining, total):
        if time.monotonic() > deadline:
            raise BackupError(f"CSDL {Path(src).name} bị khoá quá khoảng {timeout:g} giây (đang có tiến trình khác ghi?); đợi rồi sao lưu lại.")

    s = sqlite3.connect(_ro_uri(src), uri=True, timeout=min(timeout, 5.0))
    d = sqlite3.connect(str(dst), timeout=min(timeout, 5.0))
    try:
        s.backup(d, pages=256, sleep=0.05, progress=progress)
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


def _read_info(path):
    """``backup_info.json`` của bản sao lưu do công cụ này tạo, không thì None.

    Chỉ nhận thư mục thật (không phải symlink) có tên ``vskr-backup-YYYYMMDD-HHMMSS`` và đúng dấu công cụ.
    """
    p = Path(path)
    if p.is_symlink() or not p.is_dir() or not NAME_RE.match(p.name):
        return None
    try:
        info = json.loads((p / INFO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(info, dict) or info.get("tool") != TOOL or not isinstance(info.get("created_at"), str):
        return None
    return info


def list_backups(dest):
    """Các bản sao lưu hợp lệ trong ``dest``, cũ nhất trước (xếp theo ``created_at`` trong ``backup_info.json``)."""
    found = []
    try:
        for p in Path(dest).iterdir():
            info = _read_info(p)
            if info is not None:
                found.append((info["created_at"], p.name, p))
    except OSError as exc:
        raise BackupError(f"Không liệt kê được thư mục đích {dest}: {exc.strerror or exc}")
    return [p for _, _, p in sorted(found)]


def _git_commit(repo_root):
    try:
        r = subprocess.run(["git", "-C", str(repo_root), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=5)
        return r.stdout.strip() or None if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def _signature(st):
    """Dấu nhận biết file nguồn: kích thước, mtime_ns, ctime_ns, inode. ctime không đặt lại được bằng utime."""
    return [st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino]


def _keeps_private_mode(directory):
    """Thư mục có giữ được quyền 0600 không: tạo một file thử, ``chmod 0o600``, đọc lại quyền rồi xoá file thử.

    Ổ Windows ``/mnt/*`` (DrvFs) chưa bật ``metadata`` thì ``chmod`` không có tác dụng (Microsoft Learn, "File
    permissions for WSL"), nên file chép vào đó vẫn đọc được bởi người khác.
    """
    try:
        fd, probe = tempfile.mkstemp(prefix=".vskr-thu-quyen-", dir=directory)
    except OSError as exc:
        raise BackupError(f"Không thử được quyền file ở thư mục đích {directory}: {exc.strerror or exc}")
    try:
        os.close(fd)
        os.chmod(probe, 0o600)
        return (os.stat(probe).st_mode & 0o077) == 0
    finally:
        try:
            os.unlink(probe)
        except OSError:
            pass


def _mkdir_private(path):
    path.mkdir(parents=True, exist_ok=True)
    os.chmod(path, 0o700)


def _check_jobs(data, log=print):
    """Từ chối nếu ``jobs.sqlite3`` còn job đang xếp hàng, đang chạy hoặc đang xoá, hoặc đang bị khoá (có tiến trình ghi).

    Chưa có bảng ``jobs`` (cài mới) thì chỉ cảnh báo.
    """
    db = Path(data) / "jobs.sqlite3"
    if not db.is_file():
        return
    try:
        conn = sqlite3.connect(_ro_uri(db), uri=True, timeout=JOBS_BUSY_TIMEOUT_S)
        try:
            n = conn.execute("SELECT COUNT(*) FROM jobs WHERE status IN ('queued', 'running', 'deleting')").fetchone()[0]
        finally:
            conn.close()
    except sqlite3.Error as exc:
        text = str(exc).lower()
        if "locked" in text or "busy" in text:
            raise BackupError(
                "jobs.sqlite3 đang bị khoá, nghĩa là có tiến trình đang ghi (job đang chạy?). "
                "Đợi xong rồi sao lưu lại, hoặc thêm --force nếu chắc chắn."
            )
        log(f"[backup] CẢNH BÁO: không đọc được danh sách job ({exc}); bỏ qua bước kiểm job.")
        return
    if n:
        raise BackupError(
            f"Còn {n} job đang xếp hàng, đang chạy hoặc đang xoá. Đừng sao lưu khi đang xử lý video hoặc lập chỉ mục "
            "(các file có thể đổi giữa chừng). Đợi job xong, hoặc thêm --force nếu chắc chắn."
        )


def _scan(data):
    """Duyệt ``data``: trả về (các file thường [(rel_dir, tên, đường dẫn)], các thư mục con, các symlink bị bỏ qua).

    Không đi theo symlink (cả thư mục lẫn file); lỗi duyệt (vd. thiếu quyền) làm sao lưu thất bại thay vì bỏ sót im lặng.
    """
    files, dirs_out, links = [], [], []

    def onerror(exc):
        raise BackupError(f"Không duyệt được thư mục {exc.filename}: {exc.strerror or exc}")

    for cur, dirs, names in os.walk(data, onerror=onerror):
        dirs.sort()
        rel_dir = Path(cur).relative_to(data)
        for d in list(dirs):
            if os.path.islink(os.path.join(cur, d)):
                dirs.remove(d)
                links.append((rel_dir / d).as_posix())
        dirs_out.append(rel_dir)
        for fname in sorted(names):
            src = Path(cur) / fname
            if src.is_symlink():
                links.append((rel_dir / fname).as_posix())
            elif not fname.endswith(SQLITE_SIDECARS):
                files.append((rel_dir, fname, src))
    return files, dirs_out, links


def _free_bytes(dest):
    try:
        return shutil.disk_usage(dest).free
    except OSError as exc:
        raise BackupError(f"Không đọc được dung lượng trống của {dest}: {exc.strerror or exc}")


def _orphans(dest):
    try:
        return sorted(p.name for p in Path(dest).iterdir() if p.name.startswith(PREFIX) and p.name.endswith(".partial"))
    except OSError as exc:
        raise BackupError(f"Không liệt kê được thư mục đích {dest}: {exc.strerror or exc}")


def create_backup(data, dest, env_path=None, keep=None, repo_root=ROOT, log=print, force=False):
    """Sao lưu ``data`` vào ``dest``; trả về thư mục bản sao lưu. ``env_path`` khác None thì chép thêm ``env/.env``."""
    data = Path(data)
    if not data.is_dir():
        raise BackupError(f"Thư mục dữ liệu không tồn tại: {data}")
    if keep is not None and keep < 1:
        raise BackupError("--keep phải >= 1")
    dest = _check_dest(dest, data, repo_root)
    if not force:
        _check_jobs(data, log)
    now = datetime.now(timezone.utc)
    name = PREFIX + now.strftime("%Y%m%d-%H%M%S")
    final, partial = dest / name, dest / (name + ".partial")
    if final.exists() or partial.exists():
        raise BackupError(f"Đã có {name} (hoặc bản .partial) trong đích; đợi một giây rồi chạy lại.")
    orphans = _orphans(dest)
    if orphans:
        log(f"[backup] CẢNH BÁO: có thư mục .partial dở dang từ lần bị ngắt, không tự xoá, hãy kiểm tra và xoá tay: {', '.join(orphans)}")
    previous = list_backups(dest)
    prev_dir, prev_manifest, prev_sources = None, {}, {}
    if previous:
        try:
            prev_manifest = _read_manifest(previous[-1])
            prev_sources = _read_info(previous[-1]).get("sources") or {}
            prev_dir = previous[-1]
        except OSError:
            prev_dir = None

    files, dirs_out, links = _scan(data)
    if links:
        log(f"[backup] CẢNH BÁO: bỏ qua {len(links)} symlink (không đi theo): {', '.join(links[:10])}" + (" ..." if len(links) > 10 else ""))

    # Lập kế hoạch: file nào nối cứng được (nguồn không đổi từng bit theo dấu nhận biết), file nào phải chép.
    plan, need, skipped = [], 0, []
    for rel_dir, fname, src in files:
        rel = "data/" + (rel_dir / fname).as_posix()
        try:
            st = src.stat()
        except FileNotFoundError:
            skipped.append(rel)
            continue
        except OSError as exc:
            raise BackupError(f"Không đọc được {src}: {exc.strerror or exc}")
        is_db = fname.endswith(".sqlite3")
        old = None
        if not is_db and prev_dir is not None and rel in prev_manifest and prev_sources.get(rel) == _signature(st):
            cand = prev_dir / rel
            try:
                if cand.is_file() and not cand.is_symlink() and cand.stat().st_size == st.st_size:
                    old = cand
            except OSError:
                old = None  # không đọc được bản cũ thì chép mới
        if old is None:
            need += st.st_size
            if is_db:
                wal = Path(str(src) + "-wal")
                need += wal.stat().st_size if wal.exists() else 0
        plan.append((rel, src, st, is_db, old))
    if env_path is not None:
        env_path = Path(env_path)
        if not env_path.is_file():
            raise BackupError(f"Không thấy file .env: {env_path}")
        if not _keeps_private_mode(dest):  # thử trước khi ghi bất cứ gì: không để bí mật nằm ở nơi ai cũng đọc được
            raise BackupError(ENV_UNSAFE_DEST)
    free = _free_bytes(dest)
    if free < need + SPACE_MARGIN:
        raise BackupError(f"Ổ đích không đủ chỗ: cần khoảng {(need + SPACE_MARGIN) / 1e6:.0f} MB, còn {free / 1e6:.0f} MB.")

    _mkdir_private(partial)
    manifest, integrity, sources, linked = {}, {}, {}, 0
    link_ok = True
    try:
        body = partial / "data"
        _mkdir_private(body)
        for rel_dir in dirs_out:
            _mkdir_private(body / rel_dir)
        for idx, (rel, src, st, is_db, old) in enumerate(plan):
            dst = partial / rel
            try:
                if is_db:
                    _backup_sqlite(src, dst)
                    os.chmod(dst, 0o600)
                    result = _integrity(dst)
                    integrity[rel] = result
                    if result != "ok":
                        raise BackupError(f"CSDL {rel} không qua integrity_check: {result}")
                    manifest[rel] = _sha256(dst)
                    continue
                if old is not None and link_ok:
                    try:
                        os.link(old, dst)
                        manifest[rel] = prev_manifest[rel]
                        sources[rel] = prev_sources[rel]
                        linked += 1
                        continue
                    except OSError:
                        link_ok = False  # ổ không hỗ trợ nối cứng (vd. /mnt/*): chuyển sang chép thường
                        remaining = sum(item[2].st_size for item in plan[idx:])
                        free_now = _free_bytes(dest)
                        if free_now < remaining + SPACE_MARGIN:
                            raise BackupError(
                                f"Ổ đích không hỗ trợ nối cứng nên phải chép đầy đủ, nhưng không đủ chỗ: cần khoảng "
                                f"{(remaining + SPACE_MARGIN) / 1e6:.0f} MB, còn {free_now / 1e6:.0f} MB."
                            )
                for attempt in (1, 2):
                    before = src.stat()
                    shutil.copy2(src, dst)
                    after = src.stat()
                    if (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns):
                        break
                    if attempt == 2:
                        raise BackupError(f"{rel} liên tục bị đổi trong lúc chép; hãy dừng việc đang ghi rồi sao lưu lại.")
                os.chmod(dst, 0o600)
                manifest[rel] = _sha256(dst)
                if before.st_mtime < now.timestamp() - RACY_WINDOW_S:
                    sources[rel] = _signature(before)  # file mới sửa trong ~2 s thì lần sau chép lại, không nối cứng
            except FileNotFoundError:
                skipped.append(rel)  # file tạm bị máy chủ xoá giữa lúc quét và lúc chép
                dst.unlink(missing_ok=True)
            except BackupError:
                raise
            except sqlite3.Error as exc:
                raise BackupError(f"Không sao lưu được CSDL {rel}: {exc}")
            except OSError as exc:
                raise BackupError(f"Không chép được {rel}: {exc.strerror or exc}")
        if env_path is not None:
            _mkdir_private(partial / "env")
            shutil.copy2(env_path, partial / "env" / ".env")
            os.chmod(partial / "env" / ".env", 0o600)
            if os.stat(partial / "env" / ".env").st_mode & 0o077:  # lớp chặn thứ hai; khối except xoá cả .partial
                raise BackupError(ENV_UNSAFE_DEST)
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
            "skipped_symlinks": links,
            "include_env": env_path is not None,
            "integrity": integrity,
            "sources": sources,
        }
        (partial / INFO).write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
        os.chmod(partial / INFO, 0o600)
        os.rename(partial, final)
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)
        raise

    try:
        state = {"time": info["created_at"], "dest": str(dest), "name": name}
        tmp = data / (STATE + ".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, data / STATE)
    except OSError as exc:
        log(f"[backup] CẢNH BÁO: sao lưu xong nhưng không ghi được {STATE}: {exc}; vskr doctor sẽ không thấy lần này.")
    log(f"[backup] {final} | {len(manifest)} file, {total / 1e6:.1f} MB, {linked} file nối cứng")
    if keep is not None:
        for old in list_backups(dest)[:-keep]:
            if old == final:
                continue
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
        if os.path.isabs(rel) or ".." in Path(rel).parts or not _is_inside(p, d):
            report.append(f"ĐƯỜNG DẪN KHÔNG HỢP LỆ {rel}")
            problems += 1
        elif not p.is_file():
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
    try:
        expected_count = json.loads((d / INFO).read_text(encoding="utf-8")).get("file_count")
    except (OSError, ValueError, AttributeError):
        expected_count = None
    if expected_count != len(manifest):
        report.append(f"SỐ FILE không khớp: backup_info.json ghi {expected_count}, manifest có {len(manifest)}")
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
