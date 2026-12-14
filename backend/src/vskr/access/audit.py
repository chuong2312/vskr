"""Nhật ký audit của admin (``data/audit.jsonl``): chỉ ghi thêm, chỉ nhận một tập trường hẹp có chủ đích."""

from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from ..config import data_dir, load_config

_lock = threading.Lock()
_recent_once: dict[tuple, float] = {}  # (event, kind, target_id) -> lúc ghi gần nhất, cho write_event_once


def _rotate(path: Path, keep: int) -> None:
    """Dồn ``audit.jsonl`` -> ``.1`` -> ``.2`` ... -> ``.keep``; bản vượt ``keep`` bị xoá. Gọi khi đang giữ ``_lock``."""
    path.with_name(f"{path.name}.{keep}").unlink(missing_ok=True)
    for index in range(keep - 1, 0, -1):
        older = path.with_name(f"{path.name}.{index}")
        if older.exists():
            older.replace(path.with_name(f"{path.name}.{index + 1}"))
    if keep >= 1:
        path.replace(path.with_name(f"{path.name}.1"))
    else:
        path.unlink(missing_ok=True)


def write_event(event: str, *, actor: str = "admin", target_id: str | None = None, kind: str | None = None,
                result: str = "success", visibility: str | None = None, has_note: bool | None = None) -> None:
    """Ghi một sự kiện audit, cắt ngắn từng trường. Không nhận mật khẩu, cookie, token hay IP thô."""
    entry = {
        "at": datetime.now(timezone.utc).isoformat(),
        "event": str(event)[:80],
        "actor": str(actor)[:120],
        "result": str(result)[:32],
    }
    if target_id is not None:
        entry["target_id"] = str(target_id)[:160]
    if kind is not None:
        entry["kind"] = str(kind)[:32]
    if visibility is not None:  # mức hiển thị mới khi admin duyệt nội dung (private/pending/public)
        entry["visibility"] = str(visibility)[:16]
    if has_note is not None:  # admin trả lại nội dung có kèm lý do; chỉ ghi có/không, không ghi nguyên văn lý do
        entry["has_note"] = bool(has_note)
    cfg = load_config()
    path = data_dir(cfg) / "audit.jsonl"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with _lock:
            if path.is_file() and path.stat().st_size >= int(cfg["audit"]["max_bytes"]):
                _rotate(path, int(cfg["audit"]["keep"]))
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n")
    except OSError:
        logging.exception("Could not append VSKR audit event %s", event)


def write_event_once(event: str, *, window_s: float, target_id: str | None = None, kind: str | None = None,
                     **fields) -> None:
    """Như ``write_event`` nhưng bỏ qua khi cùng ``event``, ``kind``, ``target_id`` đã ghi trong ``window_s`` giây.

    Dùng cho sự kiện lặp lại theo từng request, ví dụ admin phát một video (trình duyệt gửi nhiều request Range).
    Bộ nhớ chỉ nằm trong RAM của tiến trình: khởi động lại server thì lần xem kế tiếp được ghi lại.
    """
    key = (event, kind, target_id)
    now = time.monotonic()
    with _lock:
        last = _recent_once.get(key)
        if last is not None and now - last < window_s:
            return
        _recent_once[key] = now
        if len(_recent_once) > 1000:
            for old_key in [k for k, at in _recent_once.items() if now - at >= window_s]:
                del _recent_once[old_key]
    write_event(event, target_id=target_id, kind=kind, **fields)


def recent_events(limit: int = 200) -> list[dict]:
    """Tối đa ``limit`` (không quá 200) sự kiện audit gần nhất; dòng hỏng bị bỏ qua, mỗi sự kiện chỉ giữ các trường được phép."""
    cfg = load_config()
    path = data_dir(cfg) / "audit.jsonl"
    want = max(1, min(int(limit), 200))
    lines: list[str] = []
    try:
        with _lock:
            # Đọc file hiện tại rồi lùi dần về .1, .2 ... cho tới khi đủ ``want`` dòng.
            for index in range(0, int(cfg["audit"]["keep"]) + 1):
                part = path if index == 0 else path.with_name(f"{path.name}.{index}")
                if not part.is_file():
                    continue
                lines = part.read_text(encoding="utf-8").splitlines() + lines
                if len(lines) >= want:
                    break
    except OSError:
        logging.exception("Could not read VSKR audit log")
        return []
    lines = lines[-want:]
    events = []
    for line in lines:
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            events.append({
                "at": str(item.get("at", ""))[:40],
                "event": str(item.get("event", ""))[:80],
                "actor": str(item.get("actor", "admin"))[:120],
                "result": str(item.get("result", "success"))[:32],
                **({"target_id": str(item["target_id"])[:160]} if item.get("target_id") is not None else {}),
                **({"kind": str(item["kind"])[:32]} if item.get("kind") is not None else {}),
                **({"visibility": str(item["visibility"])[:16]} if item.get("visibility") is not None else {}),
                **({"has_note": item["has_note"]} if isinstance(item.get("has_note"), bool) else {}),
            })
    return events
