"""Hợp nhất nhiều bảng xếp hạng (vector, BM25, graph) bằng RRF hoặc tổ hợp lồi chuẩn hoá min-max."""


def rrf_fuse(rankings, k=60, weights=None):
    """Reciprocal Rank Fusion. rankings: list các danh sách id đã xếp hạng (tốt nhất trước).

    ``weights`` là trọng số tương ứng của từng bảng xếp hạng (mặc định ``None`` giữ nguyên 1.0 mỗi bảng).
    Trả về ``[(id, score)]`` giảm dần theo ``score`` (hoà điểm thì tăng dần theo ``id``).
    """
    if weights is not None and len(weights) != len(rankings):
        raise ValueError("Số trọng số phải khớp số bảng xếp hạng")
    score = {}
    for index, ranking in enumerate(rankings):
        weight = 1.0 if weights is None else float(weights[index])
        if weight <= 0.0:
            continue
        for rank, doc in enumerate(ranking, start=1):
            score[doc] = score.get(doc, 0.0) + weight / (k + rank)
    return sorted(score.items(), key=lambda x: (-x[1], x[0]))


def convex_fuse(score_maps, weights=None):
    """Tổ hợp lồi sau chuẩn hoá min-max trên từng bảng điểm (Bruch et al., TOIS 2023).

    ``score_maps`` là danh sách ``{doc_id: score}``. Tài liệu thiếu trong bảng nhận ``0.0`` ở bảng đó;
    khi ``max == min`` thì chuẩn hoá về ``1.0`` nếu điểm ``> 0``, ngược lại ``0.0``.
    Trả về ``[(id, score)]`` sắp theo ``(-score, doc_id)``.
    """
    if not score_maps:
        return []
    if weights is None:
        resolved_weights = [1.0 / len(score_maps)] * len(score_maps)
    else:
        if len(weights) != len(score_maps):
            raise ValueError("Số trọng số phải khớp số bảng điểm")
        resolved_weights = [float(w) for w in weights]
    normalized = []
    docs = set()
    for smap, weight in zip(score_maps, resolved_weights):
        if weight <= 0.0 or not smap:
            normalized.append({})
            continue
        docs.update(smap.keys())
        values = [float(v) for v in smap.values()]
        lo, hi = min(values), max(values)
        if hi == lo:
            const = 1.0 if hi > 0.0 else 0.0
            normalized.append({doc: const for doc in smap})
        else:
            span = hi - lo
            normalized.append({doc: (float(val) - lo) / span for doc, val in smap.items()})
    fused = [
        (doc, sum(weight * norm.get(doc, 0.0) for norm, weight in zip(normalized, resolved_weights)))
        for doc in docs
    ]
    return sorted(fused, key=lambda x: (-x[1], x[0]))
