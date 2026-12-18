"""Hàng đợi nạp học liệu: tải video hoặc tài liệu, trích frame và OCR, chạy ASR, VLM rồi dựng lại chỉ mục.

Mỗi job đi qua: giữ chỗ (``_reserve_job_slot``) → xếp hàng (``_queue_job``) → chạy trên luồng
riêng (``_process_ingest_job``). Bước OCR/VLM lỗi chỉ thành cảnh báo; video vẫn được lập chỉ mục
từ lời giảng.
"""
import logging
import os
import shutil
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from fastapi import File, Form, HTTPException, UploadFile

from ...config import data_dir, index_dir, load_config, role_limit, video_dir, videos_dir
from ...pipeline.documents import DocumentLimitError
from ...pipeline.ingest import check_duration, explain_download_error, ingest, ingest_file, probe_duration
from ...util import fmt_time, read_json, write_json
from ...access import audit, accounts
from ...pipeline.url_safety import UnsafeUrlError, validate_ingest_url
from . import job_store
from .runtime import (
    _gpu_model_lock, _index_build_lock, _init_service, _job_executor, _job_reservations, _jobs, _jobs_lock,
    _safe_diagnostic, state,
)

GENERIC_ERROR_MESSAGE = "Tác vụ thất bại. Xem nhật ký máy chủ."
# Loại lỗi mà người dùng tự xử lý được nên hiện nguyên lời giải thích (không chứa đường dẫn hay chi tiết nội bộ).
SHOWN_ERRORS = (job_store.SOURCE_REFUSED_ERROR, DocumentLimitError.__name__)


def _forget_jobs(kind, item_id):
    with _jobs_lock:
        matches = [(job_id, job) for job_id, job in _jobs.items()
                   if job.get("status") not in ("queued", "running") and
                   (job.get("document_id") if kind == "document" else job.get("video_id")) == item_id]
        for job_id, _job in matches:
            _jobs.pop(job_id, None)
            job_store.delete_job_record(job_id)
            source_path = (_job.get("_source") or {}).get("path")
            if source_path and kind == "document":
                Path(source_path).unlink(missing_ok=True)


def delete_job(job_id: str):
    """Xoá một tác vụ đã xong hoặc bị lỗi; file nguồn chỉ bị xoá nếu học liệu chưa vào chỉ mục."""
    cfg = load_config()
    with _index_build_lock:
        with _jobs_lock:
            job = _jobs.get(job_id)
            if not job or job.get("status") not in ("done", "error"):
                raise HTTPException(409, "Chỉ có thể xóa tác vụ đã hoàn tất hoặc bị lỗi.")
            previous_status = job["status"]
            job["status"] = "deleting"
            job_store.save_job(job)  # sập giữa lúc xoá thì khởi động lại biết job đang xoá dở
            source = dict(job.get("_source") or {})
            video_id = job.get("video_id") or source.get("video_id")
            document_id = job.get("document_id") or source.get("document_id")

        def is_indexed(kind, item_id):
            """Học liệu đã có trong chỉ mục chưa: xem service đang nạp trước, rồi tới ``chunks.json``."""
            if not item_id:
                return False
            service = state.get("service")
            if service and any(chunk.get(f"{kind}_id") == item_id for chunk in service.index.chunks):
                return True
            chunks_path = index_dir(cfg) / "chunks.json"
            if not chunks_path.is_file():
                return False
            try:
                return any(chunk.get(f"{kind}_id") == item_id for chunk in read_json(chunks_path))
            except (OSError, ValueError, TypeError):
                # Không đọc được chỉ mục một cách an toàn thì giữ lại file nguồn.
                return True

        try:
            video_is_indexed = is_indexed("video", video_id)
            document_is_indexed = is_indexed("document", document_id)

            if video_id and not video_is_indexed:
                root = videos_dir(cfg).resolve()
                target = video_dir(cfg, video_id).resolve()
                if target != root and target.is_relative_to(root):
                    shutil.rmtree(target, ignore_errors=True)

            document_root = (data_dir(cfg) / "documents").resolve()
            if document_id and not document_is_indexed:
                target = (document_root / document_id).resolve()
                if target != document_root and target.is_relative_to(document_root):
                    shutil.rmtree(target, ignore_errors=True)

            source_path = source.get("path")
            if source_path and source.get("kind") == "document":
                upload_root = (document_root / ".uploads").resolve()
                path = Path(source_path).resolve()
                if path != upload_root and path.is_relative_to(upload_root) and path.is_file():
                    path.unlink(missing_ok=True)

            with _jobs_lock:
                _jobs.pop(job_id, None)
                job_store.delete_job_record(job_id)
        except Exception:
            with _jobs_lock:
                current = _jobs.get(job_id)
                if current and current.get("status") == "deleting":
                    current["status"] = previous_status
                    job_store.save_job(current)
            raise
    return {"deleted": job_id}


def _update_job(job_id, **changes):
    with _jobs_lock:
        if job_id in _jobs:
            _jobs[job_id].update(changes)
            job_store.save_job(_jobs[job_id])


def _recover_index_dir():
    """Khôi phục thư mục chỉ mục sau khi tiến trình chết giữa hai lệnh ``os.replace`` trong ``_rebuild_index``.

    Chạy dưới ``_index_build_lock``. Thiếu ``index/`` mà còn ``.index.backup-*`` thì đổi tên bản mới nhất (theo
    mtime) về lại; xoá ``.index.staging-*`` còn sót; đã có ``index/`` thì xoá các ``.index.backup-*`` cũ.
    """
    idir = index_dir(load_config())
    parent = idir.parent
    if not parent.is_dir():
        return
    with _index_build_lock:
        backups = sorted(parent.glob(f".{idir.name}.backup-*"), key=lambda path: path.stat().st_mtime, reverse=True)
        if not idir.exists() and backups:
            os.replace(backups[0], idir)
            logging.warning("Thiếu thư mục chỉ mục (server tắt giữa lúc thay); đã khôi phục từ %s", backups[0].name)
            backups = backups[1:]
        if idir.exists():
            for backup in backups:
                shutil.rmtree(backup, ignore_errors=True)
        for staging in parent.glob(f".{idir.name}.staging-*"):
            shutil.rmtree(staging, ignore_errors=True)


def restore_jobs():
    """Nạp job từ DB vào RAM khi server khởi động; job đang chờ/chạy thành lỗi để người dùng bấm Thử lại.

    Trước khi nạp, xoá bản ghi job đã xong cũ hơn ``jobs.keep_done_days`` ngày (``null`` là giữ hết), để danh
    sách job không dài mãi. Job lỗi luôn được giữ.
    """
    try:
        _recover_index_dir()
    except Exception:  # lỗi khôi phục không được làm server không khởi động được
        logging.exception("Không khôi phục được thư mục chỉ mục; bỏ qua")
    try:
        keep_days = load_config()["jobs"]["keep_done_days"]
    except KeyError:
        logging.error("configs/models.yaml thiếu jobs.keep_done_days; không dọn job cũ")
        keep_days = None
    if keep_days is not None:
        try:
            cutoff = (datetime.now(timezone.utc) - timedelta(days=float(keep_days))).isoformat()
            purged = job_store.purge_done_jobs(cutoff)
            if purged:
                logging.info("Đã xoá %d job đã xong cũ hơn %s ngày", purged, keep_days)
        except Exception:  # dọn lỗi (DB hỏng, giá trị sai) thì vẫn nạp job như cũ
            logging.exception("Không dọn được job cũ; bỏ qua")
    try:
        restored = job_store.load_jobs()
    except Exception:  # DB hỏng không được làm server không khởi động được
        logging.exception("Không đọc được danh sách job đã lưu; bỏ qua")
        return 0
    with _jobs_lock:
        for job in restored:
            _jobs.setdefault(job["job_id"], job)
    return len(restored)


def _process_ingest_job(job_id, source):
    """Chạy một tác vụ trên luồng xử lý, rồi dựng lại chỉ mục.

    Tài liệu: đọc và chia mục. Video: tải hoặc ghi nhận file, dò cảnh, trích frame, OCR, ASR, VLM, rồi các bước
    slide/code (không có file hình hoặc OCR tắt thì bỏ bước tương ứng). Hạn mức theo
    vai trò (``source["limits"]``) ghi đè mục ``ingest`` trong cấu hình của tác vụ; các bước dùng GPU
    chạy dưới ``_gpu_model_lock``.
    """
    cfg = load_config()
    if source.get("limits"):
        cfg = dict(cfg)
        cfg["ingest"] = {**cfg.get("ingest", {}), **source["limits"]}
    warnings = []
    try:
        if source["kind"] == "document":
            _update_job(job_id, status="running", phase="document", message="Đang đọc và chia mục tài liệu…")
            from ...pipeline.documents import ingest_document

            meta = ingest_document(
                source["path"], cfg, document_id=source["document_id"],
                owner_id=source.get("owner_id"), project_id=source.get("project_id"),
            )
            if source.get("owner_id"):
                meta["owner_id"] = source["owner_id"]
                meta["visibility"] = "private"  # nội dung mới của người học/khách: chỉ chủ sở hữu thấy tới khi admin duyệt
            if source.get("project_id"):
                meta["project_id"] = source["project_id"]
            write_json(data_dir(cfg) / "documents" / source["document_id"] / "meta.json", meta)
            _update_job(job_id, document_id=meta["document_id"], title=meta["title"])
        else:
            _update_job(job_id, status="running", phase="ingest", message="Đang tải/đọc video và tách audio…")
            if source["kind"] == "url":
                meta = ingest(
                    source["url"], cfg, with_video=True, video_id=source.get("video_id"),
                    owner_id=source.get("owner_id"), project_id=source.get("project_id"),
                )
            else:
                meta = ingest_file(
                    source["path"], cfg, source["video_id"], title=source["title"],
                    owner_id=source.get("owner_id"), project_id=source.get("project_id"),
                )
            video_id = meta["video_id"]
            if source.get("owner_id"):
                meta["owner_id"] = source["owner_id"]
                meta["visibility"] = "private"  # nội dung mới của người học/khách: chỉ chủ sở hữu thấy tới khi admin duyệt
            if source.get("project_id"):
                meta["project_id"] = source["project_id"]
            write_json(video_dir(cfg, video_id) / "meta.json", meta)
            _update_job(job_id, phase="scenes", message="Đang quét phân cảnh; video dài có thể mất vài phút…")
            from ...pipeline.frames import detect_scenes_only

            scene_result = detect_scenes_only(cfg, video_id)
            if scene_result.get("detection_status") == "fallback":
                warnings.append("Không đọc được phân cảnh; đã tiếp tục lập chỉ mục bằng transcript.")
            _update_job(job_id, video_id=video_id, title=meta.get("title"))
            # OCR chạy trước ASR để ASR lấy được thuật ngữ trên màn hình làm hotwords (asr.screen_hotwords).
            frames_ready = _run_frame_ocr_steps(cfg, job_id, video_id, warnings)
            _update_job(job_id, phase="asr", message="Đang nhận dạng lời nói…")

            from ...pipeline import asr

            def report_asr_progress(_video_id, part, total, start, end):
                """Cập nhật thông báo tiến độ ASR của tác vụ."""
                _update_job(
                    job_id,
                    phase="asr",
                    message=f"Nhận dạng phần {part}/{total} ({fmt_time(start)}–{fmt_time(end)} theo video gốc)…",
                )

            with _gpu_model_lock:
                asr.run(cfg, [video_id], progress=report_asr_progress)
            vdir = video_dir(cfg, video_id)
            if not (vdir / "transcript.json").is_file():
                raise RuntimeError("ASR chưa tạo transcript; kiểm tra file audio và cấu hình ASR.")
            _run_vlm_step(cfg, job_id, video_id, warnings, frames_ready)
            _run_slide_steps(cfg, job_id, video_id, warnings)

        _update_job(job_id, phase="index", message="Đang chia đoạn và lập chỉ mục…")
        context_warning = _missing_context_warning(_rebuild_index(cfg, job_id=job_id))
        if context_warning:
            warnings.append(context_warning)
        _update_job(job_id, phase="reload", message="Đang nạp lại chỉ mục…")
        if not _init_service(force=True):
            # Chỉ mục mới đã dựng xong trên đĩa nhưng chưa nạp được (service cũ, nếu có, vẫn đang chạy).
            reload_error = state["error"] or "Không nạp được chỉ mục mới."
            logging.error("Job %s: chỉ mục đã dựng nhưng chưa nạp được: %s", job_id, reload_error)
            _update_job(
                job_id,
                status="error",
                phase="error",
                message=("Chỉ mục trên đĩa đã dựng xong nhưng chưa nạp được: "
                         f"{_safe_diagnostic(reload_error)}. Admin hãy sửa lỗi rồi khởi động lại server để nạp chỉ mục mới."),
                _error="IndexReloadError",
                _error_detail=_safe_diagnostic(reload_error),
            )
            audit.write_event("ingest.complete", target_id=job_id, kind=source["kind"], result="error")
            return
        message = "Nội dung đã sẵn sàng để hỏi đáp."
        if warnings:
            message += " " + " ".join(warnings)
        _update_job(job_id, status="done", phase="done", message=message)
        audit.write_event("ingest.complete", target_id=job_id, kind=source["kind"], result="success")
        if source["kind"] == "document":
            Path(source["path"]).unlink(missing_ok=True)
    except Exception as exc:
        logging.exception("Ingest pipeline job %s failed", job_id)
        refused = explain_download_error(exc)  # YouTube chặn/không cho tải: người dùng tự xử lý được, nên nói rõ
        # Tài liệu vượt giới hạn đọc (ingest.document_limits): người dùng tự tách nhỏ được, nên cũng nói rõ lý do.
        limited = str(exc) if isinstance(exc, DocumentLimitError) else None
        _update_job(
            job_id,
            status="error",
            phase="error",
            message=refused or limited or GENERIC_ERROR_MESSAGE,
            _error=job_store.SOURCE_REFUSED_ERROR if refused else type(exc).__name__,
            _error_detail=_safe_diagnostic(exc),
        )
        audit.write_event("ingest.complete", target_id=job_id, kind=source.get("kind"), result="error")


def _has_video_file(cfg, video_id):
    """Video có file hình (không chỉ audio) thì mới có bước nhìn màn hình."""
    return bool(read_json(video_dir(cfg, video_id) / "meta.json").get("has_video_file"))


def _extract_frames(cfg, job_id, video_id, warnings):
    """Trích frame; lỗi thì thêm cảnh báo và trả ``False`` (các bước cần frame bị bỏ)."""
    try:
        _update_job(job_id, phase="frames", message="Đang trích frame từ video…")
        from ...pipeline.frames import run as extract_frames

        extract_frames(cfg, video_id)
        return True
    except Exception as exc:
        logging.warning("Frame extraction failed for %s; indexing transcript only (%s: %s)",
                        video_id, type(exc).__name__, exc)
        warnings.append("Không trích được frame; đã lập chỉ mục bằng transcript.")
        return False


def _run_frame_ocr_steps(cfg, job_id, video_id, warnings):
    """Trích frame rồi OCR, chạy TRƯỚC ASR để ASR dùng chữ màn hình làm hotwords.

    Trả ``True`` nếu frame đã trích xong, ``False`` nếu trích lỗi, ``None`` nếu bước này không chạy (OCR tắt
    hoặc video không có file hình); khi ``None`` thì ``_run_vlm_step`` tự trích frame nếu VLM bật. OCR lỗi chỉ
    thêm cảnh báo: ASR vẫn chạy, chỉ không có hotwords. Chữ màn hình giúp tìm kiếm tốt hơn nhưng bài giảng vẫn
    dùng được nhờ lời giảng, nên bước này không được làm hỏng tác vụ.
    """
    if not cfg.get("ocr", {}).get("enabled") or not _has_video_file(cfg, video_id):
        return None
    if not _extract_frames(cfg, job_id, video_id, warnings):
        return False
    from ...pipeline.steps import run_step

    try:
        _update_job(job_id, phase="ocr", message="Đang đọc chữ trên màn hình (OCR)…")
        with _gpu_model_lock:
            run_step(cfg, "ocr", [video_id])
    except Exception as exc:
        logging.warning("OCR step failed for %s (%s: %s)", video_id, type(exc).__name__, exc)
        warnings.append("Không đọc được chữ trên màn hình (OCR); đã lập chỉ mục bằng transcript.")
    return True


def _run_vlm_step(cfg, job_id, video_id, warnings, frames_ready):
    """Mô tả sơ đồ/hình minh họa (VLM) sau ASR; lỗi chỉ thêm cảnh báo.

    VLM không đọc transcript nên đứng sau ASR chỉ để giữ VRAM tuần tự. Nó cần frame và dùng tỉ lệ chữ của từng
    khung hình (do OCR đo) để chỉ mô tả khung thiên về hình ảnh, nên chạy sau OCR. ``frames_ready`` là kết quả
    của ``_run_frame_ocr_steps``: ``False`` thì bỏ qua, ``None`` thì trích frame tại đây.
    """
    if not cfg.get("vlm", {}).get("enabled") or frames_ready is False or not _has_video_file(cfg, video_id):
        return
    if frames_ready is None and not _extract_frames(cfg, job_id, video_id, warnings):
        return
    from ...pipeline.steps import run_step

    try:
        _update_job(job_id, phase="vlm", message="Đang mô tả sơ đồ/hình minh họa (VLM)…")
        with _gpu_model_lock:
            run_step(cfg, "vlm", [video_id])
    except Exception as exc:
        logging.warning("VLM step failed for %s (%s: %s)", video_id, type(exc).__name__, exc)
        warnings.append("Không mô tả được hình minh họa (VLM); phần còn lại vẫn được lập chỉ mục.")


def _run_slide_steps(cfg, job_id, video_id, warnings):
    """Dò trạng thái slide, OCR slide, phân loại nhóm, chép chữ code (khi ``code_text.ingest`` bật).

    Chạy theo thứ tự ``slides`` -> ``slide_ocr`` -> ``slide_classify`` -> ``code_text``, mỗi bước cần kết quả
    của bước trước. Một bước lỗi chỉ thêm cảnh báo và bỏ các bước sau; lập chỉ mục vẫn chạy từ dữ liệu có
    sẵn. Video không có file video (chỉ có transcript) thì bỏ qua cả chuỗi. Bước dò slide chỉ dùng CPU nên
    không giữ ``_gpu_model_lock``; ba bước còn lại dùng Qwen/EasyOCR nên chạy dưới khoá đó.
    """
    if not cfg.get("code_text", {}).get("ingest"):
        return
    meta = read_json(video_dir(cfg, video_id) / "meta.json")
    if not meta.get("has_video_file"):
        return
    from ...pipeline import slide_change
    from ...pipeline.slide_ocr import run_methods

    method = cfg["slide_change"]["method"]
    try:
        _update_job(job_id, phase="slides", message="Đang dò trạng thái slide trên màn hình…")
        slide_change.run(cfg, video_id, method=method)
    except Exception as exc:
        logging.warning("Slide detection failed for %s (%s: %s)", video_id, type(exc).__name__, exc)
        warnings.append("Không dò được trạng thái slide; bỏ qua chữ slide và chữ code, phần còn lại vẫn được lập chỉ mục.")
        return
    steps = [
        ("slide_ocr", "Đang đọc chữ trên slide (OCR)…",
         "Không đọc được chữ trên slide; bỏ qua phân loại và chữ code, phần còn lại vẫn được lập chỉ mục."),
        ("slide_classify", "Đang phân loại màn hình slide/code/terminal…",
         "Không phân loại được màn hình; bỏ qua chữ code, phần còn lại vẫn được lập chỉ mục."),
        ("code_text", "Đang chép nguyên văn màn hình code…",
         "Không chép được chữ code; phần còn lại vẫn được lập chỉ mục."),
    ]
    for step, running, failed in steps:
        try:
            _update_job(job_id, phase=step, message=running)
            with _gpu_model_lock:
                run_methods(cfg, [video_id], [method], step=step)
        except Exception as exc:
            logging.warning("%s step failed for %s (%s: %s)", step, video_id, type(exc).__name__, exc)
            warnings.append(failed)
            return


def _missing_context_warning(info):
    """Câu cảnh báo cho job khi ``chunk.contextual`` bật mà có đoạn video chưa có câu ngữ cảnh; không thiếu thì trả None."""
    missing = ((info or {}).get("contextual") or {}).get("without_context", 0)
    if not missing:
        return None
    return (f"Chưa sinh được câu ngữ cảnh cho {missing} đoạn (Ollama tắt hoặc lỗi?); tìm kiếm vẫn chạy nhưng kém hơn. "
            "Hãy dựng lại chỉ mục khi Ollama đang chạy.")


def _rebuild_index(cfg=None, job_id=None):
    """Dựng chỉ mục mới vào thư mục tạm rồi thay thư mục cũ; lỗi giữa chừng thì khôi phục bản cũ.

    Chạy dưới ``_index_build_lock`` nên hai lần dựng không chồng lên nhau. Trả ``index_info`` của chỉ mục mới.
    """
    cfg = cfg or load_config()
    from ...retrieval import index as index_mod
    from ...retrieval.embedder import Embedder

    idir = index_dir(cfg)
    idir.parent.mkdir(parents=True, exist_ok=True)
    staging = idir.parent / f".{idir.name}.staging-{uuid.uuid4().hex}"
    backup = idir.parent / f".{idir.name}.backup-{uuid.uuid4().hex}"
    with _index_build_lock:
        try:
            embedder = Embedder(cfg["embedding"])
            try:
                progress = (lambda phase, message: _update_job(job_id, phase=phase, message=message)) if job_id else None
                info = index_mod.build(cfg, embedder, progress=progress, output_dir=staging)
            finally:
                embedder.close()
            moved_old = False
            try:
                if idir.exists():
                    os.replace(idir, backup)
                    moved_old = True
                os.replace(staging, idir)
            except Exception:
                if moved_old and not idir.exists():
                    os.replace(backup, idir)
                raise
            if moved_old:
                shutil.rmtree(backup, ignore_errors=True)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
    return info


def _reserve_job_slot(owner_id, role_limits, ingest_cfg):
    """Giữ chỗ cho một tác vụ trước khi nhận file: kiểm tra số tác vụ đang chạy của chủ sở hữu (429) và độ dài hàng đợi (503)."""
    with _jobs_lock:
        active = sum(
            job.get("owner_id") == owner_id and job.get("status") in {"queued", "running"}
            for job in _jobs.values()
        ) + sum(reserved_owner == owner_id for reserved_owner in _job_reservations.values())
        if active >= int(role_limits.get("max_active_jobs", 2)):
            raise HTTPException(429, "Bạn đã đạt số tác vụ đang xử lý tối đa.")
        queued = sum(job.get("status") in {"queued", "running"} for job in _jobs.values())
        if queued + len(_job_reservations) >= int(ingest_cfg.get("max_queue_length", 20)):
            raise HTTPException(503, "Hàng đợi xử lý đang đầy.", headers={"Retry-After": "30"})
        reservation_id = uuid.uuid4().hex
        _job_reservations[reservation_id] = owner_id
        return reservation_id


def _release_job_slot(reservation_id):
    """Trả chỗ đã giữ khi tác vụ không được tạo."""
    if reservation_id:
        with _jobs_lock:
            _job_reservations.pop(reservation_id, None)


def _queue_job(source, title=None, *, reservation_id=None):
    """Tạo tác vụ ở trạng thái chờ và gửi sang luồng xử lý (một luồng duy nhất, chạy lần lượt)."""
    job_id = uuid.uuid4().hex
    with _jobs_lock:
        if reservation_id:
            if _job_reservations.get(reservation_id) != source.get("owner_id"):
                raise RuntimeError("Ingest job slot reservation was lost.")
            _job_reservations.pop(reservation_id)
        _jobs[job_id] = {
            "job_id": job_id, "status": "queued", "phase": "queued",
            "message": "Đang chờ các tác vụ xử lý trước hoàn tất…",
            "video_id": source.get("video_id"), "document_id": source.get("document_id"),
            "title": title or source.get("title"),
            "owner_id": source.get("owner_id"),
            "project_id": source.get("project_id"),
            "created_at": datetime.now(timezone.utc).isoformat(),
            "_source": source,
        }
        job_store.save_job(_jobs[job_id])
        try:
            _job_executor.submit(_process_ingest_job, job_id, source)
        except Exception:
            _jobs.pop(job_id, None)
            job_store.delete_job_record(job_id)
            raise
    return job_id


async def start_ingest(url: Optional[str] = Form(None), file: Optional[UploadFile] = File(None),
                       owner_id=None, project_id=None):
    """Xếp hàng một URL hoặc một video tải lên; tác vụ chạy lần lượt để không vượt VRAM của GPU."""
    if not project_id:
        raise HTTPException(422, "project_id là bắt buộc.")
    clean_url = (url or "").strip()
    if bool(clean_url) == bool(file):
        raise HTTPException(400, "Hãy nhập một URL hoặc chọn một file video, không chọn cả hai.")

    cfg = load_config()
    ingest_cfg = cfg.get("ingest", {})
    guest = str(owner_id or "").startswith("g:")
    role_limits = cfg.get("limits", {}).get("guest" if guest else "user", {})
    max_bytes = role_limit(role_limits, ingest_cfg, "max_upload_bytes")
    max_duration = role_limit(role_limits, ingest_cfg, "max_duration_s")
    if clean_url:
        try:
            validate_ingest_url(clean_url)
        except UnsafeUrlError as exc:
            raise HTTPException(400, str(exc)) from exc
    filename = None
    suffix = None
    if file:
        filename = Path(file.filename or "video").name
        suffix = Path(filename).suffix.lower()
        allowed = {".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".mpeg", ".mpg"}
        if suffix not in allowed:
            await file.close()
            raise HTTPException(415, "Định dạng chưa hỗ trợ. Hãy tải MP4, MOV, MKV, WebM hoặc AVI.")

    reservation_id = None
    usage_id = None
    vdir = None
    destination = None
    queued = False
    cfg = dict(cfg)
    cfg["ingest"] = dict(ingest_cfg, max_upload_bytes=max_bytes, max_duration_s=max_duration)
    try:
        reservation_id = _reserve_job_slot(owner_id, role_limits, ingest_cfg)
        max_jobs_per_day = int(role_limits.get("max_jobs_per_day", 0))
        if max_jobs_per_day > 0:
            usage_id = accounts.reserve_ingest_job(owner_id, max_jobs_per_day)
        if clean_url:
            video_id = f"user-{uuid.uuid4().hex[:12]}" if owner_id else None
            source = {"kind": "url", "url": clean_url, "video_id": video_id,
                      "owner_id": owner_id, "project_id": project_id,
                      "limits": {"max_upload_bytes": max_bytes, "max_duration_s": max_duration}}
        else:
            video_id = f"upload-{uuid.uuid4().hex[:12]}"
            vdir = video_dir(cfg, video_id)
            vdir.mkdir(parents=True, exist_ok=False)
            destination = vdir / f"source{suffix}"
            size = 0
            try:
                with destination.open("wb") as out:
                    while chunk := await file.read(1024 * 1024):
                        size += len(chunk)
                        if size > max_bytes:
                            raise HTTPException(413, f"File vượt giới hạn {max_bytes // (1024 * 1024)} MB.")
                        out.write(chunk)
                duration = probe_duration(destination)
                check_duration(duration, cfg)
            except HTTPException:
                raise
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            except Exception as exc:
                logging.exception("Could not inspect uploaded video")
                raise HTTPException(400, "Không đọc được video. Hãy kiểm tra định dạng và nhật ký máy chủ.") from exc
            source = {
                "kind": "upload",
                "path": str(destination),
                "video_id": video_id,
                "title": Path(filename).stem or video_id,
                "owner_id": owner_id,
                "project_id": project_id,
                "limits": {"max_upload_bytes": max_bytes, "max_duration_s": max_duration},
            }

        job_id = _queue_job(source, source.get("title"), reservation_id=reservation_id)
        reservation_id = None
        usage_id = None
        queued = True
        return {"job_id": job_id, "status": "queued", "project_id": project_id}
    finally:
        if not queued:
            if vdir is not None:
                shutil.rmtree(vdir, ignore_errors=True)
            if usage_id is not None:
                accounts.release_ingest_job(owner_id, usage_id)
            _release_job_slot(reservation_id)
        if file:
            await file.close()


async def upload_document(file: UploadFile = File(...), owner_id=None, project_id=None):
    """Nhận tài liệu tải lên (TXT, MD, RST, PDF, DOCX) và xếp hàng tác vụ đọc tài liệu.

    Kiểm tra hạn mức tác vụ (đang chạy và trong ngày) và dung lượng ``max_document_bytes`` của vai trò.
    """
    if not project_id:
        await file.close()
        raise HTTPException(422, "project_id là bắt buộc.")
    filename = Path(file.filename or "document.txt").name
    suffix = Path(filename).suffix.lower()
    if suffix not in {".txt", ".md", ".rst", ".pdf", ".docx"}:
        await file.close()
        raise HTTPException(415, "Định dạng chưa hỗ trợ. Hãy tải TXT, MD, PDF hoặc DOCX.")
    cfg = load_config()
    guest = str(owner_id or "").startswith("g:")
    role_limits = cfg.get("limits", {}).get("guest" if guest else "user", {})
    reservation_id = None
    usage_id = None
    queued = False
    upload_root = data_dir(cfg) / "documents" / ".uploads"
    document_id = f"doc-{uuid.uuid4().hex[:12]}"
    path = upload_root / f"{document_id}{suffix}"
    try:
        reservation_id = _reserve_job_slot(owner_id, role_limits, cfg.get("ingest", {}))
        max_jobs_per_day = int(role_limits.get("max_jobs_per_day", 0))
        if max_jobs_per_day > 0:
            usage_id = accounts.reserve_ingest_job(owner_id, max_jobs_per_day)
        upload_root.mkdir(parents=True, exist_ok=True)
        size = 0
        document_limit = int(role_limits["max_document_bytes"])
        try:
            with path.open("wb") as out:
                while chunk := await file.read(1024 * 1024):
                    size += len(chunk)
                    if size > document_limit:
                        raise HTTPException(413, "Tài liệu vượt giới hạn cho phép.")
                    out.write(chunk)
        except HTTPException:
            raise
        except Exception as exc:
            logging.exception("Could not save uploaded document")
            raise HTTPException(400, "Không lưu được tài liệu. Hãy kiểm tra dung lượng và nhật ký máy chủ.") from exc

        source = {"kind": "document", "path": str(path), "document_id": document_id, "title": Path(filename).stem}
        source["owner_id"] = owner_id
        source["project_id"] = project_id
        job_id = _queue_job(source, source["title"], reservation_id=reservation_id)
        reservation_id = None
        usage_id = None
        queued = True
        return {"job_id": job_id, "status": "queued", "project_id": project_id}
    finally:
        if not queued:
            path.unlink(missing_ok=True)
            if usage_id is not None:
                accounts.release_ingest_job(owner_id, usage_id)
            _release_job_slot(reservation_id)
        await file.close()


def error_message(job):
    """Thông báo cho job lỗi: lời giải thích khi nguồn từ chối cho tải hoặc tài liệu vượt giới hạn đọc, còn lại là
    câu chung (chi tiết lỗi chỉ ở nhật ký máy chủ và trong ``error_detail`` đã làm sạch)."""
    if job.get("_error") in SHOWN_ERRORS and job.get("message"):
        return job["message"]
    return GENERIC_ERROR_MESSAGE


def get_job(job_id: str):
    """Trạng thái một tác vụ (bỏ các trường nội bộ); tác vụ lỗi chỉ kèm loại lỗi và chi tiết đã làm sạch."""
    with _jobs_lock:
        job = _jobs.get(job_id)
        if job is None:
            raise HTTPException(404, "Không tìm thấy job này.")
        result = {key: value for key, value in job.items() if not key.startswith("_")}
        if result.get("status") == "error" and job.get("_error") not in (job_store.RESTART_ERROR,
                                                                         job_store.DELETE_INTERRUPTED_ERROR):
            result["message"] = error_message(job)
            result["error_type"] = job.get("_error", "pipeline")
            result["error_detail"] = job.get("_error_detail", "")
        return result


def list_jobs(limit: int = 100, *, owner_id=None):
    """Tối đa ``limit`` (không quá 100) tác vụ gần nhất, mới nhất trước.

    Có ``owner_id`` thì chỉ lấy tác vụ của người đó, lọc TRƯỚC khi cắt: nếu cắt trước, tác vụ của một người có
    thể biến mất khi cả hệ thống có hơn ``limit`` tác vụ mới hơn.
    """
    with _jobs_lock:
        snapshot = [job for job in _jobs.values() if owner_id is None or job.get("owner_id") == owner_id]
        jobs = [dict(job) for job in reversed(snapshot[-max(1, min(int(limit), 100)):])]
    result = []
    for job in jobs:
        item = {key: value for key, value in job.items() if not key.startswith("_")}
        if item.get("status") == "error" and job.get("_error") not in (job_store.RESTART_ERROR,
                                                                       job_store.DELETE_INTERRUPTED_ERROR):
            item["message"] = error_message(job)
            item["error_type"] = str(job.get("_error", "pipeline"))[:80]
            item["error_detail"] = _safe_diagnostic(job.get("_error_detail", ""))
        result.append(item)
    return result


def retry_job(job_id: str):
    """Chạy lại một tác vụ lỗi nếu file nguồn vẫn còn; không còn thì 410."""
    with _jobs_lock:
        job = _jobs.get(job_id)
        if not job or job.get("status") != "error":
            raise HTTPException(404, "Không tìm thấy tác vụ lỗi để thử lại.")
        if job.get("_error") == job_store.DELETE_INTERRUPTED_ERROR:
            raise HTTPException(409, "Tác vụ này đang được xoá thì server khởi động lại; hãy bấm Xoá để xoá nốt.")
        source = dict(job.get("_source") or {})
    if not source or (source.get("path") and not Path(source["path"]).is_file()):
        raise HTTPException(410, "Không còn file nguồn để thử lại. Hãy tải nội dung lên lần nữa.")
    if source.get("video_id"):
        (video_dir(load_config(), source["video_id"]) / "transcript.json").unlink(missing_ok=True)
    new_job_id = _queue_job(source, job.get("title"))
    return {"job_id": new_job_id, "status": "queued"}
