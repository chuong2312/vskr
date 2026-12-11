"""Đồ thị tri thức trên các cảnh video (có mốc thời gian) và các mục tài liệu.

Đồ thị là một file JSON cục bộ: nút nguồn giữ bằng chứng, nút khái niệm nối các loại nguồn với
nhau, và quan hệ có kiểu (tuỳ chọn, do Ollama trích) cho phép tìm kiếm nhiều bước.
"""
from collections import Counter, defaultdict, deque
import math
import re
import unicodedata

from .bm25 import tokenize


_STOP_WORDS = set(
    "a an and are as at be been bằng các cái cho có của cùng cũng đã đang để đến "
    "được đây đó do dùng gì khi không là lại làm lên mà một này nó những nào "
    "nội như ở phải qua ra rằng sau sẽ thì trong từ với vào và về vì "
    "the this that these those to of in on for from is was were use using "
    "what how why when where which who video đoạn phần bài học ví dụ chúng ta "
    "mình bạn tôi họ ấy nhé thôi".split()
)
# Đại từ xưng hô, từ đệm văn nói và động từ/danh từ chung 1 âm tiết gây nhiễu bậc cao trong đồ thị bài giảng.
_COLLOQUIAL_STOP_WORDS = set(
    "anh em thầy cô thằng ông bà bác chú chị tao tớ cậu mọi người chỗ kiểu đống "
    "thử xong luôn nhá nhỉ nha nè đấy thế vậy cực kỳ hết xem nói biết hiểu thấy "
    "làm viết chạy bấm ấn chọn nhập điền mở phần bước cách loại dạng hiện tại "
    "trước sau đầu cuối bên dưới trên ngoài rồi nhiều ít giờ lúc bây cần muốn "
    "được có thể việc thứ cả tất rất quá hơi khá đi lấy thêm nhất sao hơn hay "
    "khác giống đúng chỉ giúp bắt nữa nhưng gặp còn lần nhìn nghe mỗi từng nếu "
    "càng dễ ngay nhau theo chút tí chắc hãy đừng nay bị vâng dạ ừ ờ ok aa "
    "hả chứ chẳng nhiêu".split()
)
_ALL_STOP_WORDS = _STOP_WORDS | _COLLOQUIAL_STOP_WORDS
# Âm tiết tiếng Việt không dấu hợp lệ (dùng để nhận diện cụm 2 âm tiết như "thanh ghi" mà không lẫn menu tiếng Anh).
_VI_ASCII_SYLLABLE = re.compile(
    r"^(?:ngh|ng|nh|gh|gi|kh|ph|qu|th|tr|ch|[bcdghklmnprstvx])?"
    r"(?:[aeiou]{1,3}|uy[aeu]?|y[eu])"
    r"(?:ng|nh|ch|[cmnpt])?$"
)
_CLAUSE_SPLIT = re.compile(r"[^\w\t ]+", re.UNICODE)
_SOURCE_KINDS = ("document_section", "video_segment", "video_scene_segment")
_RELATION_TYPES = {
    "DEPENDS_ON", "PART_OF", "CAUSES", "USES", "DEFINES", "IS_A",
    "HAS_PROPERTY", "COMPARES_WITH", "RELATED_TO", "NEXT_SECTION",
}


def is_colloquial_term(text):
    """Kiểm tra nhãn khái niệm rỗng hoặc chỉ gồm từ dừng / từ khẩu ngữ văn nói."""
    raw = str(text or "").casefold().strip()
    if not raw or raw in _ALL_STOP_WORDS:
        return True
    tokens = tokenize(raw)
    return not tokens or all(token in _ALL_STOP_WORDS for token in tokens)


def _is_vietnamese_syllable(token):
    """Kiểm tra một từ đơn có phải âm tiết tiếng Việt (có dấu hoặc đúng cấu trúc vần tiếng Việt)."""
    if len(token) < 2 or len(token) > 7 or not token.isalpha():
        return False
    return (not token.isascii()) or bool(_VI_ASCII_SYLLABLE.match(token))


def keywords(text, limit=12, *, clean=False):
    """Các âm tiết hoặc từ kỹ thuật xuất hiện nhiều nhất trong văn bản, sau khi bỏ từ dừng.

    Khi ``clean=True``, loại thêm từ khẩu ngữ văn nói, ưu tiên định danh kỹ thuật (ASCII, có số
    hoặc gạch dưới) và bổ sung cụm 2 âm tiết tiếng Việt liền kề không chứa từ dừng xuất hiện ≥2 lần.
    """
    if not clean:
        counts = Counter(
            token for token in tokenize(text)
            if len(token) >= 2 and token not in _STOP_WORDS and not token.isdigit()
        )
        return [token for token, _count in counts.most_common(limit)]

    tokens = tokenize(text)
    counts = Counter()
    first_pos = {}
    for pos, token in enumerate(tokens):
        if len(token) >= 2 and token not in _ALL_STOP_WORDS and not token.isdigit():
            counts[token] += 1
            first_pos.setdefault(token, pos)

    norm_text = unicodedata.normalize("NFC", text).lower()
    bigram_counts = Counter()
    bigram_pos = {}
    cursor = len(tokens)
    for clause in _CLAUSE_SPLIT.split(norm_text):
        clause_tokens = tokenize(clause)
        for left, right in zip(clause_tokens, clause_tokens[1:]):
            cursor += 1
            if (left not in _ALL_STOP_WORDS and right not in _ALL_STOP_WORDS
                    and _is_vietnamese_syllable(left) and _is_vietnamese_syllable(right)):
                phrase = f"{left} {right}"
                bigram_counts[phrase] += 1
                bigram_pos.setdefault(phrase, cursor)

    candidates = []
    for token, count in counts.items():
        if "_" in token or any(ch.isdigit() for ch in token):
            priority = count * 2.5 + 1.5
        elif token.isascii():
            priority = count * 1.6 + 0.8
        else:
            priority = float(count)
        candidates.append((token, priority, count, first_pos[token]))
    for phrase, count in bigram_counts.items():
        if count >= 2:
            priority = count * 1.8 + 0.6
            candidates.append((phrase, priority, count, bigram_pos[phrase]))
    candidates.sort(key=lambda item: (-item[1], -item[2], item[3]))
    return [term for term, _priority, _count, _pos in candidates[:limit]]


def _add_edge(edges, source, target, relation, **metadata):
    key = (source, target, relation)
    edge = edges.setdefault(key, {"from": source, "to": target, "type": relation, "weight": 0})
    edge["weight"] += 1
    edge.update(metadata)


def _link_modalities(chunks, vectors, threshold=0.78, max_links=2, clean_concepts=False):
    """Nối đoạn tài liệu với các đoạn video có nghĩa gần giống, kèm bằng chứng (từ chung, điểm tương đồng)."""
    if vectors is None or len(vectors) != len(chunks):
        return []
    videos = [i for i, chunk in enumerate(chunks) if chunk.get("video_id")]
    documents = [i for i, chunk in enumerate(chunks) if chunk.get("document_id")]
    links = []
    for doc_i in documents:
        similarities = [(float(vectors[doc_i] @ vectors[video_i]), video_i) for video_i in videos]
        similarities.sort(reverse=True)
        accepted = 0
        doc_terms = set(keywords(chunks[doc_i]["text"], 32, clean=clean_concepts))
        for score, video_i in similarities:
            if score < threshold or accepted >= max_links:
                break
            video_terms = set(keywords(chunks[video_i]["text"], 32, clean=clean_concepts))
            shared = sorted(doc_terms & video_terms)
            # Cần vừa giống nghĩa vừa có từ chung; nếu hai nguồn diễn đạt khác chữ thì phải giống nghĩa hơn hẳn.
            if not shared and score < min(0.95, threshold + 0.1):
                continue
            links.append({
                "document_chunk": str(chunks[doc_i]["chunk_id"]),
                "video_chunk": str(chunks[video_i]["chunk_id"]),
                "score": round(score, 6),
                "shared_concepts": shared,
                "verified_by": "embedding_threshold_and_concept_overlap",
            })
            accepted += 1
    return links


def build_graph(chunks, max_keywords_per_segment=12, vectors=None,
                link_threshold=0.78, max_links=2, relation_extractor=None,
                clean_concepts=False):
    """Dựng nút cảnh/mục tài liệu, cạnh tới khái niệm, quan hệ có kiểu (nếu có) và liên kết giữa tài liệu với video."""
    nodes = {}
    edges = {}
    chunk_nodes = {}
    ordered_documents = defaultdict(list)
    deferred_co_occurs = []
    chunk_df = Counter()
    for chunk in chunks:
        source_types = chunk.get("source_types") or ["speech"]
        is_document = "doc" in source_types or chunk.get("source_type") == "doc"
        source_id = str(chunk["chunk_id"])
        source_node_id = f"source:{source_id}"
        scene_node_id = None
        chunk_nodes[source_id] = source_node_id
        nodes[source_node_id] = {
            "id": source_node_id,
            "kind": "document_section" if is_document else ("video_scene_segment" if chunk.get("scene_id") else "video_segment"),
            "chunk_id": source_id,
            "video_id": chunk.get("video_id"),
            "document_id": chunk.get("document_id"),
            "section": chunk.get("section"),
            "scene_id": chunk.get("scene_id"),
            "title": chunk.get("title"),
            "start": chunk.get("start"),
            "end": chunk.get("end"),
            "text": chunk["text"],
        }
        if chunk.get("scene_id"):
            scene_node_id = f"scene:{chunk['scene_id']}"
            nodes.setdefault(scene_node_id, {
                "id": scene_node_id, "kind": "video_scene", "video_id": chunk.get("video_id"),
                "scene_id": chunk["scene_id"], "start": chunk.get("scene_start", chunk.get("start")),
                "end": chunk.get("scene_end", chunk.get("end")),
            })
            _add_edge(edges, source_node_id, scene_node_id, "PART_OF_SCENE")
        if is_document:
            ordered_documents[str(chunk.get("document_id"))].append((int(chunk.get("section") or 0), source_node_id))
        terms = keywords(chunk["text"], max_keywords_per_segment, clean=clean_concepts)
        concept_ids = []
        for term in terms:
            concept_id = f"concept:{term}"
            nodes.setdefault(concept_id, {"id": concept_id, "kind": "concept", "label": term})
            concept_ids.append(concept_id)
            _add_edge(edges, concept_id, source_node_id, "MENTIONS", evidence_chunk_id=source_id)
            if scene_node_id:
                _add_edge(edges, concept_id, scene_node_id, "MENTIONS", evidence_chunk_id=source_id)
        if clean_concepts:
            for concept_id in set(concept_ids):
                chunk_df[concept_id] += 1
            deferred_co_occurs.append((source_id, concept_ids))
        else:
            for i, left in enumerate(concept_ids):
                for right in concept_ids[i + 1:]:
                    a, b = sorted((left, right))
                    _add_edge(edges, a, b, "CO_OCCURS", evidence_chunk_id=source_id)

        if relation_extractor:
            text_norm = re.sub(r"\s+", " ", chunk["text"]).casefold()
            for relation in relation_extractor(chunk) or []:
                head = str(relation.get("head", "")).strip()
                tail = str(relation.get("tail", "")).strip()
                label = str(relation.get("relation", "RELATED_TO")).strip().upper().replace(" ", "_")
                evidence = re.sub(r"\s+", " ", str(relation.get("evidence", ""))).strip()
                if (not head or not tail or label not in _RELATION_TYPES or not evidence or
                        re.sub(r"\s+", " ", evidence).casefold() not in text_norm):
                    continue
                head_norm, tail_norm = head.casefold(), tail.casefold()
                if head_norm not in text_norm or tail_norm not in text_norm:
                    continue
                if clean_concepts and (is_colloquial_term(head_norm) or is_colloquial_term(tail_norm)):
                    continue
                head_id, tail_id = f"concept:{head_norm}", f"concept:{tail_norm}"
                nodes.setdefault(head_id, {"id": head_id, "kind": "concept", "label": head})
                nodes.setdefault(tail_id, {"id": tail_id, "kind": "concept", "label": tail})
                _add_edge(edges, head_id, source_node_id, "MENTIONS")
                _add_edge(edges, tail_id, source_node_id, "MENTIONS")
                _add_edge(edges, head_id, tail_id, label, evidence=evidence,
                          evidence_chunk_id=source_id, verified=True)

    if clean_concepts:
        n_chunks = len(chunks)
        max_co_df = 0.35 * n_chunks
        for source_id, concept_ids in deferred_co_occurs:
            filtered = [
                cid for cid in concept_ids
                if not (n_chunks >= 10 and chunk_df[cid] > max_co_df)
            ][:8]
            for i, left in enumerate(filtered):
                for right in filtered[i + 1:]:
                    a, b = sorted((left, right))
                    _add_edge(edges, a, b, "CO_OCCURS", evidence_chunk_id=source_id)

    for doc_id, sections in ordered_documents.items():
        sections.sort()
        for (_, previous), (_, current) in zip(sections, sections[1:]):
            _add_edge(edges, previous, current, "NEXT_SECTION")

    for link in _link_modalities(chunks, vectors, threshold=link_threshold, max_links=max_links,
                                 clean_concepts=clean_concepts):
        doc_source = chunk_nodes[link["document_chunk"]]
        video_source = chunk_nodes[link["video_chunk"]]
        _add_edge(edges, doc_source, video_source, "VIDEO_DOCUMENT_MATCH",
                  score=link["score"], shared_concepts=link["shared_concepts"],
                  verified_by=link["verified_by"], verified=True)
    return {"version": 2, "nodes": list(nodes.values()), "edges": list(edges.values())}


def preserve_verified_relations(graph, old_graph, chunks, *, clean_concepts=False):
    """Giữ lại các cạnh quan hệ LLM ``verified=True`` hợp lệ từ đồ thị cũ cho những đoạn chưa trích mới.

    Chỉ áp dụng cho ``evidence_chunk_id`` chưa có cạnh ``verified`` mới trong ``graph`` (nhờ vậy nếu
    Ollama trích được vài đoạn đầu rồi lỗi giữa chừng thì các đoạn còn lại vẫn giữ được cạnh cũ hợp lệ).
    Chỉ giữ cạnh có ``evidence`` vẫn xuất hiện nguyên văn trong đoạn ``evidence_chunk_id`` mới và
    ``head``/``tail`` hợp lệ (bỏ từ khẩu ngữ khi ``clean_concepts=True``).
    """
    if not isinstance(old_graph, dict) or not isinstance(graph, dict):
        return graph
    covered_chunks = {
        str(edge.get("evidence_chunk_id"))
        for edge in graph.get("edges", [])
        if edge.get("verified") and edge.get("evidence") and edge.get("evidence_chunk_id")
    }
    old_verified = [
        edge for edge in old_graph.get("edges", [])
        if isinstance(edge, dict) and edge.get("verified") is True and edge.get("evidence")
    ]
    if not old_verified:
        return graph

    chunks_by_id = {str(chunk["chunk_id"]): chunk for chunk in chunks}
    old_nodes = {
        node["id"]: node for node in old_graph.get("nodes", [])
        if isinstance(node, dict) and "id" in node
    }
    nodes = {node["id"]: dict(node) for node in graph.get("nodes", [])}
    edges = {
        (edge["from"], edge["to"], edge["type"]): dict(edge)
        for edge in graph.get("edges", [])
    }
    preserved = 0
    for edge in old_verified:
        chunk_id = str(edge.get("evidence_chunk_id") or "")
        if not chunk_id or chunk_id in covered_chunks:
            continue
        source_node_id = f"source:{chunk_id}"
        chunk = chunks_by_id.get(chunk_id)
        if chunk is None or source_node_id not in nodes:
            continue
        label = str(edge.get("type") or "").strip().upper().replace(" ", "_")
        if label not in _RELATION_TYPES:
            continue
        evidence = re.sub(r"\s+", " ", str(edge.get("evidence") or "")).strip()
        text_norm = re.sub(r"\s+", " ", chunk["text"]).casefold()
        if not evidence or evidence.casefold() not in text_norm:
            continue
        head_id = str(edge.get("from") or "")
        tail_id = str(edge.get("to") or "")
        if not head_id.startswith("concept:") or not tail_id.startswith("concept:"):
            continue
        head = str(old_nodes.get(head_id, {}).get("label") or head_id.removeprefix("concept:")).strip()
        tail = str(old_nodes.get(tail_id, {}).get("label") or tail_id.removeprefix("concept:")).strip()
        head_norm, tail_norm = head.casefold(), tail.casefold()
        if (not head_norm or not tail_norm
                or head_id != f"concept:{head_norm}" or tail_id != f"concept:{tail_norm}"):
            continue
        if head_norm not in text_norm or tail_norm not in text_norm:
            continue
        if clean_concepts and (is_colloquial_term(head_norm) or is_colloquial_term(tail_norm)):
            continue
        nodes.setdefault(head_id, {"id": head_id, "kind": "concept", "label": head})
        nodes.setdefault(tail_id, {"id": tail_id, "kind": "concept", "label": tail})
        _add_edge(edges, head_id, source_node_id, "MENTIONS")
        _add_edge(edges, tail_id, source_node_id, "MENTIONS")
        _add_edge(edges, head_id, tail_id, label, evidence=evidence,
                  evidence_chunk_id=chunk_id, verified=True)
        preserved += 1

    if preserved:
        graph["nodes"] = list(nodes.values())
        graph["edges"] = list(edges.values())
    return graph


def search_graph(graph, chunks, question, top_k=5, expansion_weight=0.55, max_hops=3,
                semantic_terms=None, idf_weights=None, ppr=False, damping=0.5,
                seed_weight=0.05, clean_concepts=False, max_df_ratio=0.35):
    """Đi từ các khái niệm trong câu hỏi qua quan hệ có kiểu và liên kết giữa tài liệu với video.

    Kết quả có cùng dạng với bộ tìm kiếm vector/BM25, nên phần sinh câu trả lời và trích dẫn mốc
    thời gian giữ nguyên.

    Điểm của một đoạn = tổng trọng số các khái niệm trong câu hỏi mà đoạn đó chạm tới, chia cho
    tổng trọng số mọi khái niệm của câu hỏi. Trọng số khái niệm là IDF theo số đoạn nhắc tới nó
    (khái niệm hiếm nặng ký hơn); khái niệm chạm tới gián tiếp bị giảm theo expansion_weight mỗi bước.
    Nhờ vậy đoạn khớp nhiều khái niệm, hoặc khái niệm hiếm, đứng trước thay vì cùng điểm 1.0.

    Khi ``clean_concepts=True``, bỏ qua nút khái niệm có nhãn khẩu ngữ hoặc xuất hiện ở quá
    ``max_df_ratio * n_sources`` nguồn (khi ``n_sources >= 10``), áp dụng được ngay trên đồ thị cũ.
    """
    all_nodes = {node["id"]: node for node in graph.get("nodes", [])}
    n_sources = sum(1 for node in all_nodes.values() if node.get("kind") in _SOURCE_KINDS)
    mention_counts = Counter()
    for edge in graph.get("edges", []):
        left, right = edge.get("from"), edge.get("to")
        if (edge.get("type") == "MENTIONS" and left in all_nodes and right in all_nodes
                and all_nodes[right].get("kind") in _SOURCE_KINDS):
            mention_counts[left] += 1

    if clean_concepts:
        max_mentions = float(max_df_ratio) * n_sources
        nodes = {}
        for node_id, node in all_nodes.items():
            if node.get("kind") == "concept":
                label = str(node.get("label", "") or node_id.removeprefix("concept:"))
                if is_colloquial_term(label):
                    continue
                if n_sources >= 10 and mention_counts.get(node_id, 0) > max_mentions:
                    continue
            nodes[node_id] = node
    else:
        nodes = all_nodes

    query_terms = list(dict.fromkeys(keywords(question, limit=32, clean=clean_concepts)))
    query_tokens = set(tokenize(question))
    padded_question = f" {' '.join(tokenize(question))} "
    anchor_weights = {
        f"concept:{term}": 1.0 for term in query_terms if f"concept:{term}" in nodes
    }
    for node_id, node in nodes.items():
        if node.get("kind") != "concept" or node_id in anchor_weights:
            continue
        label_tokens = set(tokenize(node.get("label", "")))
        phrase = " ".join(tokenize(node.get("label", "")))
        # So khớp trọn từ: "chi" không được khớp bên trong "chia".
        if (phrase and f" {phrase} " in padded_question) or (len(label_tokens) > 1 and label_tokens <= query_tokens):
            anchor_weights[node_id] = 1.0
    for label, similarity in (semantic_terms or {}).items():
        concept_id = f"concept:{label}"
        if concept_id in nodes and concept_id not in anchor_weights:
            anchor_weights[concept_id] = max(0.0, min(1.0, float(similarity)))
    if not anchor_weights:
        return []

    adjacency = defaultdict(list)
    for edge in graph.get("edges", []):
        left, right = edge.get("from"), edge.get("to")
        if left in nodes and right in nodes:
            adjacency[left].append((right, edge))
            # Tìm qua đồ thị là đi tìm bằng chứng, nên duyệt quan hệ theo cả hai chiều; chiều gốc vẫn được giữ
            # trong đồ thị.
            adjacency[right].append((left, edge))

    def concept_idf(concept_id):
        """IDF của một khái niệm theo số nguồn nhắc tới nó: khái niệm càng hiếm càng nặng ký."""
        df = min(mention_counts.get(concept_id, 0), n_sources)
        return math.log(1 + (n_sources - df + 0.5) / (df + 0.5))

    term_weights = {
        anchor.removeprefix("concept:"): weight * concept_idf(anchor) for anchor, weight in anchor_weights.items()
    }
    total_weight = sum(term_weights.values()) or 1.0

    source_depth = {}
    matched_by_source = defaultdict(dict)
    queue = deque((anchor, anchor, 0) for anchor in anchor_weights)
    visited = {(anchor, anchor) for anchor in anchor_weights}
    while queue:
        current, anchor, depth = queue.popleft()
        if depth >= max_hops:
            continue
        for neighbor, edge in adjacency[current]:
            next_depth = depth + 1
            if edge.get("type") == "CO_OCCURS" and next_depth > 2:
                continue
            key = (neighbor, anchor)
            if key not in visited:
                visited.add(key)
                queue.append((neighbor, anchor, next_depth))
            if nodes.get(neighbor, {}).get("kind") in _SOURCE_KINDS:
                previous = source_depth.get(neighbor)
                if previous is None or next_depth < previous:
                    source_depth[neighbor] = next_depth
                term = anchor.removeprefix("concept:")
                matched_by_source[neighbor][term] = max(
                    matched_by_source[neighbor].get(term, 0.0), expansion_weight ** (next_depth - 1)
                )

    ppr_scores = {}
    if ppr and source_depth:
        personalization = {}
        anchor_mass = 1.0
        direct_sources = [node_id for node_id, depth in source_depth.items() if depth == 1]
        if direct_sources:
            anchor_mass = 1.0 - seed_weight
            for source_id in direct_sources:
                personalization[source_id] = seed_weight / len(direct_sources)
        anchor_total = sum(anchor_weights.values()) or 1.0
        for anchor, weight in anchor_weights.items():
            personalization[anchor] = personalization.get(anchor, 0.0) + anchor_mass * weight / anchor_total

        relevant_nodes = {node_id for node_id, _anchor in visited}
        neighbors = {node_id: set() for node_id in relevant_nodes}
        for node_id in relevant_nodes:
            neighbors[node_id].update(other for other, _edge in adjacency.get(node_id, []) if other in relevant_nodes)
        ranks = {node_id: personalization.get(node_id, 0.0) for node_id in relevant_nodes}
        for _ in range(40):
            updated = {node_id: (1.0 - damping) * personalization.get(node_id, 0.0) for node_id in relevant_nodes}
            dangling = 0.0
            for node_id, rank in ranks.items():
                linked = neighbors.get(node_id, set())
                if not linked:
                    dangling += rank
                    continue
                share = damping * rank / len(linked)
                for neighbor in linked:
                    updated[neighbor] += share
            if dangling:
                for node_id, value in personalization.items():
                    updated[node_id] += damping * dangling * value
            difference = sum(abs(updated.get(node_id, 0.0) - ranks.get(node_id, 0.0)) for node_id in relevant_nodes)
            ranks = updated
            if difference < 1e-9:
                break
        ppr_scores = ranks

    chunks_by_id = {
        str(chunk["chunk_id"]): (i, chunk) for i, chunk in enumerate(chunks)
    }
    ranked = []
    for source_node_id, depth in source_depth.items():
        source = nodes.get(source_node_id, {})
        item = chunks_by_id.get(str(source.get("chunk_id")))
        if item is not None:
            idx, chunk = item
            matched = matched_by_source[source_node_id]
            score = sum(decay * term_weights[term] for term, decay in matched.items()) / total_weight
            if idf_weights and matched:
                query_idfs = [idf_weights.get(node_id.removeprefix("concept:"), 0.0) for node_id in anchor_weights]
                mean_query_idf = sum(query_idfs) / len(query_idfs) if query_idfs else 0.0
                mean_match_idf = sum(idf_weights.get(term, 0.0) for term in matched) / len(matched)
                score *= 1.0 + min(1.0, mean_match_idf / mean_query_idf) if mean_query_idf else 1.0
            ranked.append((idx, chunk, score, int(depth == 1), matched))
    if ppr:
        ranked.sort(key=lambda row: (-ppr_scores.get(f"source:{row[1]['chunk_id']}", 0.0), -row[2], -row[3], row[0]))
    else:
        # Mốc thời gian của các video và mục tài liệu không so sánh được với nhau; hoà điểm thì giữ thứ tự
        # trong chỉ mục.
        ranked.sort(key=lambda row: (-row[2], -row[3], row[0]))
    return [
        {"idx": idx, "score": round(ppr_scores.get(f"source:{chunk['chunk_id']}", score) if ppr else score, 6), "chunk": chunk,
         "matched_concepts": sorted(concepts)}
        for idx, chunk, score, _direct, concepts in ranked[:top_k]
    ]
