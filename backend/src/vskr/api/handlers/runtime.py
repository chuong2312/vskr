"""Trạng thái dùng chung của server: service (index + model), các khoá GPU/index và trạng thái hệ thống.

Mọi module khác trong ``handlers`` lấy trạng thái từ đây, nên đây là nơi duy nhất giữ biến toàn cục.
Job chạy tuần tự trên một luồng (``_job_executor``) để không vượt 8 GB VRAM; ``_jobs`` chỉ là bộ đệm RAM; trạng thái job được
ghi vào SQLite (``job_store``) và nạp lại khi khởi động.
"""
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from ...config import load_config
from ...qa import ollama_url
from ...retrieval.index import load_meta
from ...access import accounts
from .gpu_lock import PriorityGpuLock


state = {"service": None, "error": None, "failed_at": 0.0}


_lock = threading.Lock()
_service_use_lock = threading.RLock()
_active_service_users = {}


def _gpu_interactive_burst():
    """Số lần cấp liên tiếp tối đa cho câu hỏi khi có bước job đang chờ (``limits.gpu_interactive_burst``)."""
    return load_config()["limits"]["gpu_interactive_burst"]


# Bước job xin khoá ở lớp nền (``with _gpu_model_lock``); câu hỏi xin qua ``_gpu_model_lock.interactive``.
_gpu_model_lock = PriorityGpuLock(_gpu_interactive_burst)
_jobs_lock = threading.Lock()
_index_build_lock = threading.RLock()
_ollama_status_lock = threading.Lock()
_ollama_status_cache = {"checked_at": 0.0, "connected": False}
_jobs = {}
_job_reservations = {}
_job_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vskr-pipeline")


def _acquire_service():
    """Mượn service hiện tại (tăng bộ đếm người dùng) để việc tải lại chỉ mục không đóng service đang được dùng.

    Gọi ``_release_service`` sau khi dùng xong.
    """
    with _service_use_lock:
        service = state["service"]
        if service is not None:
            service_id = id(service)
            _active_service_users[service_id] = _active_service_users.get(service_id, 0) + 1
        return service


def _close_service(service):
    """Giải phóng mô hình nhúng của một service đã bị thay; lỗi chỉ ghi log."""
    embedder = getattr(service, "embedder", None)
    close = getattr(embedder, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            logging.exception("Could not close retired VSKR embedder")


def _replace_service(service, error=None):
    """Thay service dùng chung; service cũ được đóng ngay nếu không còn ai mượn, không thì đóng khi người cuối trả."""
    close_previous = None
    with _service_use_lock:
        previous = state["service"]
        state["service"] = service
        state["error"] = error
        if previous is not None and _active_service_users.get(id(previous), 0) == 0:
            close_previous = previous
    if close_previous is not None:
        _close_service(close_previous)


def _release_service(service):
    """Trả service đã mượn; nếu đây là người cuối dùng một service đã bị thay thì đóng nó."""
    close_retired = False
    service_id = id(service)
    with _service_use_lock:
        active = _active_service_users.get(service_id, 0)
        if active <= 1:
            _active_service_users.pop(service_id, None)
            close_retired = state["service"] is not service
        else:
            _active_service_users[service_id] = active - 1
    if close_retired:
        _close_service(service)


def _init_service(*, force=False):
    """Nạp chỉ mục và mô hình nhúng thành service dùng chung.

    Gọi lại được: sau khi chạy ``vskr index``, route admin ``POST /api/reload`` nạp bản mới mà không cần
    khởi động lại server (giao diện admin hiện chưa có nút cho route này). Lỗi được ghi vào
    ``state["error"]``; trong 30 giây sau một lần lỗi sẽ không thử lại, trừ khi ``force``. Trả ``True`` khi
    đã thay service mới, ``False`` khi không nạp được (service cũ nếu có vẫn chạy) hoặc đang trong 30 giây
    chờ thử lại.
    """
    with _lock:
        if (not force and state["service"] is None and state.get("failed_at", 0)
                and time.time() - state["failed_at"] < 30):
            return False
        try:
            accounts.migrate_legacy_guest_owners()
            from ...service import Service

            replacement = Service(load_config())
            _replace_service(replacement)
            replacement.start_overview_warmup()  # dựng sẵn cổng câu tổng quan ở luồng nền nếu cờ bật
            state["failed_at"] = 0.0
            return True
        except Exception as e:  # chưa có chỉ mục, thiếu thư viện...
            logging.exception("Could not initialize VSKR service")
            state["failed_at"] = time.time()
            state["error"] = f"{type(e).__name__}: {e}"
            return False


def status():
    """Trạng thái gọn: chỉ mục sẵn sàng chưa, lỗi gần nhất, GPU có bận không và bao nhiêu câu hỏi/bước job đang xếp hàng chờ, tác vụ đang chạy ở bước nào."""
    with _jobs_lock:
        running = next((job for job in _jobs.values() if job.get("status") == "running"), None)
    return {"ready": state["service"] is not None, "error": state["error"],
            "gpu_busy": _gpu_model_lock.locked(), "gpu_waiting": _gpu_model_lock.waiting(), "phase": running.get("phase") if running else None}


def _safe_diagnostic(value):
    text = str(value or "").splitlines()[0].strip()
    text = re.sub(r"(?i)\b(password|token|secret|api[_ -]?key)\s*[:=]\s*\S+", r"\1=[đã ẩn]", text)
    text = re.sub(r"(?i)\b(bearer|authorization)\s+\S+", r"\1 [đã ẩn]", text)
    text = re.sub(r"https?://[^\s/@:]+:[^\s/@]+@", "https://[credential]@", text)
    text = re.sub(r"https?://[^\s/?#]+\?[^\s#]+", lambda match: match.group(0).split("?", 1)[0] + "?[tham số ẩn]", text)
    text = re.sub(r"(?<![\w])(?:[A-Za-z]:)?[/\\](?:[^\s,;]+)", "[đường dẫn ẩn]", text)
    return text[:300]


def _reranker_status(cfg):
    """Trạng thái model xếp hạng lại cho admin: off/idle/loading/ready/failed; không nạp model."""
    rcfg = cfg["retrieval"]["rerank"]
    if not rcfg["enabled"]:
        return {"enabled": False, "state": "off", "error": "", "retry_in_s": None}
    from ...retrieval.reranker import reranker_status

    info = reranker_status(rcfg)
    return {"enabled": True, "state": info["state"], "error": _safe_diagnostic(info["error"]) if info["error"] else "",
            "retry_in_s": info["retry_in_s"]}


def admin_status():
    """Trạng thái đầy đủ cho admin: thêm số video/tài liệu, thông tin chỉ mục và kết nối Ollama (kiểm tra lại tối đa mỗi 5 giây)."""
    full = status()
    service = state["service"]
    if full["error"]:
        error_type, _, message = full["error"].partition(":")
        full["error"] = {"type": error_type[:80], "detail": _safe_diagnostic(message)}
    videos_count = len(service.meta) if service else len(load_meta(load_config()))
    documents_count = len(service.document_meta) if service else 0
    index_info = {}
    if service:
        info = service.index.info or {}
        index_info = {
            key: info[key]
            for key in ("created_at", "version")
            if isinstance(info.get(key), (str, int, float))
        }
        index_info["chunk_count"] = info.get("chunk_count", info.get("n_chunks", len(service.index.chunks)))
        documents_count = len({chunk.get("document_id") for chunk in service.index.chunks if chunk.get("document_id")})
        videos_count = len({chunk.get("video_id") for chunk in service.index.chunks if chunk.get("video_id")})
    now = time.monotonic()
    with _ollama_status_lock:
        if now - _ollama_status_cache["checked_at"] >= 5:
            connected = False
            try:
                import httpx

                connected = httpx.get(ollama_url(load_config()["llm"], "/api/tags"), timeout=1.0).is_success
            except Exception:
                pass
            _ollama_status_cache.update({"checked_at": now, "connected": connected})
        ollama_connected = _ollama_status_cache["connected"]
    full.update({
        "reranker": _reranker_status(load_config()),
        "video_count": videos_count,
        "document_count": documents_count,
        "index": index_info,
        "ollama_connected": ollama_connected,
    })
    return full


def reload_index():
    """Nạp lại chỉ mục sau khi chạy lại ``vskr index`` (kể cả khi đổi chunk/embedding) mà không cần khởi động lại server.

    Trả trạng thái admin kèm ``reload_ok`` (``False`` nếu không nạp được và vẫn dùng service cũ)."""
    reload_ok = _init_service(force=True)
    return {**admin_status(), "reload_ok": reload_ok}
