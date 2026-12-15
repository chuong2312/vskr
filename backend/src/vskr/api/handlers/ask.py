"""Hỏi đáp: kiểm tra câu hỏi, mượn service dùng chung rồi gọi truy hồi + LLM.

Câu hỏi chỉ nhắc tới ngữ cảnh cũ ("ý trên là gì?") bị từ chối sớm, vì mỗi câu được truy hồi độc lập.
"""
import logging
import re
from typing import Literal, Optional

from fastapi import HTTPException
from pydantic import BaseModel, Field

from ...config import load_config

from .runtime import (
    _acquire_service, _gpu_model_lock, _init_service, _release_service, _safe_diagnostic, state,
)


MAX_QUESTION_CHARS = int(load_config()["limits"]["max_question_chars"])


class AskRequest(BaseModel):
    """Câu hỏi (tối đa ``limits.max_question_chars`` ký tự), chế độ tìm kiếm và phạm vi video/mốc thời gian tuỳ chọn."""
    question: str = Field(max_length=MAX_QUESTION_CHARS)
    mode: Optional[str] = None
    video_id: Optional[str] = Field(default=None, max_length=256)
    time_from: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)
    time_to: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)
    intent: Optional[Literal["overview"]] = None  # nút "Tóm tắt video": coi là câu tổng quan; giá trị khác bị từ chối (422)
    deep: bool = False  # "Hỏi sâu": chuyển lên Gemini (chỉ luồng quản trị, vai trò trong gemini.deep_roles)


_CONTEXT_REFERENCE = re.compile(
    r"\b(?:hồi\s+nãy|vừa\s+rồi|ý\s+trên|câu\s+trước|ở\s+trên|như\s+trên|cái\s+đó|nó)\b",
    re.IGNORECASE,
)
_SPECIFIC_TOPIC = re.compile(r"\bvề\s+([\w-]+)", re.IGNORECASE)
_FOLLOWUP_FILLER = {
    "cái", "đó", "nó", "ý", "là", "gì", "sao", "thế", "vậy", "ở", "trên",
    "vừa", "rồi", "hồi", "nãy", "trước", "như", "cho", "mình", "tôi", "bạn",
    "của", "về", "thì", "này", "giúp", "nói", "thầy", "cô", "em", "nghĩa",
    "mốc", "thời", "gian",
}
_FOLLOWUP_FILLER_PHRASES = re.compile(r"\b(?:nghĩa\s+là\s+gì|mốc\s+thời\s+gian)\b", re.IGNORECASE)
_GENERIC_TOPICS = {"cái", "đó", "nó", "này", "điều", "ý", "phần"}


def _is_contextless_followup(question: str) -> bool:
    normalized = re.sub(r"[^\w\s-]", " ", question.casefold())
    if not _CONTEXT_REFERENCE.search(normalized):
        return False
    topic = _SPECIFIC_TOPIC.search(normalized)
    if topic and topic.group(1) not in _GENERIC_TOPICS:
        return False
    remaining = _CONTEXT_REFERENCE.sub(" ", normalized)
    remaining = _FOLLOWUP_FILLER_PHRASES.sub(" ", remaining)
    words = [word for word in re.findall(r"\w+", remaining) if word not in _FOLLOWUP_FILLER]
    return len(words) <= 3


def ask(req: AskRequest, *, mode_override=None, use_request_mode=True, admin=False, owner_id=None,
        shared_only=False, allowed_sources=None, project_id=None, time_video_id=None, time_from=None, time_to=None,
        guest=False):
    """Trả lời một câu hỏi bằng service dùng chung (``req.intent`` chuyển cho ``Service.ask``).

    Từ chối sớm câu hỏi chỉ nhắc tới ngữ cảnh cũ. Người học và khách không được chọn chế độ
    (``use_request_mode=False``). Khi ``use_request_mode=True`` (luồng quản trị), hàm kiểm tra thêm
    ``req.video_id``, ``req.time_from`` và ``req.time_to`` để khoanh vùng đúng một video và khoảng thời gian.
    ``time_video_id``, ``time_from``, ``time_to`` chuyển thẳng cho ``Service.ask`` để hỏi theo mốc thời gian của một
    video; ``guest`` báo người hỏi là khách (giới hạn khoảng thời gian thấp hơn). Câu hỏi xin khoá GPU ở lớp ưu tiên
    (xếp trước các bước job đang chờ); chờ quá ``limits.ask_gpu_wait_s`` giây thì trả 503 kèm Retry-After.
    """
    q = req.question.strip()
    if not q:
        raise HTTPException(400, "Câu hỏi trống")
    mode = req.mode if use_request_mode else mode_override
    if mode not in (None, "vector", "bm25", "hybrid", "graph", "hybrid_graph"):
        raise HTTPException(400, "mode phải là vector, bm25, hybrid, graph hoặc hybrid_graph")
    req_video_id = None
    if use_request_mode:
        req_video_id = (req.video_id or "").strip() or None
        if (req.time_from is not None or req.time_to is not None) and req_video_id is None:
            raise HTTPException(422, "Cần chọn một video khi hỏi theo mốc thời gian.")
        if req.time_to is not None and req.time_from is None:
            raise HTTPException(422, "time_to cần đi kèm time_from.")
        if req.time_from is not None:
            time_max_s = float(load_config()["retrieval"]["time_max_s"])
            if req.time_from > time_max_s or (
                req.time_to is not None and (req.time_to > time_max_s or req.time_to < req.time_from)
            ):
                raise HTTPException(
                    422,
                    f"Mốc thời gian không hợp lệ (0 đến {int(time_max_s)} giây, time_to không nhỏ hơn time_from).",
                )
    if _is_contextless_followup(q):
        return {
            "answer": "Mình chưa thấy câu hỏi trước nên chưa biết bạn đang nhắc đến phần nào. Bạn hãy nêu rõ tên khái niệm hoặc nội dung cần hỏi, ví dụ: «Hàm sigmoid là gì?».",
            "found": False, "cited": False, "sources": [],
        }
    try:
        service = _acquire_service()
        if service is None:
            _init_service()
            service = _acquire_service()
        if service is None:
            logging.error("Question request rejected: VSKR service is not ready: %s", state["error"])
            raise HTTPException(
                503,
                "Hệ thống đang cập nhật học liệu, thử lại sau ít phút",
                headers={"Retry-After": "10"},
            )
        try:
            if use_request_mode and req_video_id is not None:
                if req_video_id not in service.meta:
                    raise HTTPException(404, "Không tìm thấy video.")
                call_allowed_sources = {req_video_id}
                call_time_video_id = req_video_id
                call_time_from = req.time_from
                call_time_to = req.time_to
            else:
                call_allowed_sources = allowed_sources
                call_time_video_id = time_video_id
                call_time_from = time_from
                call_time_to = time_to
            return service.ask(q, mode=mode, llm_lock=_gpu_model_lock.interactive,
                               lock_timeout=load_config()["limits"]["ask_gpu_wait_s"],
                               owner_id=owner_id, shared_only=shared_only, allowed_sources=call_allowed_sources,
                               project_id=project_id, admin=admin,
                               time_video_id=call_time_video_id, time_from=call_time_from, time_to=call_time_to,
                               guest=guest, deep=bool(req.deep) if use_request_mode else False,
                               intent=req.intent)
        finally:
            _release_service(service)
    except HTTPException:
        raise
    except RuntimeError as e:
        from ...service import ModelBusyError

        if isinstance(e, ModelBusyError):
            raise HTTPException(
                503,
                "Mô hình đang bận xử lý tác vụ khác. Vui lòng thử lại sau ít phút.",
                headers={"Retry-After": "10"},
            ) from e
        logging.exception("Question answering failed")
        detail = _safe_diagnostic(e) if admin else "Hiện chưa thể trả lời câu hỏi. Vui lòng thử lại sau."
        raise HTTPException(502, detail) from e
    except Exception as e:
        logging.exception("Question answering failed")
        detail = _safe_diagnostic(e) if admin else "Hiện chưa thể trả lời câu hỏi. Vui lòng thử lại sau."
        raise HTTPException(502, detail) from e
