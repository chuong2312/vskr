#!/usr/bin/env python3
"""Kiểm tra nhanh cú pháp sau khi sửa file (dùng cho Antigravity PostToolUse hook)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
TIMEOUT_SEC = 12


def _resolve_python() -> str:
    """Ưu tiên Python trong venv của dự án nếu tồn tại, không dùng chuỗi '~'."""
    candidates = [
        REPO_ROOT / ".venv" / "bin" / "python",
        Path.home() / "vskr" / ".venv" / "bin" / "python",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def _extract_target_path() -> Path | None:
    """Lấy đường dẫn file cần kiểm tra từ tham số CLI hoặc JSON stdin của hook."""
    if len(sys.argv) > 1 and sys.argv[1].strip():
        raw = sys.argv[1].strip()
        p = Path(raw)
        return p if p.is_absolute() else (REPO_ROOT / p).resolve()

    if sys.stdin.isatty():
        return None

    raw_stdin = sys.stdin.read().strip()
    if not raw_stdin:
        return None

    try:
        payload = json.loads(raw_stdin)
    except json.JSONDecodeError:
        return None

    if not isinstance(payload, dict):
        return None

    tool_call = payload.get("toolCall")
    if isinstance(tool_call, dict):
        args = tool_call.get("args")
        if isinstance(args, dict):
            for key in ("Path", "path", "file_path", "TargetFile"):
                val = args.get(key)
                if isinstance(val, str) and val.strip():
                    p = Path(val.strip())
                    if p.is_absolute():
                        return p
                    cwd = payload.get("cwd")
                    base = Path(cwd) if isinstance(cwd, str) and cwd else REPO_ROOT
                    return (base / p).resolve()
    return None


def _run_cmd(cmd: list[str]) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=TIMEOUT_SEC,
            check=False,
        )
    except FileNotFoundError:
        return 1, f"Không tìm thấy lệnh: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return 1, f"Quá thời gian ({TIMEOUT_SEC}s): {' '.join(cmd)}"

    output = (proc.stderr or proc.stdout or "").strip()
    return proc.returncode, output


def main() -> int:
    target = _extract_target_path()
    if target is None or not target.is_file():
        print("{}")
        return 0

    suffix = target.suffix.lower()

    if suffix == ".py":
        py_bin = _resolve_python()
        code, out = _run_cmd([py_bin, "-m", "py_compile", str(target)])
        if code != 0:
            sys.stderr.write(f"[verify_edit] Lỗi cú pháp Python tại {target}:\n{out}\n")
            return code
        print("{}")
        return 0

    if suffix in {".js", ".cjs"}:
        code, out = _run_cmd(["node", "--check", str(target)])
        if code != 0:
            sys.stderr.write(f"[verify_edit] Lỗi cú pháp JS tại {target}:\n{out}\n")
            return code

        rel_posix = ""
        try:
            rel_posix = target.resolve().relative_to(REPO_ROOT).as_posix()
        except ValueError:
            rel_posix = target.as_posix()

        url_safety_test = REPO_ROOT / "tests" / "web" / "test_admin_url_safety.cjs"
        if url_safety_test.is_file() and (
            rel_posix.startswith("web/admin/")
            or rel_posix == "tests/web/test_admin_url_safety.cjs"
        ):
            t_code, t_out = _run_cmd(["node", str(url_safety_test)])
            if t_code != 0:
                sys.stderr.write(
                    f"[verify_edit] Lỗi test URL safety ({url_safety_test.name}):\n{t_out}\n"
                )
                return t_code

        print("{}")
        return 0

    print("{}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
