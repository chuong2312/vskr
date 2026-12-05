"""Dịch vụ hỏi đáp: ghép chỉ mục, mô hình nhúng, bộ tìm kiếm và LLM.

Server dùng chung một ``Service`` đã nạp sẵn trong RAM (xem ``api.handlers.runtime``); CLI
``vskr ask`` tạo một bản riêng và không áp phân quyền.
"""
import time

from .retrieval import index as index_mod
from .retrieval.embedder import Embedder
from .qa import answer_question, build_time_note
from .retrieval.retriever import Retriever
from .retrieval.time_query import code_screen_ranges, parse_time_query
from .util import fmt_time, source_link
from .access.visibility import is_visible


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
        keys = ("model", "query_prefix", "passage_prefix", "max_seq_length")
        if any(built_embedding.get(key) != cfg["embedding"].get(key) for key in keys):
            raise RuntimeError("Cấu hình embedding đã đổi (tiền tố hoặc tham số mã hóa). Chạy lại: vskr index")
        built_chunk = self.index.info.get("chunk")
        # So phần cấu hình quyết định kết quả: chỉ mục dựng trước khi có chunk.mode vẫn nạp được.
        same_chunking = index_mod.chunk_signature(built_chunk) == index_mod.chunk_signature(cfg["chunk"])
        if built_chunk is not None and not same_chunking:
            raise RuntimeError("Cấu hình chia đoạn đã đổi so với chỉ mục. Chạy lại: vskr index")
        self.embedder = Embedder(cfg["embedding"])
        self.retriever = Retriever(self.index, self.embedder, cfg["retrieval"])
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

    def ask(self, question, mode=None, llm_lock=None, lock_timeout=10, owner_id=None,
            shared_only=False, allowed_sources=None, project_id=None, admin=False,
            time_video_id=None, time_from=None, time_to=None):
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
        """
        t0 = time.time()
        retriever = self.retriever
        if retriever is None:
            retriever = Retriever(self.index, self.embedder, self.cfg["retrieval"])
        visible_sources = set()
        for chunk in self.index.chunks:
            source_id = chunk.get("video_id") or chunk.get("document_id")
            if not source_id or (project_id is not None and chunk.get("project_id") != project_id):
                continue
            metadata = (self.meta if chunk.get("video_id") else self.document_meta).get(source_id, {})
            if not metadata.get("owner") and not metadata.get("owner_id") and chunk.get("owner_id"):
                metadata = {**metadata, "owner_id": chunk["owner_id"]}
            if is_visible(metadata, owner_id, shared_only=shared_only, admin=admin):
                visible_sources.add(source_id)
        if project_id is not None:
            allowed_sources = visible_sources if allowed_sources is None else set(allowed_sources) & visible_sources
        elif admin:
            pass
        elif allowed_sources is None:
            allowed_sources = visible_sources
        else:
            allowed_sources = set(allowed_sources) & visible_sources
        window = self._time_window(question, time_video_id, time_from, time_to)
        note = None
        if window is None:
            hits = retriever.search(question, mode=mode, allowed_sources=allowed_sources)
        else:
            start, end, rank_query = window
            hits = retriever.search_time(rank_query, time_video_id, start, end, allowed_sources=allowed_sources)
            ranges = []
            if end is not None:
                ranges = code_screen_ranges(self.cfg, time_video_id, start, end,
                                            int(self.cfg["retrieval"]["time_max_code_ranges"]))
            nearby = bool(hits) and all(hit.get("time_nearby") for hit in hits)
            note = build_time_note(start, end, [] if nearby else ranges, nearby=nearby)
        t1 = time.time()
        if llm_lock is not None and not llm_lock.acquire(timeout=lock_timeout):
            raise ModelBusyError("Shared GPU slot did not become available before the request deadline.")
        try:
            # IDF của BM25 trên toàn chỉ mục giúp qa giữ đúng phần liên quan khi phải rút gọn nguồn.
            res = answer_question(question, hits, self.cfg["llm"], term_weights=retriever.index.bm25.idf, note=note)
        finally:
            if llm_lock is not None:
                llm_lock.release()
        t2 = time.time()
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
        return {
            "answer": res["answer"],
            "found": res["found"],
            "cited": res["cited"],
            "no_sources": res.get("no_sources", not res["found"]),
            "sources": sources,
            "matched_concepts": sorted({term for hit in hits for term in hit.get("matched_concepts", [])}),
            "mode": mode or self.cfg["retrieval"].get("mode", "hybrid"),
            "time_window": None if window is None else {"start": window[0], "end": window[1]},
            "timing": {"retrieve_s": round(t1 - t0, 3), "llm_s": round(t2 - t1, 2)},
        }
