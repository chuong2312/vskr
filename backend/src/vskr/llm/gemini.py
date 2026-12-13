"""Gọi Gemini API (Google) qua HTTP, không cần SDK: đếm lượt mỗi ngày, cache phản hồi, không lộ khoá.

- Khoá đọc từ biến môi trường ``GEMINI_API_KEY`` (đặt trong ``.env``, không ghi vào models.yaml vì repo công khai),
  gửi trong header ``x-goog-api-key`` để không nằm trên URL hay trong log.
- Host cố định ở ``gemini.base_url``; model có phiên bản ở ``gemini.model``.
- ``gemini.daily_budget``: số lần gọi thật tối đa mỗi ngày (tính theo giờ Thái Bình Dương như quota của Google).
  Hết lượt thì ném ``QuotaExceeded`` để bên gọi quay về Ollama. Phản hồi lấy từ cache không tính lượt.
- Cache theo SHA-256 của (model, tin nhắn, cấu hình sinh): hỏi lại đúng yêu cầu cũ thì không tốn lượt, và kết quả
  lặp lại được (ROADMAP mục 8, dòng 6).

Gói miễn phí cho Google dùng nội dung gửi lên để cải thiện sản phẩm (trang giá của Google), nên bên gọi chỉ được gửi
học liệu qua ``access.visibility.shareable_outside`` (ROADMAP mục 2).
"""
import datetime
import fcntl
import hashlib
import ipaddress
import json
import logging
import os
import tempfile
import threading
from contextlib import contextmanager
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ..config import data_dir

log = logging.getLogger(__name__)

API_KEY_ENV = "GEMINI_API_KEY"
QUOTA_TZ_NAME = "America/Los_Angeles"  # Google đặt lại quota mỗi ngày lúc nửa đêm giờ Thái Bình Dương
_usage_lock = threading.Lock()


class GeminiError(RuntimeError):
    """Gemini lỗi hoặc chưa cấu hình; bên gọi quay về model local."""


class QuotaExceeded(GeminiError):
    """Hết lượt trong ngày (theo ``gemini.daily_budget`` hoặc Google trả 429)."""


def api_key():
    """Khoá Gemini từ môi trường, hoặc ``None`` nếu chưa đặt."""
    key = os.environ.get(API_KEY_ENV, "").strip()
    return key or None


def available(cfg):
    """Gemini bật trong cấu hình và đã có khoá."""
    return bool(cfg.get("gemini", {}).get("enabled")) and api_key() is not None


def _state_dir(cfg):
    return data_dir(cfg) / "gemini"


def _today():
    try:
        tz = ZoneInfo(QUOTA_TZ_NAME)
    except ZoneInfoNotFoundError:  # máy không có dữ liệu múi giờ (không có tzdata): dùng UTC-8, lệch 1 giờ mùa hè
        tz = datetime.timezone(datetime.timedelta(hours=-8))
    return datetime.datetime.now(tz).date().isoformat()


def _write_atomic(path, text):
    """Ghi file qua một file tạm riêng rồi đổi tên: hai luồng/tiến trình ghi cùng lúc không đụng file tạm của nhau."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


@contextmanager
def _usage_locked(cfg):
    """Khoá đếm lượt giữa các luồng (threading) và giữa các tiến trình (``vskr serve`` + CLI, ``fcntl.flock``)."""
    with _usage_lock:
        path = _state_dir(cfg) / "usage.lock"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a") as lock_file:
            fcntl.flock(lock_file, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_file, fcntl.LOCK_UN)


def _usage_path(cfg):
    return _state_dir(cfg) / "usage.json"


def _read_usage(cfg):
    """``{ngày: số lượt}``; file hỏng hoặc sai kiểu thì đếm lại từ 0 (có cảnh báo) thay vì làm sập lệnh."""
    try:
        data = json.loads(_usage_path(cfg).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except ValueError:
        log.warning("File đếm lượt Gemini hỏng, đếm lại từ 0: %s", _usage_path(cfg))
        return {}
    if not isinstance(data, dict):
        log.warning("File đếm lượt Gemini sai định dạng, đếm lại từ 0: %s", _usage_path(cfg))
        return {}
    usage = {}
    for day, count in data.items():
        try:
            usage[str(day)] = int(count)
        except (TypeError, ValueError):
            continue
    return usage


def usage_today(cfg):
    """Số lần gọi thật hôm nay (giờ Thái Bình Dương) và hạn mức ``gemini.daily_budget``."""
    with _usage_locked(cfg):
        used = _read_usage(cfg).get(_today(), 0)
    return {"date": _today(), "used": used, "budget": int(cfg["gemini"]["daily_budget"])}


def _reserve_call(cfg):
    """Giữ một lượt của hôm nay; hết lượt thì ném ``QuotaExceeded``. Chỉ giữ số của 7 ngày gần nhất."""
    budget = int(cfg["gemini"]["daily_budget"])
    with _usage_locked(cfg):
        usage = _read_usage(cfg)
        today = _today()
        used = usage.get(today, 0)
        if used >= budget:
            raise QuotaExceeded(f"Đã dùng hết {budget} lượt Gemini hôm nay (gemini.daily_budget).")
        usage[today] = used + 1
        _write_atomic(_usage_path(cfg), json.dumps(dict(sorted(usage.items())[-7:])))
        return today


def _refund_call(cfg, day):
    """Trả lại lượt đã giữ khi yêu cầu chắc chắn chưa tới Google (không kết nối được)."""
    with _usage_locked(cfg):
        usage = _read_usage(cfg)
        if usage.get(day, 0) > 0:
            usage[day] -= 1
            _write_atomic(_usage_path(cfg), json.dumps(usage))


def _check_base_url(url):
    """Khoá chỉ được gửi qua HTTPS; ``http://`` chỉ cho địa chỉ loopback (test)."""
    parts = urlsplit(url)
    if parts.scheme == "https" and parts.hostname:
        return
    if parts.scheme == "http" and parts.hostname:
        try:
            if parts.hostname == "localhost" or ipaddress.ip_address(parts.hostname).is_loopback:
                return
        except ValueError:
            pass
    raise GeminiError("gemini.base_url phải là https:// (http chỉ cho loopback).")


def _request_body(gcfg, messages):
    """Đổi tin nhắn kiểu Ollama (system/user/assistant) sang thân yêu cầu ``generateContent``."""
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    contents = [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
                for m in messages if m["role"] != "system"]
    generation = {"temperature": float(gcfg["temperature"]), "maxOutputTokens": int(gcfg["max_output_tokens"])}
    if gcfg.get("thinking_level"):
        # Phần suy nghĩ tính vào maxOutputTokens: để mặc định thì câu trả lời ngắn cũng bị cắt (thử 2026-12-14).
        generation["thinkingConfig"] = {"thinkingLevel": gcfg["thinking_level"]}
    body = {"contents": contents, "generationConfig": generation}
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    return body


def _cache_key(model, body):
    raw = json.dumps({"model": model, "body": body}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _parse(data):
    """Lấy chữ trả lời (bỏ phần suy nghĩ) và lý do dừng từ phản hồi ``generateContent``."""
    candidates = data.get("candidates") or []
    if not candidates:
        reason = (data.get("promptFeedback") or {}).get("blockReason") or "không có câu trả lời"
        raise GeminiError(f"Gemini không trả lời ({reason}).")
    cand = candidates[0]
    parts = (cand.get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    finish = cand.get("finishReason")
    if finish not in (None, "STOP", "MAX_TOKENS") or not text.strip():
        raise GeminiError(f"Gemini dừng bất thường ({finish or 'trả lời rỗng'}).")
    return text, finish


def generate(cfg, messages, *, post=None):
    """Gửi ``messages`` tới Gemini, trả ``{"text", "finish_reason", "model", "cached", "usage"}``.

    Ném ``GeminiError`` (chưa bật, thiếu khoá, lỗi mạng/HTTP, bị chặn) hoặc ``QuotaExceeded``. Thông báo lỗi không
    chứa khoá. ``post`` thay ``httpx.post`` trong test.
    """
    gcfg = cfg["gemini"]
    if not gcfg.get("enabled"):
        raise GeminiError("Gemini đang tắt (gemini.enabled: false).")
    key = api_key()
    if key is None:
        raise GeminiError(f"Chưa có {API_KEY_ENV} trong .env.")
    model = gcfg["model"]
    body = _request_body(gcfg, messages)
    cache_file = _state_dir(cfg) / "cache" / f"{_cache_key(model, body)}.json"
    if gcfg.get("cache", True) and cache_file.is_file():
        try:
            saved = json.loads(cache_file.read_text(encoding="utf-8"))
            return {**saved, "cached": True}
        except ValueError:
            pass  # file cache hỏng: gọi lại
    _check_base_url(gcfg["base_url"])
    day = _reserve_call(cfg)
    if post is None:
        import httpx

        post = httpx.post
    url = f"{gcfg['base_url'].rstrip('/')}/v1beta/models/{model}:generateContent"
    try:
        r = post(url, json=body, headers={"x-goog-api-key": key, "Content-Type": "application/json"},
                 timeout=float(gcfg["timeout_s"]))
    except Exception as exc:  # lỗi mạng: không đưa chi tiết request (có header chứa khoá) vào thông báo
        if type(exc).__name__ == "ConnectError":  # chưa gửi được yêu cầu: không tính lượt
            _refund_call(cfg, day)
        raise GeminiError(f"Không kết nối được Gemini ({type(exc).__name__}).") from None
    if r.status_code == 429:
        # Có thể là giới hạn theo phút chứ chưa hết ngày: bên gọi chỉ bỏ qua Gemini cho lần này.
        raise QuotaExceeded("Google báo vượt giới hạn Gemini (HTTP 429).")
    if r.status_code != 200:
        try:
            message = (r.json().get("error") or {}).get("message", "")
        except ValueError:
            message = ""
        raise GeminiError(f"Gemini trả lỗi HTTP {r.status_code}: {message.replace(key, '***')[:200]}")
    try:
        data = r.json()
    except ValueError:
        raise GeminiError("Gemini trả phản hồi không phải JSON.") from None
    text, finish = _parse(data)
    result = {"text": text, "finish_reason": finish, "model": data.get("modelVersion") or model,
              "usage": data.get("usageMetadata") or {}}
    if gcfg.get("cache", True) and finish in (None, "STOP"):  # câu bị cắt (MAX_TOKENS) không lưu, lần sau hỏi lại
        try:
            _write_atomic(cache_file, json.dumps(result, ensure_ascii=False))
        except OSError as exc:  # lỗi ghi cache không làm mất câu trả lời đã nhận
            log.warning("Không ghi được cache Gemini: %s", exc)
    return {**result, "cached": False}
