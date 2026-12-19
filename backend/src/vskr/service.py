"""Dịch vụ hỏi đáp: ghép chỉ mục, mô hình nhúng, bộ tìm kiếm và LLM.

Server dùng chung một ``Service`` đã nạp sẵn trong RAM (xem ``api.handlers.runtime``); CLI
``vskr ask`` tạo một bản riêng và không áp phân quyền.
"""
import logging
import threading
import time
from collections import OrderedDict

from .config import data_dir
from .retrieval import index as index_mod
from .retrieval.embedder import Embedder
from .retrieval.hyde import generate_passage
from . import qa as qa_module
from . import time_range
from .qa import answer_question, build_time_note
from .retrieval import question_intent
from .retrieval.question_intent import OverviewGate, is_overview_question
from .retrieval.retriever import Retriever
from .retrieval.time_query import code_screen_ranges, parse_time_query
from .util import fmt_time, source_link
from .access.visibility import is_visible, shareable_outside
from .llm import gemini, router


class ModelBusyError(RuntimeError):
    """Khe GPU dùng chung vẫn bận sau thời gian chờ cho phép của một câu hỏi."""


class Service:
    """Chỉ mục, mô hình nhúng và bộ tìm kiếm đã nạp sẵn, dùng để trả lời câu hỏi.

    Ném ``RuntimeError`` nếu chỉ mục được dựng bằng cấu hình embedding hoặc chia đoạn khác cấu hình
    hiện tại; khi đó cần chạy lại ``vskr index``.
    """
    def __init__(self, cfg):
        self.cfg = cfg
        self.meta = index_mod.load_meta(cfg)
        from .pipeline.documents import list_documents

        self.document_meta = {item["document_id"]: item for item in list_documents(cfg)}
        self.index = index_mod.load(cfg)
        built_with = (self.index.info.get("embedding") or {}).get("model")
        if built_with and built_with != cfg["embedding"]["model"]:
            raise RuntimeError(
                f"Chỉ mục được tạo bằng embedding '{built_with}' nhưng cấu hình hiện là "
                f"'{cfg['embedding']['model']}'. Chạy lại: vskr index"
            )
        built_embedding = self.index.info.get("embedding") or {}
        keys = ("model", "revision", "query_prefix", "passage_prefix", "max_seq_length")
        # ``or None``: revision rỗng và thiếu khoá đều là "không ghim" (Embedder coi như nhau).
        if any((built_embedding.get(key) or None) != (cfg["embedding"].get(key) or None) for key in keys):
            raise RuntimeError("Cấu hình embedding đã đổi (bản model/revision, tiền tố hoặc tham số mã hóa). Chạy lại: vskr index")
        built_chunk = self.index.info.get("chunk")
        # So phần cấu hình quyết định kết quả: chỉ mục dựng trước khi có chunk.mode vẫn nạp được.
        same_chunking = index_mod.chunk_signature(built_chunk) == index_mod.chunk_signature(cfg["chunk"])
        if built_chunk is not None and not same_chunking:
            raise RuntimeError("Cấu hình chia đoạn đã đổi so với chỉ mục. Chạy lại: vskr index")
        if cfg["retrieval"].get("hyde", False):
            missing = [f"retrieval.{key}" for key in ("hyde_model", "hyde_max_tokens") if key not in cfg["retrieval"]]
            if missing:
                raise RuntimeError(f"retrieval.hyde: true cần thêm {', '.join(missing)} trong models.yaml")
        self.embedder = Embedder(cfg["embedding"])
        self._overview_gate = None  # nhúng các câu mẫu tổng quan một lần (``_get_overview_gate``)
        self._overview_gate_build_lock = threading.Lock()  # chỉ giữ lúc dựng cổng (~5 giây), tách khỏi khoá LRU
        self._overview_gate_failed_at = 0.0
        self._overview_gate_lock = threading.Lock()  # chỉ bảo vệ LRU ``_overview_cache``
        self._overview_cache = OrderedDict()  # LRU: câu hỏi đã chuẩn hoá -> LLM phân loại là tổng quan hay không
        self.retriever = Retriever(self.index, self.embedder, cfg["retrieval"])
        # Bộ đệm bản tóm tắt của chế độ map_reduce (xem time_range); chỉ được ghi sau khi đã lọc quyền xem.
        cache_size = cfg["retrieval"]["time_summary_cache_size"]
        if cfg["retrieval"].get("time_summary_disk_cache", False):
            self.summary_cache = time_range.SummaryCache(
                cache_size,
                db_path=data_dir(cfg) / "summary_cache.sqlite3",
                max_disk_entries=int(cfg["retrieval"]["time_summary_disk_max_entries"]),
            )
            self.summary_cache.prune_unknown_videos(set(self.meta))
        else:
            self.summary_cache = time_range.SummaryCache(cache_size)
        self.indexed_video_ids = {c.get("video_id") for c in self.index.chunks if c.get("video_id")}
        self.indexed_document_ids = {c.get("document_id") for c in self.index.chunks if c.get("document_id")}

    def videos(self):
        """Danh sách video trong chỉ mục; file tải lên có link phát ``/api/videos/<id>/file``."""
        return [
            {
                "video_id": m["video_id"],
                "title": m.get("title"),
                "duration": m.get("duration"),
                "url": m.get("url"),
                "source_type": m.get("source_type", "url"),
                "file_url": (
                    f"/api/videos/{m['video_id']}/file"
                    if m.get("source_type") == "upload" and m.get("has_video_file")
                    else None
                ),
            }
            for m in self.meta.values()
        ]

    def _time_window(self, question, video_id, time_from, time_to):
        """``(start, end, câu để xếp hạng)`` nếu câu hỏi có mốc áp dụng được cho ``video_id``, ngược lại ``None``."""
        if not video_id or video_id not in self.meta:
            return None
        parsed = parse_time_query(question)
        if parsed is not None and parsed.end is not None:
            start, end = parsed.start, parsed.end
        elif time_from is not None:
            start, end = float(time_from), None if time_to is None else float(time_to)
        elif parsed is not None:
            start, end = parsed.start, None
        else:
            return None
        video_end = max((c["end"] for c in self.index.chunks if c.get("video_id") == video_id), default=0)
        if start >= video_end:
            return None
        if end is not None:
            end = min(end, float(video_end))
            if end <= start:
                end = None
        return start, end, parsed.rest if parsed is not None else question

    def _get_overview_gate(self):
        """Cổng cosine đã dựng, hoặc ``None`` nếu dựng lỗi (lỗi được nhớ ``retrieval.overview_gate_retry_s`` giây rồi mới thử lại).

        Dựng dưới khoá riêng để câu hỏi trúng LRU không phải chờ; lỗi chỉ ghi cảnh báo, người gọi coi như không qua được cổng.
        """
        with self._overview_gate_build_lock:
            if self._overview_gate is not None:
                return self._overview_gate
            retry_s = float(self.cfg["retrieval"]["overview_gate_retry_s"])
            if self._overview_gate_failed_at and time.time() - self._overview_gate_failed_at < retry_s:
                return None
            try:
                self._overview_gate = OverviewGate(self.embedder)
            except Exception as exc:  # embedder lỗi: không được làm hỏng câu hỏi
                self._overview_gate_failed_at = time.time()
                logging.warning("Dựng cổng nhận diện câu tổng quan lỗi, dùng tìm kiếm thường: %s", exc)
                return None
            return self._overview_gate

    def start_overview_warmup(self):
        """Khởi luồng nền dựng sẵn cổng khi ``retrieval.overview_route`` bật, để câu hỏi đầu tiên khỏi chờ. Trả luồng hoặc ``None``."""
        if not self.cfg["retrieval"].get("overview_route", False):
            return None
        thread = threading.Thread(target=self._get_overview_gate, name="overview-gate-warmup", daemon=True)
        thread.start()
        return thread

    def _check_overview(self, question, llm_lock, lock_timeout):
        """``(là câu tổng quan?, nhãn)``; nhãn ghi vào ``timing.route_check``.

        Ba lớp: luật không dấu (``rule``, không tốn gì); cổng cosine (``router_gate_skip`` khi dưới
        ``retrieval.overview_route_gate``); rồi LLM phân loại một từ (``llm_yes``/``llm_no``). LLM lỗi, hết giờ chờ khoá GPU
        hoặc trả lời khó hiểu thì ``llm_error`` và coi như KHÔNG phải câu tổng quan (rơi về đường tìm kiếm thường).
        Quyết định của LLM được nhớ trong LRU ``retrieval.overview_cache_size`` theo câu hỏi chuẩn hoá.
        """
        if is_overview_question(question):
            return True, "rule"
        rcfg = self.cfg["retrieval"]
        key = question_intent.fold(question)
        with self._overview_gate_lock:  # trúng LRU thì xong, không đụng tới việc dựng cổng
            if key in self._overview_cache:
                self._overview_cache.move_to_end(key)
                decision = self._overview_cache[key]
                return decision, "llm_yes" if decision else "llm_no"
        gate = self._get_overview_gate()
        if gate is None:
            return False, "llm_error"
        if gate.similarity(question) < float(rcfg["overview_route_gate"]):
            return False, "router_gate_skip"
        # Lấy khoá GPU như lời gọi trả lời (nhả trước khi tìm, nên không giữ lồng với lần lấy khoá trả lời).
        if llm_lock is not None and not llm_lock.acquire(timeout=lock_timeout):
            logging.warning("Phân loại câu tổng quan bỏ qua vì khe GPU đang bận")
            return False, "llm_error"
        try:
            lcfg = {**self.cfg["llm"], "temperature": 0, "num_predict": int(rcfg["overview_classifier_num_predict"])}
            answer = qa_module.call_ollama(lcfg, question_intent.classifier_messages(question))
        except Exception as exc:  # Ollama tắt, hết giờ, lỗi HTTP: không được làm hỏng câu hỏi
            logging.warning("Phân loại câu tổng quan lỗi, dùng tìm kiếm thường: %s", exc)
            return False, "llm_error"
        finally:
            if llm_lock is not None:
                llm_lock.release()
        decision = question_intent.parse_classifier_answer(answer)
        if decision is None:
            return False, "llm_error"
        with self._overview_gate_lock:
            self._overview_cache[key] = decision
            while len(self._overview_cache) > int(rcfg["overview_cache_size"]):
                self._overview_cache.popitem(last=False)
        return decision, "llm_yes" if decision else "llm_no"

    def _overview_window(self, question, video_id):
        """``(0, độ dài video, câu hỏi)`` cho câu tổng quan trên một video, ngược lại ``None``.

        Độ dài lấy như ``_time_window``: mốc kết thúc lớn nhất của các đoạn video đó (video không có đoạn thì ``None``).
        """
        if not video_id or video_id not in self.meta:
            return None
        video_end = max((c["end"] for c in self.index.chunks if c.get("video_id") == video_id), default=0)
        if video_end <= 0:
            return None
        return 0.0, float(video_end), question

    def _overview_need_video(self, mode, t0, route_timing=None):
        """Kết quả khi câu tổng quan hỏi trên cả thư viện: không gọi LLM, nhắc người học chọn một video."""
        return {
            "answer": "Câu hỏi tóm tắt cần một video cụ thể. Hãy chọn một video rồi hỏi lại để tôi tóm tắt đúng nội dung "
                      "video đó.",
            "found": False, "cited": False, "no_sources": False, "notice": True, "sources": [],
            "matched_concepts": [], "mode": mode or self.cfg["retrieval"].get("mode", "hybrid"),
            "time_window": None,
            "timing": {"retrieve_s": round(time.time() - t0, 3), "llm_s": 0.0, "calls": 0, "route": "overview",
                       **(route_timing or {})},
        }

    def _plan_range(self, video_id, start, end, allowed_sources):
        """Các phần (``time_range.Window``) cần tóm tắt cho khoảng ``[start, end]``, hoặc ``None`` để dùng cách ``sample``.

        ``None`` khi ``retrieval.time_range_mode`` là ``sample``, khi hỏi một mốc, hoặc khi khoảng có không quá
        ``top_k`` đoạn (khi đó ``sample`` đã đưa đủ mọi đoạn). Chỉ lấy đoạn người hỏi được xem (``allowed_sources``).
        """
        rcfg = self.cfg["retrieval"]
        range_mode = rcfg["time_range_mode"]
        if range_mode not in ("sample", "map_reduce"):
            raise ValueError(f"retrieval.time_range_mode không hợp lệ: {range_mode!r} (chọn sample hoặc map_reduce)")
        if range_mode == "map_reduce" and int(rcfg["time_answer_budget_ctx"]) > int(rcfg["time_map_num_ctx"]):
            # Ngân sách lớn hơn cửa sổ gửi Ollama thì Ollama cắt đầu yêu cầu mà không báo, mất luôn chỉ dẫn hệ thống.
            raise ValueError(
                f"retrieval.time_answer_budget_ctx ({rcfg['time_answer_budget_ctx']}) phải không lớn hơn "
                f"retrieval.time_map_num_ctx ({rcfg['time_map_num_ctx']})")
        if range_mode == "sample" or end is None:
            return None
        found = self.retriever.range_chunks(video_id, start, end, allowed_sources=allowed_sources)
        if len(found) <= int(rcfg["top_k"]):
            return None
        return time_range.plan_windows([hit["chunk"] for hit in found], int(self.cfg["llm"]["num_ctx"]),
                                       self.retriever.index.bm25.idf)

    def _max_windows(self, guest):
        """Số phần tối đa của một khoảng: ``retrieval.time_max_windows``; khách lấy thêm ``limits.guest.time_max_windows``
        (mức nhỏ hơn thắng), vì một câu map-reduce giữ khoá GPU suốt các lần gọi LLM và câu hỏi khác phải chờ."""
        limit = int(self.cfg["retrieval"]["time_max_windows"])
        if guest:
            limit = min(limit, int(self.cfg["limits"]["guest"]["time_max_windows"]))
        return limit

    def _range_too_long(self, window, n_windows, mode, t0, guest=False, overview=False, route_timing=None):
        """Kết quả khi khoảng cần quá số phần cho phép: không gọi LLM, chỉ nhắc người học thu hẹp khoảng.

        ``overview``: khoảng là cả video do câu tổng quan (không phải khoảng người học hỏi), dùng câu nhắc riêng.
        """
        start, end, _ = window
        message = time_range.overview_too_long_message if overview else time_range.too_long_message
        return {
            "answer": message(start, end, n_windows, self._max_windows(guest), guest=guest),
            "found": False, "cited": False, "no_sources": False, "notice": True, "sources": [],
            "matched_concepts": [], "mode": mode or self.cfg["retrieval"].get("mode", "hybrid"),
            "time_window": {"start": start, "end": end},
            "timing": {"retrieve_s": round(time.time() - t0, 3), "llm_s": 0.0, "windows": n_windows, "calls": 0,
                       **({"route": "overview"} if overview else {}), **(route_timing or {})},
        }

    def _range_llm_cfg(self):
        """Cấu hình LLM cho các lần gọi đọc cả khoảng (map, gộp tầng, reduce, đưa nguyên văn một phần).

        Ngân sách ký tự tính theo ``num_ctx`` của cấu hình với ước lượng 2 ký tự/token: ``llm.num_ctx`` cho map và
        đưa nguyên văn một phần, ``retrieval.time_answer_budget_ctx`` cho gộp tầng và reduce (``_answer_by_summaries``).
        Đo thật (2026-12-05, ``prompt_eval_count``) có phần chỉ 1,74 ký tự/token (4024 token cho 6997 ký tự, chữ màn
        hình nhiều ký hiệu), nên Ollama nhận ``retrieval.time_map_num_ctx`` (lớn hơn) để không cắt mất đầu văn bản.
        """
        return {**self.cfg["llm"], "request_num_ctx": int(self.cfg["retrieval"]["time_map_num_ctx"])}

    def _answer_by_summaries(self, question, video_id, windows, start, end, code_ranges, *, overview=False):
        """Map (tóm tắt từng phần), gộp tầng nếu cần, rồi reduce (một lần ``answer_question``). Gọi khi đang giữ khoá GPU.

        Map và gộp tầng dùng ``retrieval.time_map_model``, reduce dùng ``llm.model``.

        Trả ``(hits, res, timing, leaf_summaries)``; ``res`` là ``None`` khi mọi phần đều trả về rỗng
        (người gọi quay về cách ``sample``). Phần nào rỗng thì ghi chú gửi LLM nói rõ khoảng đó không có bản tóm tắt.
        """
        lcfg, rcfg = self._range_llm_cfg(), self.cfg["retrieval"]
        # Tóm tắt và gộp tầng (nhiều lần gọi) dùng model nhanh retrieval.time_map_model; lần trả lời cuối (một lần) dùng
        # llm.model như câu hỏi thường.
        map_lcfg = {**lcfg, "model": rcfg["time_map_model"]}
        stats = time_range.Stats()
        summaries = time_range.summarize_windows(windows, map_lcfg, rcfg, self.summary_cache, stats)
        leaf_summaries = list(summaries)
        timing = {"windows": stats.windows, "calls": stats.calls, "cached": stats.cached, "merge_levels": 0,
                  "map_s": round(stats.map_s, 2), "reduce_s": 0.0}
        if not summaries:
            logging.warning("Mọi phần của khoảng %s–%s trả về bản tóm tắt rỗng, quay về cách sample", start, end)
            return [], None, timing, []
        no_infer = rcfg.get("overview_no_infer", False)
        note = build_time_note(start, end, code_ranges, summarized=True, missing=stats.empty, overview=overview,
                               no_infer=no_infer)
        # Gộp tầng và trả lời chỉ đọc bản tóm tắt (văn xuôi, đo 3,3–3,8 ký tự/token) nên tính ngân sách theo
        # retrieval.time_answer_budget_ctx (lớn hơn llm.num_ctx) để ít phải gộp tầng (đo 2026-12-05: 13 bản vừa luôn,
        # 16 bản còn gộp một tầng thay vì hai).
        answer_lcfg = {**lcfg, "num_ctx": int(rcfg["time_answer_budget_ctx"])}
        summaries = time_range.merge_until_fit(question, summaries, {**answer_lcfg, "model": map_lcfg["model"]}, rcfg,
                                               self.summary_cache, stats, note)
        # Gộp tầng có thể làm thêm nhóm rỗng, nên dựng lại ghi chú trước lần trả lời cuối.
        note = build_time_note(start, end, code_ranges, summarized=True, missing=stats.empty, overview=overview,
                               no_infer=no_infer)
        hits = time_range.summaries_to_hits(video_id, summaries)
        t = time.time()
        res = answer_question(question, hits, answer_lcfg, term_weights=self.retriever.index.bm25.idf, note=note)
        final_s = time.time() - t
        timing.update(calls=stats.calls + 1, cached=stats.cached, merge_levels=stats.levels,
                      reduce_s=round(stats.merge_s + final_s, 2))
        if not res["found"]:
            # Các bản tóm tắt có nội dung (rỗng hết thì đã quay về sample ở trên) mà lần trả lời cuối vẫn từ chối. Đo
            # 2026-12-06: qwen3.5:9b từ chối "từ 1:15:00 đến 1:27:00 thầy làm gì" (13 bản tóm tắt) dù hỏi "giảng viên
            # làm gì" hoặc chỉ đưa 8 bản thì trả lời được. Trả chính các bản tóm tắt thay vì báo không có.
            logging.warning("Lần trả lời cuối của khoảng %s–%s từ chối dù có %d bản tóm tắt, trả các bản tóm tắt",
                            start, end, len(summaries))
            res = time_range.summaries_answer(summaries)
            timing["fallback"] = "summaries"
        return hits, res, timing, leaf_summaries

    def _hyde_passage(self, question, llm_lock, lock_timeout):
        """``(đoạn giả định hoặc None, số giây)``; Ollama dùng chung khe GPU với lời gọi trả lời nên cũng phải lấy ``llm_lock``.

        Không lấy được khoá kịp hạn thì bỏ qua HyDE (tìm như cũ) thay vì làm hỏng câu hỏi.
        """
        t = time.time()
        if llm_lock is not None and not llm_lock.acquire(timeout=lock_timeout):
            logging.warning("HyDE bỏ qua vì khe GPU đang bận")
            return None, round(time.time() - t, 3)
        try:
            return generate_passage(self.cfg, question)
        finally:
            if llm_lock is not None:
                llm_lock.release()

    def _source_metadata(self, chunk):
        """Metadata của video/tài liệu chứa ``chunk`` (rỗng nếu không có); quyền xem chỉ đọc từ đây."""
        source_id = chunk.get("video_id") or chunk.get("document_id")
        return (self.meta if chunk.get("video_id") else self.document_meta).get(source_id, {})

    def _visible_sources(self, owner_id, shared_only, admin, project_id):
        """Id các video/tài liệu trong chỉ mục mà người hỏi được xem (``visibility.is_visible`` trên metadata).

        Có ``project_id`` thì chỉ tính đoạn thuộc dự án đó. Chủ ghi trên đoạn không mở thêm quyền xem (kế hoạch 07, D1).
        """
        visible = set()
        for chunk in self.index.chunks:
            source_id = chunk.get("video_id") or chunk.get("document_id")
            if not source_id or (project_id is not None and chunk.get("project_id") != project_id):
                continue
            if is_visible(self._source_metadata(chunk), owner_id, shared_only=shared_only, admin=admin):
                visible.add(source_id)
        return visible

    def _shareable_outside(self, chunk):
        """``chunk`` có được gửi ra ngoài không: ``visibility.shareable_outside`` với cả chủ ghi trên đoạn."""
        return shareable_outside(self._source_metadata(chunk), chunk_owner=chunk.get("owner_id"))

    def _ask_gemini(self, question, res, hits, reason, *, term_weights=None):
        """Hỏi Gemini với các nguồn được gửi ra ngoài trong ``hits`` (``visibility.shareable_outside``); trả
        ``(res, hits, info)``. Mọi lỗi ở bước này đều giữ kết quả local: câu trả lời đã có không được mất vì Gemini."""
        public = [hit for hit in hits if self._shareable_outside(hit["chunk"])]
        info = {"reason": reason}
        if not public:
            info["status"] = "not_public"
            return res, hits, info
        try:
            g_res, g_info = router.ask_gemini(self.cfg, question, public, term_weights=term_weights)
        except gemini.QuotaExceeded as exc:
            info.update(status="quota", error=str(exc))
            return res, hits, info
        except gemini.GeminiError as exc:
            logging.warning("Gemini lỗi, giữ câu trả lời local: %s", exc)
            info.update(status="error", error=str(exc))
            return res, hits, info
        except Exception as exc:  # cấu hình thiếu khoá, lỗi ghi file đếm lượt...: chỉ báo tên lỗi, không lộ chi tiết
            logging.exception("Bộ chọn đường Gemini lỗi, giữ câu trả lời local")
            info.update(status="error", error=type(exc).__name__)
            return res, hits, info
        info.update(g_info)
        if g_res is None:
            return res, hits, info
        return g_res, public, info

    def _overview_by_gemini(self, retriever, video_id, start, end, ranges, allowed_sources, role):
        """Tổng hợp tóm tắt cả video qua Gemini một lần (không giữ khoá GPU local), chỉ khi ``gemini.overview`` bật và
        toàn bộ đoạn của video đạt ``visibility.shareable_outside``.

        Gửi câu hỏi chuẩn ``router.CANONICAL_OVERVIEW_QUESTION`` thay cho chữ người hỏi gõ để không gửi văn bản người
        dùng ra ngoài máy và mọi lần tóm tắt cùng một video trúng chung cache đĩa. Trả ``(res, hits, info)``; ``res`` là
        ``None`` khi tắt cờ, video chưa công khai hoặc Gemini lỗi/hết lượt (bên gọi tự quay về đường local).

        Ngân sách nguồn là ``gemini.overview_num_ctx`` (thời gian chờ ``gemini.overview_timeout_s``). Nguyên văn mọi phần
        vừa ngân sách thì gửi hết và ghi chú nói "toàn bộ nội dung"; không vừa thì ``qa.build_messages`` rút gọn nguồn
        nên ghi chú nói "lấy mẫu". ``info["complete"]`` cho biết trường hợp nào đã xảy ra.
        """
        if not router.overview_allowed(self.cfg, role=role):
            return None, None, None
        found = retriever.range_chunks(video_id, start, end, allowed_sources=allowed_sources)
        if not found:
            return None, None, None
        info = {"reason": "overview"}
        if not all(self._shareable_outside(hit["chunk"]) for hit in found):
            info["status"] = "not_public"
            return None, None, info
        gcfg = self.cfg["gemini"]
        num_ctx = int(gcfg["overview_num_ctx"])
        grouped_hits = time_range.group_overview_hits(found, int(gcfg["overview_max_sources"]))
        # Ghi chú phải đúng sự thật: chỉ nói "toàn bộ" khi nguyên văn mọi phần vừa ngân sách (không bị rút gọn).
        complete_note = build_time_note(start, end, ranges, complete=True, overview=True)
        complete = time_range.chunks_fit(router.CANONICAL_OVERVIEW_QUESTION, [hit["chunk"] for hit in grouped_hits],
                                         num_ctx, complete_note)
        overview_note = complete_note if complete else build_time_note(start, end, ranges, complete=False,
                                                                       overview=True)
        info["complete"] = complete
        try:
            g_res, g_info = router.ask_gemini(
                self.cfg,
                router.CANONICAL_OVERVIEW_QUESTION,
                grouped_hits,
                term_weights=retriever.index.bm25.idf,
                note=overview_note,
                max_output_tokens=int(gcfg["overview_max_output_tokens"]),
                num_ctx=num_ctx,
                timeout_s=float(gcfg["overview_timeout_s"]),
            )
        except gemini.QuotaExceeded as exc:
            info.update(status="quota", error=str(exc))
            return None, None, info
        except gemini.GeminiError as exc:
            logging.warning("Gemini tóm tắt video lỗi, quay về local: %s", exc)
            info.update(status="error", error=str(exc))
            return None, None, info
        except Exception as exc:
            logging.exception("Tổng hợp tổng quan qua Gemini lỗi, quay về local")
            info.update(status="error", error=type(exc).__name__)
            return None, None, info
        info.update(g_info)
        if g_res is None:
            return None, None, info
        return g_res, grouped_hits, info

    def ask(self, question, mode=None, llm_lock=None, lock_timeout=10, owner_id=None,
            shared_only=False, allowed_sources=None, project_id=None, admin=False,
            time_video_id=None, time_from=None, time_to=None, guest=False, hyde=None, deep=False,
            intent=None):
        """Tìm nguồn rồi gọi LLM trả lời, chỉ trên những nguồn người hỏi được phép xem.

        Nguồn được lọc theo quyền xem (``owner_id``, ``shared_only``, ``admin``) và theo ``project_id``
        nếu có. ``llm_lock`` là khoá GPU dùng chung: chờ quá ``lock_timeout`` giây thì ném
        ``ModelBusyError``. Trả về câu trả lời, danh sách nguồn kèm link tới đúng mốc thời gian/mục,
        và thời gian của từng bước.

        ``time_video_id`` là video người hỏi đang chọn (chỉ truyền khi phạm vi là đúng một video). Khi có, câu hỏi
        được đọc mốc thời gian (``time_query.parse_time_query``) cùng ``time_from``/``time_to`` do giao diện gửi:
        khoảng gõ trong câu thắng, rồi tới trường ``time_*``, rồi mốc đơn gõ trong câu. Có mốc thì đoạn được lấy
        theo thời gian (``Retriever.search_time``, vẫn qua ``allowed_sources``) thay vì tìm toàn chỉ mục, và yêu
        cầu gửi LLM có thêm ghi chú về khoảng đó. Mốc bắt đầu vượt độ dài video thì bỏ qua (hành vi cũ); mốc kết
        thúc vượt thì kẹp về cuối video.

        ``retrieval.time_range_mode: map_reduce`` và khoảng có hơn ``top_k`` đoạn thì tóm tắt từng phần rồi trả lời từ
        các bản tóm tắt (``time_range``), nguồn trả về là bản tóm tắt; khoảng cần quá ``time_max_windows`` phần thì
        không gọi LLM mà trả câu nhắc thu hẹp khoảng (``notice`` là ``True``). ``guest``: người hỏi là khách, số phần
        tối đa lấy thêm ``limits.guest.time_max_windows`` (``_max_windows``).

        ``retrieval.overview_route`` (mặc định tắt): câu tổng quan ("tóm tắt video này", ``question_intent``) không có
        mốc thời gian được định tuyến sang đường tóm tắt. Có ``time_video_id`` thì coi cả video là khoảng ``[0, độ dài]``
        và đi đường theo khoảng ở trên (``timing.route`` là ``overview``); không chọn video thì không gọi LLM, trả câu
        nhắc chọn một video (``notice`` là ``True``).

        ``intent="overview"`` (nút "Tóm tắt video") coi câu hỏi là tổng quan mà không cần nhận diện (vẫn cần cờ
        ``retrieval.overview_route``); câu gõ tay được nhận diện bằng luật, cổng cosine rồi LLM phân loại (``_check_overview``).
        ``timing.route_check`` ghi lớp nào quyết định: ``intent``, ``rule``, ``router_gate_skip``, ``llm_yes``, ``llm_no``, ``llm_error``.

        ``hyde`` bật/tắt HyDE cho riêng lời gọi này (``None`` theo ``retrieval.hyde``). HyDE chỉ chạy với câu hỏi
        thường (không có mốc thời gian) ở chế độ ``hybrid``: lời gọi Ollama sinh đoạn giả định chạy dưới ``llm_lock``
        (lấy rồi nhả trước khi tìm, không giữ lồng với lần lấy khoá trả lời) và đoạn giả định không nằm trong kết quả.

        Gemini (``gemini.enabled``, ``llm.router``): với câu hỏi thường, sau khi Ollama trả lời (đã nhả khoá GPU), câu hỏi
        được chuyển lên Gemini khi Ollama từ chối dù có nguồn, hoặc khi ``deep=True`` ("Hỏi sâu") và vai trò được phép;
        chỉ nguồn qua được ``visibility.shareable_outside`` (public không có chủ, hoặc admin đã duyệt) được gửi đi. Kết quả có ``answered_by`` (``local``/``gemini``) và, khi bộ chọn đường chạy,
        ``gemini`` (lý do, trạng thái, model; không có khoá).
        """
        t0 = time.time()
        retriever = self.retriever
        if retriever is None:
            retriever = Retriever(self.index, self.embedder, self.cfg["retrieval"])
        caller_allowed = None if allowed_sources is None else set(allowed_sources)  # trước khi lọc quyền xem
        visible_sources = self._visible_sources(owner_id, shared_only, admin, project_id)
        if project_id is not None:
            allowed_sources = visible_sources if allowed_sources is None else set(allowed_sources) & visible_sources
        elif admin:
            pass
        elif allowed_sources is None:
            allowed_sources = visible_sources
        else:
            allowed_sources = set(allowed_sources) & visible_sources
        window = self._time_window(question, time_video_id, time_from, time_to)
        overview = False
        route_timing = {}
        # Chọn đúng một nguồn không phải video (tài liệu) thì luôn tìm kiếm thường: khỏi tốn một lần phân loại vô ích.
        single_other = not time_video_id and project_id is None and caller_allowed is not None and len(caller_allowed) == 1
        is_overview = False
        if (window is None and self.cfg["retrieval"].get("overview_route", False)
                and time_from is None and not single_other):
            t_check = time.time()
            if intent == "overview":
                is_overview, label = True, "intent"  # người học bấm nút "Tóm tắt video": không cần nhận diện
            else:
                is_overview, label = self._check_overview(question, llm_lock, lock_timeout)
            route_timing = {"route_check": label, "route_check_s": round(time.time() - t_check, 3)}
        if is_overview:
            # Câu tổng quan không có mốc thời gian: coi cả video là một khoảng, đi đường theo khoảng sẵn có.
            if time_video_id:
                window = self._overview_window(question, time_video_id)
                overview = window is not None
            elif project_id is not None or caller_allowed is None or len(caller_allowed) != 1:
                # Hỏi trên cả thư viện hoặc cả dự án (không chọn đúng một nguồn): cần chọn một video.
                return self._overview_need_video(mode, t0, route_timing)
            # Chọn đúng một tài liệu: giữ tìm kiếm thường.
        role = "admin" if admin else ("guest" if guest else "user")
        note = None
        # Luật hẹp cho ghi chú câu tổng quan của đường local (qa.OVERVIEW_NO_INFER_RULE); đường Gemini không đổi.
        no_infer = self.cfg["retrieval"].get("overview_no_infer", False)
        answer_lcfg = self.cfg["llm"]
        plan = None
        hyde_s = None
        answered_by = "local"
        gemini_info = None
        gemini_s = None
        res = None
        gemini_spent = 0.0
        if window is None:
            search_kwargs = {}
            use_hyde = self.cfg["retrieval"].get("hyde", False) if hyde is None else hyde
            if use_hyde and (mode or self.cfg["retrieval"].get("mode", "hybrid")) == "hybrid":
                passage, hyde_s = self._hyde_passage(question, llm_lock, lock_timeout)
                if passage:
                    search_kwargs["hyde_passage"] = passage
            hits = retriever.search(question, mode=mode, allowed_sources=allowed_sources, **search_kwargs)
        else:
            start, end, rank_query = window
            ranges = []
            if end is not None:
                ranges = code_screen_ranges(self.cfg, time_video_id, start, end,
                                            int(self.cfg["retrieval"]["time_max_code_ranges"]))
            if overview:
                t_g0 = time.time()
                res, hits, gemini_info = self._overview_by_gemini(
                    retriever, time_video_id, start, end, ranges, allowed_sources, role
                )
                if gemini_info is not None:
                    gemini_spent = time.time() - t_g0
                    gemini_s = round(gemini_spent, 2)
                if res is not None:
                    answered_by = "gemini"
            if res is None:
                plan = self._plan_range(time_video_id, start, end, allowed_sources)
                if plan is not None and len(plan) > self._max_windows(guest):
                    return self._range_too_long(window, len(plan), mode, t0, guest=guest, overview=overview,
                                           route_timing=route_timing)
                if plan is not None and len(plan) == 1:
                    # Cả khoảng chỉ vừa một phần: đưa nguyên văn các đoạn nếu vừa ngân sách trả lời, đỡ một lần tóm tắt.
                    complete_note = build_time_note(start, end, ranges, complete=True, overview=overview,
                                                    no_infer=no_infer)
                    if time_range.chunks_fit(question, plan[0].chunks, int(self.cfg["llm"]["num_ctx"]), complete_note):
                        hits = time_range.chunks_to_hits(plan[0].chunks)
                        note = complete_note
                        answer_lcfg = self._range_llm_cfg()
                        plan = None
                if plan is not None:
                    hits = []
                elif note is None:
                    hits = retriever.search_time(rank_query, time_video_id, start, end, allowed_sources=allowed_sources)
                    nearby = bool(hits) and all(hit.get("time_nearby") for hit in hits)
                    note = build_time_note(start, end, [] if nearby else ranges, nearby=nearby, overview=overview,
                                           no_infer=no_infer)
        t1 = time.time()
        extra_timing = {}
        leaf_summaries = []
        if res is None:
            # Một lần lấy khoá GPU bao cả map lẫn reduce, để câu hỏi khác không chen giữa các lần gọi LLM.
            if llm_lock is not None and not llm_lock.acquire(timeout=lock_timeout):
                raise ModelBusyError("Shared GPU slot did not become available before the request deadline.")
            try:
                if plan is not None:
                    hits, res, extra_timing, leaf_summaries = self._answer_by_summaries(
                        question, time_video_id, plan, start, end, ranges, overview=overview
                    )
                    if res is None:
                        leaf_summaries = []
                        # Mọi phần tóm tắt rỗng: dùng cách sample thay vì báo "không có trong nguồn".
                        hits = retriever.search_time(rank_query, time_video_id, start, end,
                                                     allowed_sources=allowed_sources)
                        nearby = bool(hits) and all(hit.get("time_nearby") for hit in hits)
                        note = build_time_note(start, end, [] if nearby else ranges, nearby=nearby, overview=overview,
                                               no_infer=no_infer)
                        answer_lcfg = self._range_llm_cfg()  # cùng cửa sổ với map để Ollama không nạp lại model
                        extra_timing["fallback"] = "sample"
                if res is None:
                    # IDF của BM25 trên toàn chỉ mục giúp qa giữ đúng phần liên quan khi phải rút gọn nguồn.
                    res = answer_question(question, hits, answer_lcfg, term_weights=retriever.index.bm25.idf,
                                          note=note)
            finally:
                if llm_lock is not None:
                    llm_lock.release()
        t2 = time.time()
        if plan is None and note is None and not overview:
            reason = router.escalation_reason(self.cfg, res, hits, role=role, deep=deep)
            if reason:
                t_g0 = time.time()
                res, hits, gemini_info = self._ask_gemini(question, res, hits, reason,
                                                          term_weights=retriever.index.bm25.idf)
                gemini_s = round(time.time() - t_g0, 2)
                if gemini_info.get("status") == "answered":
                    answered_by = "gemini"
        t3 = time.time()
        sources = []
        for n in res["source_ns"]:
            c = hits[n - 1]["chunk"]
            document_id = c.get("document_id")
            is_document = bool(document_id)
            m = self.document_meta.get(document_id, {}) if is_document else self.meta.get(c.get("video_id"), {})
            section = c.get("section")
            sources.append(
                {
                    "n": n,
                    "chunk_id": c["chunk_id"],
                    "source_type": "document" if is_document else "video",
                    "video_id": c.get("video_id"),
                    "youtube_id": m.get("youtube_id"),
                    "document_id": document_id,
                    "section": section,
                    "title": m.get("title") or c.get("title"),
                    "start": c.get("start"),
                    "end": c.get("end"),
                    "label": f"Mục {section}" if is_document else f"{fmt_time(c['start'])}-{fmt_time(c['end'])}",
                    "text": c["text"],
                    "link": f"/api/documents/{document_id}/sections/{section}" if is_document else (
                        f"/api/videos/{c['video_id']}/file#t={int(c['start'])}"
                        if m.get("source_type") == "upload"
                        else source_link(m.get("url"), c["video_id"], c["start"])
                    ),
                    "cited": res["cited"],
                    "score": hits[n - 1]["score"],
                    "matched_concepts": hits[n - 1].get("matched_concepts", []),
                }
            )
        part_summaries = []
        if leaf_summaries and not res.get("no_sources", not res["found"]):
            m = self.meta.get(time_video_id, {})
            is_upload = m.get("source_type") == "upload"
            for n, summary in enumerate(leaf_summaries, start=1):
                part_summaries.append(
                    {
                        "n": n,
                        "source_type": "video",
                        "video_id": time_video_id,
                        "youtube_id": m.get("youtube_id"),
                        "title": m.get("title"),
                        "start": summary.start,
                        "end": summary.end,
                        "label": f"{fmt_time(summary.start)}-{fmt_time(summary.end)}",
                        "text": summary.text,
                        "link": (
                            f"/api/videos/{time_video_id}/file#t={int(summary.start)}"
                            if is_upload
                            else source_link(m.get("url"), time_video_id, summary.start)
                        ),
                    }
                )
        payload = {
            "answer": res["answer"],
            "found": res["found"],
            "cited": res["cited"],
            "no_sources": res.get("no_sources", not res["found"]),
            "sources": sources,
            "matched_concepts": sorted({term for hit in hits for term in hit.get("matched_concepts", [])}),
            "mode": mode or self.cfg["retrieval"].get("mode", "hybrid"),
            "time_window": None if window is None else {"start": window[0], "end": window[1]},
            "timing": {"retrieve_s": round(max(0.0, (t1 - t0) - gemini_spent), 3), "llm_s": round(t2 - t1, 2),
                       **extra_timing, **({"route": "overview"} if overview else {}), **route_timing},
            "answered_by": answered_by,
        }
        if gemini_info is not None:
            payload["gemini"] = gemini_info
            payload["timing"]["gemini_s"] = gemini_s if gemini_s is not None else round(t3 - t2, 2)
        if hyde_s is not None:
            payload["timing"]["hyde_s"] = hyde_s
        if part_summaries:
            payload["part_summaries"] = part_summaries
        return payload
