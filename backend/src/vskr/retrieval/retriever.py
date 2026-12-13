"""Tìm các đoạn liên quan tới câu hỏi theo 5 chế độ: ``vector``, ``bm25``, ``hybrid``, ``graph``, ``hybrid_graph``.

``hybrid`` hợp nhất vector và BM25 bằng RRF; ``hybrid_graph`` thêm bảng xếp hạng từ đồ thị tri thức.
``allowed_sources`` giới hạn kết quả trong các video/tài liệu người xem được phép thấy; mặt nạ
tương ứng được cache (LRU, tối đa 512 tập nguồn).
"""
from collections import OrderedDict
import logging
import threading

import numpy as np

from .bm25 import tokenize
from .fusion import convex_fuse, rrf_fuse
from .knowledge_graph import search_graph
from .reranker import shared_reranker

log = logging.getLogger(__name__)

ALLOWED_MASK_CACHE_SIZE = 512


class Retriever:
    """Bộ tìm kiếm trên một chỉ mục đã nạp, dùng chung cho mọi câu hỏi."""
    def __init__(self, index, embedder, rcfg):
        fusion = str(rcfg.get("fusion", "rrf") or "rrf").strip().lower()
        if fusion not in ("rrf", "convex"):
            raise ValueError(f"fusion không hợp lệ: {fusion}")
        self.index, self.embedder, self.cfg = index, embedder, rcfg
        self._semantic_terms_cache = {}
        self._allowed_mask_cache = OrderedDict()
        self._allowed_mask_cache_lock = threading.Lock()
        self._reranker = None  # test gán bản giả ở đây; bình thường dùng bản chung theo cấu hình

    def _allowed_mask(self, allowed_sources):
        if allowed_sources is None:
            return None
        key = frozenset(str(item) for item in allowed_sources)
        with self._allowed_mask_cache_lock:
            mask = self._allowed_mask_cache.get(key)
            if mask is not None:
                self._allowed_mask_cache.move_to_end(key)
                return mask
        mask = np.array([
            str(chunk.get("video_id") or chunk.get("document_id") or "") in key
            for chunk in self.index.chunks
        ], dtype=bool)
        with self._allowed_mask_cache_lock:
            cached = self._allowed_mask_cache.get(key)
            if cached is not None:
                self._allowed_mask_cache.move_to_end(key)
                return cached
            self._allowed_mask_cache[key] = mask
            if len(self._allowed_mask_cache) > ALLOWED_MASK_CACHE_SIZE:
                self._allowed_mask_cache.popitem(last=False)
            return mask

    def _semantic_graph_terms(self, vector_scores, query, limit=5):
        """Lấy khái niệm trong đồ thị của các đoạn gần nhất theo vector nhúng, dùng làm điểm neo mềm cho truy vấn graph."""
        cache_key = query.casefold().strip()
        if cache_key in self._semantic_terms_cache:
            return self._semantic_terms_cache[cache_key]
        concepts_by_source = {}
        nodes = {node["id"]: node for node in self.index.graph.get("nodes", [])}
        for edge in self.index.graph.get("edges", []):
            if edge.get("type") != "MENTIONS":
                continue
            concept = nodes.get(edge.get("from"), {})
            source = edge.get("to")
            if concept.get("kind") == "concept" and source:
                concepts_by_source.setdefault(source, set()).add(concept.get("label", ""))

        query_terms = set(tokenize(query))
        ranked_chunks = np.argsort(-vector_scores)[:limit]
        semantic_terms = {}
        for idx in ranked_chunks:
            similarity = max(0.0, min(1.0, float(vector_scores[idx])))
            if similarity < 0.35:
                continue
            source_id = f"source:{self.index.chunks[int(idx)]['chunk_id']}"
            weight = 0.5 + 0.5 * similarity
            for label in concepts_by_source.get(source_id, ()):
                label_tokens = set(tokenize(label))
                if label_tokens and label_tokens <= query_terms:
                    continue
                semantic_terms[label] = max(semantic_terms.get(label, 0.0), weight)
        if len(self._semantic_terms_cache) >= 512:
            self._semantic_terms_cache.clear()
        self._semantic_terms_cache[cache_key] = semantic_terms
        return semantic_terms

    def _bm25_subtokens(self):
        return bool(self.cfg.get("bm25_subtokens", False))

    def _get_reranker(self):
        return self._reranker or shared_reranker(self.cfg["rerank"])

    def _search_hyde(self, query, hyde_passage, mode, top_k, experiment, allowed_sources):
        """``_search`` bằng câu hỏi gốc, và nếu có ``hyde_passage`` (chế độ ``hybrid``) thì thêm một lượt tìm bằng
        đoạn giả định (nhúng như passage) rồi gộp hai bảng xếp hạng bằng RRF (HyDE, Gao et al. 2022).

        Đây là biến thể của HyDE gốc (một mẫu, kèm BM25 và RRF với câu hỏi). Cả hai lượt đã lọc ``allowed_sources``. Đoạn giả định chỉ dùng để tìm; kết quả trả về là các đoạn của chỉ mục
        và không mang đoạn giả định.
        """
        hits = self._search(query, mode, top_k, experiment, allowed_sources)
        if not hyde_passage or (mode or self.cfg.get("mode", "hybrid")) != "hybrid":
            return hits
        if not hits and self.cfg.get("min_vector_score") is not None:
            # Câu hỏi gốc không qua cổng min_vector_score (không có nguồn): đoạn giả định (passage-passage, cosine cao
            # hơn) không được cứu, nếu không câu hỏi ngoài chủ đề sẽ có nguồn không liên quan.
            return hits
        hyde_hits = self._search(hyde_passage, mode, top_k, experiment, allowed_sources, query_is_passage=True)
        by_idx = {hit["idx"]: hit for hit in hyde_hits}
        by_idx.update({hit["idx"]: hit for hit in hits})
        fused = rrf_fuse([[hit["idx"] for hit in hits], [hit["idx"] for hit in hyde_hits]],
                         k=self.cfg.get("rrf_k", 60))[:top_k]
        return [{**by_idx[i], "score": score} for i, score in fused]

    def search(self, query, mode=None, top_k=None, experiment=None, allowed_sources=None, rerank=None,
               hyde_passage=None):
        """Như ``_search``; nếu ``retrieval.rerank.enabled`` thì lấy ``candidates`` đoạn đã lọc quyền,
        chấm lại bằng cross-encoder rồi trả về ``top_k``. Model lỗi thì giữ thứ tự cũ.

        ``rerank=False`` bỏ bước xếp hạng lại dù cấu hình bật: trang đồ thị cần điểm graph, còn trang
        đánh giá chạy hàng trăm lượt tìm nên không chờ nổi khoảng 28 giây mỗi lượt trên CPU.

        ``hyde_passage`` là đoạn trả lời giả định do HyDE sinh (``retrieval/hyde.py``): ở chế độ ``hybrid`` đoạn này được
        tìm thêm rồi gộp RRF với kết quả của câu hỏi gốc, trước khi xếp hạng lại. Bộ xếp hạng lại luôn chấm theo
        ``query`` (câu hỏi gốc), không bao giờ theo đoạn giả định.
        """
        top_k = top_k or self.cfg.get("top_k", 5)
        rcfg = self.cfg.get("rerank") or {}
        if rerank is False or not rcfg.get("enabled"):
            return self._search_hyde(query, hyde_passage, mode, top_k, experiment, allowed_sources)
        hits = self._search_hyde(query, hyde_passage, mode, max(top_k, int(rcfg["candidates"])), experiment,
                                 allowed_sources)
        min_score = rcfg.get("min_score")
        if len(hits) > 1 or (min_score is not None and len(hits) == 1):
            scores = self._get_reranker().score(query, [hit["chunk"]["text"] for hit in hits])
            if scores is not None and len(scores) == len(hits):
                order = sorted(range(len(hits)), key=lambda i: -scores[i])
                hits = [{**hits[i], "fused_score": hits[i]["score"], "score": scores[i]} for i in order]
                if min_score is not None and hits[0]["score"] < float(min_score):
                    return []
        return hits[:top_k]

    def _video_chunk_ids(self, video_id, allowed_mask):
        """Vị trí các đoạn của ``video_id`` mà mặt nạ quyền xem cho phép (``allowed_mask`` ``None`` là cho hết)."""
        return [i for i, chunk in enumerate(self.index.chunks)
                if chunk.get("video_id") == video_id and (allowed_mask is None or allowed_mask[i])]

    def range_chunks(self, video_id, start, end, allowed_sources=None):
        """Mọi đoạn của ``video_id`` giao khoảng ``[start, end]`` mà người hỏi được xem, theo thứ tự thời gian.

        Dùng chung mặt nạ ``allowed_sources`` với ``search_time``; ``video_id`` không nằm trong ``allowed_sources``
        thì rỗng. Trả ``[{"idx", "score", "chunk"}, ...]``.
        """
        chunks = self.index.chunks
        ids = [i for i in self._video_chunk_ids(video_id, self._allowed_mask(allowed_sources))
               if chunks[i]["end"] > start and chunks[i]["start"] < end]
        ids.sort(key=lambda i: (chunks[i]["start"], i))
        return [{"idx": i, "score": 0.0, "chunk": chunks[i]} for i in ids]

    def search_time(self, query, video_id, start, end=None, top_k=None, allowed_sources=None):
        """Lấy đoạn của một video theo mốc thời gian, không dùng tìm kiếm toàn chỉ mục.

        Chỉ xét đoạn của ``video_id`` mà người hỏi được xem (``allowed_sources``; ``video_id`` không nằm trong
        đó thì trả rỗng). Trả ``[{"idx", "score", "chunk"}, ...]`` theo thứ tự thời gian; khi phải lấy đoạn gần nhất
        (xem dưới), mỗi phần tử có thêm ``"time_nearby": True``.

        - Một mốc (``end`` là ``None``): xét các đoạn giao ``[start - W, start + W]`` với
          ``W = retrieval.time_window_s``. Đoạn chứa mốc (hoặc gần mốc nhất) luôn được lấy, vì câu như "câu lệnh
          này làm gì?" hỏi về đúng lúc đó mà điểm theo nghĩa không phân biệt được; các chỗ còn lại theo điểm
          hybrid (RRF của vector và BM25) của ``query``, tối đa ``top_k`` đoạn.
        - Khoảng ``[start, end]``: các đoạn giao với khoảng. Nhiều hơn ``top_k`` thì lấy ``top_k`` đoạn rải đều
          theo thời gian (luôn có đoạn đầu và đoạn cuối).
        - Mốc hoặc khoảng rơi vào khe không có đoạn nào (ví dụ lúc im lặng dài): lấy ``top_k`` đoạn gần nhất theo
          thời gian, để không trả "không có trong nguồn" khi video vẫn có nội dung ngay cạnh đó.
        """
        top_k = top_k or self.cfg.get("top_k", 5)
        idx = self.index
        allowed_mask = self._allowed_mask(allowed_sources)
        own = self._video_chunk_ids(video_id, allowed_mask)
        if not own:
            return []
        point = end is None
        a, b = (start, start) if point else (start, end)
        # Khoảng cách thời gian từ đoạn tới mốc/khoảng; 0 khi đoạn chứa mốc hoặc giao với khoảng.
        dist = {i: max(0.0, idx.chunks[i]["start"] - b, a - idx.chunks[i]["end"]) for i in own}

        def by_time(ids):
            return sorted(ids, key=lambda i: (idx.chunks[i]["start"], i))

        if point:
            window = float(self.cfg["time_window_s"])
            lo, hi = start - window, start + window
        else:
            lo, hi = start, end
        cands = [i for i in own if idx.chunks[i]["end"] > lo and idx.chunks[i]["start"] < hi]
        if not cands:
            nearest = sorted(own, key=lambda i: (dist[i], idx.chunks[i]["start"], i))[:top_k]
            return [{"idx": i, "score": 0.0, "chunk": idx.chunks[i], "time_nearby": True} for i in by_time(nearest)]
        if not point:
            cands = by_time(cands)
            if len(cands) > top_k:
                last = len(cands) - 1
                cands = [cands[round(n * last / (top_k - 1))] if top_k > 1 else cands[last // 2] for n in range(top_k)]
            return [{"idx": i, "score": 0.0, "chunk": idx.chunks[i]} for i in cands]
        anchor = min(cands, key=lambda i: (dist[i], idx.chunks[i]["start"], i))
        q = self.embedder.encode_query(query)
        vec = idx.vectors @ q
        vr = sorted(cands, key=lambda i: -float(vec[i]))
        bm = np.array(idx.bm25.scores(tokenize(query, subtokens=self._bm25_subtokens()), allowed_docs=allowed_mask))
        br = [i for i in sorted(cands, key=lambda i: -float(bm[i])) if bm[i] > 0]
        scores = dict(rrf_fuse([vr, br], k=self.cfg.get("rrf_k", 60)))
        ranked = sorted((i for i in cands if i != anchor), key=lambda i: -scores.get(i, 0.0))
        picked = [anchor] + ranked[:top_k - 1]
        return [{"idx": i, "score": float(scores.get(i, 0.0)), "chunk": idx.chunks[i]} for i in by_time(picked)]

    def _search(self, query, mode=None, top_k=None, experiment=None, allowed_sources=None, query_is_passage=False):
        """Trả về tối đa ``top_k`` đoạn tốt nhất: ``[{"idx", "score", "chunk"}, ...]``, tốt nhất trước.

        ``mode`` mặc định lấy từ ``retrieval.mode``. Ở các chế độ có vector, nếu đặt
        ``retrieval.min_vector_score`` mà đoạn gần nhất vẫn thấp hơn ngưỡng thì trả về danh sách rỗng.
        ``experiment`` bật các tuỳ chọn thử nghiệm của graph (trọng số IDF, mở rộng theo nghĩa, PPR) cho
        trang đánh giá. ``query_is_passage`` nhúng ``query`` như passage thay vì như câu hỏi (đoạn giả định của HyDE).
        """
        mode = mode or self.cfg.get("mode", "hybrid")
        top_k = top_k or self.cfg.get("top_k", 5)
        cand = self.cfg.get("candidate_k", 20)
        idx = self.index
        allowed_mask = self._allowed_mask(allowed_sources)
        experiment = experiment or {}
        clean_concepts = bool(
            experiment["clean_concepts"] if "clean_concepts" in experiment
            else self.cfg.get("clean_graph_concepts", False)
        )
        graph_options = {
            "idf_weights": idx.bm25.idf if experiment.get("idf_weighting") else None,
            "ppr": bool(experiment.get("ppr")),
            "damping": float(experiment.get("damping", 0.5)),
            "seed_weight": float(experiment.get("seed_weight", 0.05)),
            "clean_concepts": clean_concepts,
        }
        if mode == "graph":
            if not idx.graph.get("nodes"):
                raise RuntimeError("Chỉ mục chưa có Đồ thị tri thức. Hãy chạy lại: vskr index")
            if experiment.get("semantic_expansion"):
                query_vector = self.embedder.encode_query(query)
                graph_options["semantic_terms"] = self._semantic_graph_terms(idx.vectors @ query_vector, query)
            hits = search_graph(idx.graph, idx.chunks, query,
                                top_k=max(top_k, cand), **graph_options)
            return [hit for hit in hits if allowed_mask is None or
                    (0 <= int(hit.get("idx", -1)) < len(allowed_mask) and allowed_mask[int(hit["idx"])])][:top_k]
        if mode == "hybrid_graph" and not idx.graph.get("nodes"):
            raise RuntimeError("Chỉ mục chưa có Đồ thị tri thức. Hãy chạy lại: vskr index")
        vec_scores = None
        if mode in ("vector", "hybrid", "hybrid_graph"):
            q = self.embedder.encode_passage(query) if query_is_passage else self.embedder.encode_query(query)
            vec_scores = idx.vectors @ q
            if allowed_mask is not None:
                vec_scores = vec_scores.copy()
                vec_scores[~allowed_mask] = -np.inf
            thr = self.cfg.get("min_vector_score")
            if (mode in ("vector", "hybrid", "hybrid_graph") and thr is not None
                    and vec_scores.size and float(vec_scores.max()) < thr):
                return []
        if mode == "vector":
            order = [int(i) for i in np.argsort(-vec_scores)[:top_k]
                     if np.isfinite(vec_scores[i])]
            pairs = [(int(i), float(vec_scores[i])) for i in order]
        elif mode == "bm25":
            s = np.array(idx.bm25.scores(tokenize(query, subtokens=self._bm25_subtokens()), allowed_docs=allowed_mask))
            order = [int(i) for i in np.argsort(-s)[:top_k] if s[i] > 0]
            pairs = [(i, float(s[i])) for i in order]
        elif mode in ("hybrid", "hybrid_graph"):
            fusion = str(self.cfg.get("fusion", "rrf") or "rrf").strip().lower()
            if fusion not in ("rrf", "convex"):
                raise ValueError(f"fusion không hợp lệ: {fusion}")
            graph_weight = float(self.cfg.get("graph_weight", 1.0))
            vr = [int(i) for i in np.argsort(-vec_scores)[:cand]
                  if np.isfinite(vec_scores[i])]
            s = np.array(idx.bm25.scores(tokenize(query, subtokens=self._bm25_subtokens()), allowed_docs=allowed_mask))
            br = [int(i) for i in np.argsort(-s)[:cand] if s[i] > 0]
            graph_hits = []
            if mode == "hybrid_graph":
                if experiment.get("semantic_expansion"):
                    graph_options["semantic_terms"] = self._semantic_graph_terms(vec_scores, query)
                graph_hits = search_graph(idx.graph, idx.chunks, query,
                                          top_k=max(cand, top_k), **graph_options)
                graph_hits = [hit for hit in graph_hits if allowed_mask is None or
                              (0 <= int(hit.get("idx", -1)) < len(allowed_mask) and allowed_mask[int(hit["idx"])])]
            if fusion == "convex":
                alpha = float(self.cfg.get("convex_alpha", 0.6))
                score_maps = [
                    {i: float(vec_scores[i]) for i in vr},
                    {i: float(s[i]) for i in br},
                ]
                weights = [alpha, 1.0 - alpha]
                if mode == "hybrid_graph":
                    score_maps.append({int(hit["idx"]): float(hit["score"]) for hit in graph_hits})
                    weights.append(graph_weight)
                fused = convex_fuse(score_maps, weights=weights)[:top_k]
            else:
                rankings = [vr, br]
                weights = [1.0, 1.0]
                if mode == "hybrid_graph":
                    rankings.append([int(hit["idx"]) for hit in graph_hits])
                    weights.append(graph_weight)
                fused = rrf_fuse(rankings, k=self.cfg.get("rrf_k", 60), weights=weights)[:top_k]
            graph_meta = {hit["idx"]: hit for hit in graph_hits} if mode == "hybrid_graph" else {}
            pairs = [(i, sc, graph_meta.get(i)) for i, sc in fused]
        else:
            raise ValueError(f"mode không hợp lệ: {mode}")
        if mode in ("hybrid", "hybrid_graph"):
            return [
                {"idx": i, "score": sc, "chunk": idx.chunks[i],
                 **({"matched_concepts": meta.get("matched_concepts", [])} if meta else {})}
                for i, sc, meta in pairs
            ]
        return [{"idx": i, "score": sc, "chunk": idx.chunks[i]} for i, sc in pairs]
