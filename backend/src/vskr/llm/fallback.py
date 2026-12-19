"""Chuỗi nhà cung cấp LLM miễn phí làm đường phụ cho Gemini (kế hoạch 09), gọi API tương thích OpenAI bằng ``httpx``.

- Danh sách ``llm_fallback.providers`` được thử theo thứ tự; bên nào hết lượt (429), lỗi 5xx, quá thời gian chờ hoặc
  thiếu khoá thì chuyển sang bên kế tiếp. Hết mọi bên thì ném ``ProviderError`` (là ``GeminiError``) để bên gọi giữ
  câu trả lời local.
- Mỗi bên đúng một khoá, đọc từ biến môi trường ``api_key_env`` (do ``.env`` nạp). Khoá không vào log hay thông báo lỗi.
- Cooldown theo từng bên, lưu trong bộ nhớ tiến trình: 429 theo ``Retry-After``; ``Retry-After`` từ
  ``daily_threshold_s`` trở lên (hoặc 401/402/403) nghỉ tới nửa đêm theo ``reset_tz``; 5xx/quá thời gian chờ/lỗi mạng nghỉ
  ``cooldown_error_s``. Mọi con số đọc từ YAML, thiếu khoá cấu hình thì báo đúng tên khoá.
- Bên gọi chỉ được đưa nguồn đã qua ``access.visibility.shareable_outside`` (``router.ask_gemini`` được ``Service`` lọc
  trước); module này không tự kiểm quyền.
"""
import datetime
import logging
import re
import threading
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import gemini

log = logging.getLogger(__name__)

_KEY_ENV_RE = re.compile(r"^[A-Z][A-Z0-9_]*_API_KEY$")
_LOCK = threading.Lock()
_cooldowns = {}  # tên bên -> (thời điểm hết nghỉ theo time.time, lý do)
_clock = time.time

_TOP_KEYS = ("enabled", "cooldown_default_s", "cooldown_error_s", "daily_threshold_s", "providers")
_PROVIDER_KEYS = ("name", "enabled", "base_url", "api_key_env", "model", "temperature", "max_output_tokens",
                  "timeout_s", "num_ctx", "reset_tz")


class ProviderError(gemini.GeminiError):
    """Mọi bên phụ đều không trả lời được, hoặc cấu hình sai; bên gọi quay về model local."""


def reset_state():
    """Xoá mọi cooldown (dùng trong test)."""
    with _LOCK:
        _cooldowns.clear()


def _require(section, key, path):
    if key not in section or section[key] is None:
        raise ProviderError(f"Thiếu khoá cấu hình {path}.{key} trong models.yaml.")
    return section[key]


def settings(cfg):
    """Mục ``llm_fallback`` đã kiểm đủ khoá (chỉ kiểm bên có ``enabled: true``). Ném ``ProviderError`` nêu đúng tên khoá."""
    section = cfg.get("llm_fallback")
    if section is None:
        raise ProviderError("Thiếu mục cấu hình llm_fallback trong models.yaml.")
    for key in _TOP_KEYS:
        _require(section, key, "llm_fallback")
    for i, provider in enumerate(section["providers"]):
        path = f"llm_fallback.providers[{i}]"
        _require(provider, "enabled", path)
        if not provider["enabled"]:
            continue
        for key in _PROVIDER_KEYS:
            _require(provider, key, path)
        if not _KEY_ENV_RE.match(str(provider["api_key_env"])):
            raise ProviderError(f"{path}.api_key_env phải có dạng TÊN_API_KEY (chữ in hoa, số, gạch dưới).")
    return section


def enabled(cfg):
    """Cờ chung ``llm_fallback.enabled`` (mặc định tắt, thiếu mục cũng coi là tắt)."""
    return bool((cfg.get("llm_fallback") or {}).get("enabled"))


def _key(provider):
    import os

    return os.environ.get(provider["api_key_env"], "").strip() or None


def active_providers(cfg):
    """Các bên bật trong cấu hình và đã có khoá, theo thứ tự thử. Rỗng khi cờ chung tắt."""
    if not enabled(cfg):
        return []
    section = settings(cfg)
    return [p for p in section["providers"] if p["enabled"] and _key(p) is not None]


def available(cfg):
    """Có ít nhất một bên phụ sẵn sàng (cờ chung bật, bên đó bật và có khoá). Cấu hình sai thì coi là không có."""
    try:
        return bool(active_providers(cfg))
    except ProviderError as exc:
        log.warning("Cấu hình llm_fallback không hợp lệ, bỏ qua đường phụ: %s", exc)
        return False


def _seconds_to_midnight(tz_name, now):
    try:
        tz = ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        tz = datetime.timezone.utc
    local = datetime.datetime.fromtimestamp(now, tz)
    nxt = (local + datetime.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return (nxt - local).total_seconds()


def _cool(name, seconds, reason):
    with _LOCK:
        _cooldowns[name] = (_clock() + seconds, reason)


def cooling(name):
    """Số giây còn phải nghỉ của bên ``name`` (0 nếu không nghỉ)."""
    with _LOCK:
        entry = _cooldowns.get(name)
        if entry is None:
            return 0.0
        left = entry[0] - _clock()
        if left <= 0:
            del _cooldowns[name]
            return 0.0
        return left


def _retry_after(response):
    """``Retry-After`` dạng số giây, hoặc ``None`` khi thiếu/không đọc được (dạng ngày giờ HTTP không dùng)."""
    raw = response.headers.get("retry-after")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if value >= 0 else None


def _messages_body(provider, messages):
    return {"model": provider["model"], "messages": [{"role": m["role"], "content": m["content"]} for m in messages],
            "temperature": float(provider["temperature"]), "max_tokens": int(provider["max_output_tokens"])}


def _call(section, provider, messages, transport):
    """Gọi một bên. Trả ``{"text", "finish_reason", "model", "usage"}``; ném ``ProviderError`` (đã đặt cooldown nếu cần)."""
    import httpx

    name = provider["name"]
    key = _key(provider)
    try:
        gemini._check_base_url(provider["base_url"])
    except gemini.GeminiError:
        raise ProviderError(f"llm_fallback: base_url của {name} phải là https:// (http chỉ cho loopback).") from None
    url = f"{provider['base_url'].rstrip('/')}/chat/completions"
    try:
        with httpx.Client(transport=transport, timeout=float(provider["timeout_s"])) as client:
            r = client.post(url, json=_messages_body(provider, messages),
                            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    except httpx.TimeoutException:
        _cool(name, float(section["cooldown_error_s"]), "timeout")
        raise ProviderError(f"{name} quá thời gian chờ.") from None
    except httpx.HTTPError as exc:  # không đưa chi tiết request (có header chứa khoá) vào thông báo
        _cool(name, float(section["cooldown_error_s"]), "network")
        raise ProviderError(f"Không kết nối được {name} ({type(exc).__name__}).") from None
    status = r.status_code
    if status == 429:
        wait = _retry_after(r)
        if wait is None:
            wait = float(section["cooldown_default_s"])
        if wait >= float(section["daily_threshold_s"]):
            wait = _seconds_to_midnight(provider["reset_tz"], _clock())
        _cool(name, wait, "rate_limited")
        raise gemini.QuotaExceeded(f"{name} báo vượt giới hạn (HTTP 429).")
    if status in (401, 402, 403):
        _cool(name, _seconds_to_midnight(provider["reset_tz"], _clock()), f"http_{status}")
        raise ProviderError(f"{name} từ chối khoá hoặc hết credit (HTTP {status}).")
    if status >= 500:
        _cool(name, float(section["cooldown_error_s"]), f"http_{status}")
        raise ProviderError(f"{name} trả lỗi HTTP {status}.")
    if status != 200:
        raise ProviderError(f"{name} trả lỗi HTTP {status}.")
    try:
        data = r.json()
        choice = data["choices"][0]
        text = choice["message"]["content"] or ""
    except (ValueError, KeyError, IndexError, TypeError):
        raise ProviderError(f"{name} trả phản hồi sai định dạng.") from None
    if not text.strip():
        raise ProviderError(f"{name} trả lời rỗng.")
    finish = "MAX_TOKENS" if choice.get("finish_reason") == "length" else "STOP"
    return {"text": text, "finish_reason": finish, "model": data.get("model") or provider["model"],
            "usage": data.get("usage") or {}}


def generate(cfg, build_messages, *, budget, allow_repack, overrides=None, transport=None):
    """Thử lần lượt các bên phụ; trả ``(kết quả, thông tin)`` của bên đầu tiên trả lời được.

    ``build_messages(num_ctx)`` dựng tin nhắn theo ngân sách nguồn (token). ``budget`` là ngân sách bên gọi yêu cầu;
    ``allow_repack`` cho phép gói lại theo ``min(budget, providers[].num_ctx)``. Khi không cho gói lại (tóm tắt cả video, ghi
    chú "toàn bộ nội dung" chỉ đúng với đúng ngân sách đó), bên có ``num_ctx`` nhỏ hơn ``budget`` bị bỏ qua mà không cooldown.
    ``overrides`` (``max_output_tokens``, ``timeout_s``) thay khoá cùng tên của từng bên cho riêng lần gọi này.
    Thông tin gồm ``provider``, ``model``, ``tried`` (``[{"provider", "outcome"}]``, không có khoá). ``transport`` thay
    transport của ``httpx`` trong test.
    """
    section = settings(cfg)
    tried = []
    for provider in active_providers(cfg):
        provider = {**provider, **(overrides or {})}
        name = provider["name"]
        left = cooling(name)
        if left > 0:
            tried.append({"provider": name, "outcome": f"cooldown {int(left)}s"})
            continue
        own = int(provider["num_ctx"])
        if own < budget and not allow_repack:
            tried.append({"provider": name, "outcome": "ngữ cảnh nhỏ hơn yêu cầu"})
            continue
        try:
            out = _call(section, provider, build_messages(min(budget, own)), transport)
        except ProviderError as exc:
            tried.append({"provider": name, "outcome": str(exc)})
            continue
        except gemini.QuotaExceeded as exc:
            tried.append({"provider": name, "outcome": str(exc)})
            continue
        tried.append({"provider": name, "outcome": "ok"})
        return out, {"provider": name, "model": out["model"], "tried": tried}
    detail = "; ".join(f"{t['provider']}: {t['outcome']}" for t in tried) or "không có bên phụ nào sẵn sàng"
    raise ProviderError(f"Mọi nhà cung cấp phụ đều không trả lời ({detail}).")
