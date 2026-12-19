"""Bộ chọn đường: Ollama trả lời trước, chỉ hỏi Gemini khi cần (bậc thang của ROADMAP mục 2.3).

Lúc nào hỏi Gemini (``escalation_reason``):
- ``local_refused``: Ollama trả "không tìm thấy" dù bước tìm kiếm đã có nguồn (câu bị cổng ``min_score`` chặn thì không
  có nguồn, coi là ngoài học liệu, không hỏi Gemini). Vai trò được phép ở ``gemini.escalate_on_refusal_roles``.
- ``deep``: người hỏi bấm "Hỏi sâu" (vai trò ở ``gemini.deep_roles``, mặc định chỉ admin).
Khách không bao giờ kích hoạt Gemini. Câu hỏi theo mốc/khoảng thời gian chưa qua Gemini (chưa đo).

Chỉ nguồn qua ``visibility.shareable_outside`` được gửi đi (``public`` không có chủ, hoặc admin đã duyệt công khai);
không còn nguồn nào như vậy thì không gọi. Câu trả lời của Gemini phải có trích dẫn và mọi số [n] phải là nguồn có thật, không thì giữ câu
trả lời local (ROADMAP mục 2.3, bước 4). Lỗi, hết lượt hay mất mạng cũng giữ câu trả lời local.

Hạn chế đã biết: chỉ kiểm số trích dẫn, chưa kiểm nội dung từng câu với nguồn (bước kiểm ``answer_check`` ở nhánh
riêng, chưa gộp); câu Gemini diễn đạt kiểu "tài liệu không đề cập… [1]" vẫn được coi là trả lời. Trích dẫn dạng
"[1-3]" không được đọc (giống ``qa.extract_citations``).
"""
import logging
import re

from .. import qa
from . import fallback, gemini

ROLES = ("admin", "user", "guest")
CANONICAL_OVERVIEW_QUESTION = "Hãy tóm tắt có cấu trúc toàn bộ nội dung chính của video bài giảng này."
_CITE_NUMBERS = re.compile(r"\[\s*(?:Nguồn\s*)?(\d+(?:\s*[,;]\s*(?:Nguồn\s*)?\d+)*)\s*\]", re.IGNORECASE)


def external_available(cfg):
    """Có đường ngoài máy sẵn sàng: Gemini (bật + có khoá) hoặc, khi ``llm_fallback.enabled``, một bên phụ có khoá."""
    return gemini.available(cfg) or fallback.available(cfg)


def escalation_reason(cfg, res, hits, *, role, deep=False):
    """Lý do chuyển câu hỏi lên Gemini (``"deep"``, ``"local_refused"``) hoặc ``None``."""
    gcfg = cfg.get("gemini") or {}
    if role == "guest" or not external_available(cfg):
        return None
    if deep and role in (gcfg.get("deep_roles") or []):
        return "deep"
    if not res.get("found") and hits and role in (gcfg.get("escalate_on_refusal_roles") or []):
        return "local_refused"
    return None


def overview_allowed(cfg, *, role):
    """``True`` khi Gemini sẵn sàng, ``gemini.overview`` bật và ``role`` nằm trong ``gemini.overview_roles``."""
    gcfg = cfg.get("gemini") or {}
    return bool(gcfg.get("overview")) and role in (gcfg.get("overview_roles") or []) and external_available(cfg)


def _cited_numbers(text):
    return [int(n) for m in _CITE_NUMBERS.finditer(text) for n in re.findall(r"\d+", m.group(1))]


def ask_gemini(cfg, question, hits, *, term_weights=None, note=None, max_output_tokens=None, num_ctx=None,
               timeout_s=None, generate=None, fallback_transport=None):
    """Hỏi Gemini với ``hits`` (đã lọc chỉ còn nguồn công khai). Trả ``(kết quả kiểu answer_question hoặc None, info)``.

    Prompt giống hệt lần hỏi Ollama (``qa.build_messages``), nhưng ngân sách nguồn theo ``gemini.num_ctx`` (cửa sổ lớn
    nên ít phải cắt nguồn). ``None`` khi Gemini cũng từ chối, bị cắt giữa chừng, không trích dẫn hoặc trích số nguồn
    không có. Ném ``gemini.GeminiError`` / ``gemini.QuotaExceeded`` để bên gọi giữ câu trả lời local.

    ``num_ctx`` thay ``gemini.num_ctx`` làm ngân sách nguồn; ``max_output_tokens`` và ``timeout_s`` thay khoá cùng tên
    của ``gemini`` cho riêng lần gọi này, ghi đè trên bản sao (``cfg`` không đổi). Tóm tắt cả video dùng chúng để có
    ngân sách, trần trả lời và thời gian chờ riêng.

    Khi ``llm_fallback.enabled`` bật và Gemini lỗi/hết lượt/chưa sẵn sàng thì thử lần lượt các bên phụ (``llm.fallback``);
    ``num_ctx`` do bên gọi đặt (tóm tắt cả video) thì bên phụ có ngữ cảnh nhỏ hơn bị bỏ qua thay vì gói lại, vì ghi chú
    "toàn bộ nội dung" chỉ đúng với đúng ngân sách đó. ``info["provider"]``/``info["model"]`` ghi bên đã trả lời.
    Cờ tắt thì đường chạy y như trước.
    """
    generate = generate or gemini.generate
    budget = int(cfg["gemini"]["num_ctx"] if num_ctx is None else num_ctx)
    messages = qa.build_messages(question, hits, num_ctx=budget,
                                 packing=cfg["llm"].get("context_packing", "extract"), term_weights=term_weights,
                                 note=note)
    overrides = {}
    if max_output_tokens is not None:
        overrides["max_output_tokens"] = int(max_output_tokens)
    if timeout_s is not None:
        overrides["timeout_s"] = float(timeout_s)
    call_cfg = {**cfg, "gemini": {**cfg["gemini"], **overrides}} if overrides else cfg
    provider = "gemini"
    tried = None
    if not fallback.enabled(cfg):
        out = generate(call_cfg, messages)
    else:
        try:
            if not gemini.available(cfg):
                raise gemini.GeminiError("Gemini chưa sẵn sàng (tắt hoặc thiếu khoá).")
            out = generate(call_cfg, messages)
        except gemini.GeminiError as primary_exc:
            logging.warning("Gemini không trả lời được, thử đường phụ: %s", primary_exc)

            def build(n):
                return qa.build_messages(question, hits, num_ctx=n, packing=cfg["llm"].get("context_packing", "extract"),
                                         term_weights=term_weights, note=note)

            out, fb_info = fallback.generate(cfg, build, budget=budget, allow_repack=num_ctx is None,
                                             overrides=overrides, transport=fallback_transport)
            provider, tried = fb_info["provider"], fb_info["tried"]
    text = qa.strip_think(out["text"]).strip()
    info = {"model": out.get("model"), "cached": bool(out.get("cached")), "n_sources": len(hits)}
    if tried is not None:
        info.update(provider=provider, tried=tried)
    if qa.is_not_found(text):
        info["status"] = "refused"
        return None, info
    if out.get("finish_reason") == "MAX_TOKENS":
        info["status"] = "truncated"
        return None, info
    numbers = _cited_numbers(text)
    if not numbers:
        info["status"] = "no_citation"
        return None, info
    if any(not 1 <= n <= len(hits) for n in numbers):
        info["status"] = "bad_citation"
        return None, info
    info["status"] = "answered"
    return {"answer": text, "found": True, "cited": True, "no_sources": False,
            "source_ns": qa.extract_citations(text, len(hits))}, info
