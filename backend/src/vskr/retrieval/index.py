"""Xây và nạp chỉ mục: chunks.json + vectors.npy (numpy, tích vô hướng trên vector đã chuẩn hóa)."""
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from .bm25 import BM25, tokenize
from .chunker import make_chunks, make_scene_chunks, make_slide_chunks
from . import embedding_cache
from .contextual import CACHE_FILE as CONTEXT_CACHE_FILE, ContextGenerator, retrieval_text
from ..config import data_dir, index_dir, video_dir, videos_dir
from .knowledge_graph import build_graph, preserve_verified_relations
from .screen_filter import load_screen_text
from ..util import read_json, write_json


def _read_scene_starts(path):
    """Đọc `scene_starts` từ một file JSON; file thiếu, hỏng hoặc sai định dạng thì trả về danh sách rỗng."""
    if not path.exists():
        return []
    try:
        data = read_json(path)
    except (OSError, ValueError):
        return []
    starts = data.get("scene_starts") if isinstance(data, dict) else None
    if not isinstance(starts, list):
        return []
    return [float(t) for t in starts if isinstance(t, (int, float)) and not isinstance(t, bool)]


def load_scene_starts(vdir, vid=""):
    """Lấy đầu cảnh của một video: ưu tiên `scenes.json`, nếu rỗng/hỏng/định dạng cũ thì dùng `frames.json`.

    Trả về danh sách rỗng khi không có nguồn nào dùng được (khi đó chia theo cửa sổ thời gian).
    """
    vdir = Path(vdir)
    scene_file = vdir / "scenes.json"
    starts = _read_scene_starts(scene_file)
    if starts:
        return starts
    starts = _read_scene_starts(vdir / "frames.json")
    if starts and scene_file.exists():
        print(f"[index] {vid}: scenes.json rỗng hoặc không dùng được; lấy {len(starts)} đầu cảnh từ frames.json")
    return starts


def _relation_extractor(cfg):
    kg_cfg = cfg.get("knowledge_graph", {})
    if not kg_cfg.get("extract_relations", False):
        return None
    from ..qa import call_ollama

    max_chunks = max(0, int(kg_cfg.get("max_relation_chunks", 100)))
    quotas = {"video": (max_chunks + 1) // 2, "document": max_chunks // 2}
    calls = {"video": 0, "document": 0}
    available = True

    def extract(chunk):
        """Nhờ Ollama trích các quan hệ được nêu rõ trong một đoạn (JSON); lỗi hoặc hết hạn mức thì trả về rỗng.

        Gọi lỗi một lần là tắt hẳn cho cả lượt dựng chỉ mục, để chỉ mục vẫn xong khi Ollama không chạy.
        """
        nonlocal available
        if not available:
            return []
        kind = "document" if chunk.get("document_id") else "video"
        if calls[kind] >= quotas[kind]:
            return []
        calls[kind] += 1
        prompt = (
            "Trích xuất tối đa 8 quan hệ tri thức được nêu rõ trong đoạn bài giảng. "
            "Chỉ trả JSON array, mỗi phần tử có head, relation, tail, evidence. "
            "relation dùng nhãn ngắn như DEPENDS_ON, PART_OF, CAUSES, USES, DEFINES. "
            "head, tail và evidence phải xuất hiện nguyên văn trong đoạn. Không suy diễn.\n\n"
            f"Đoạn: {chunk['text']}"
        )
        try:
            raw = call_ollama(cfg["llm"], [{"role": "user", "content": prompt}]).strip()
        except Exception as exc:
            available = False
            print(f"[graph] không gọi được mô hình trích quan hệ; tiếp tục dựng graph bằng khái niệm và nguồn: {exc}")
            return []
        start, end = raw.find("["), raw.rfind("]")
        if start < 0 or end < start:
            return []
        try:
            import json

            values = json.loads(raw[start:end + 1])
        except (ValueError, TypeError):
            return []
        return values if isinstance(values, list) else []

    return extract


@dataclass
class Index:
    """Chỉ mục đã nạp: các đoạn, ma trận vector, BM25, thông tin lúc dựng và đồ thị tri thức."""
    chunks: list
    vectors: np.ndarray
    bm25: BM25
    info: dict
    graph: dict


CHUNK_MODES = ("scene", "slide")
SLIDE_UNITS = ("group", "state")
# Khoá của mục ``chunk`` chỉ dùng khi chia theo slide (``mode: slide``).
SLIDE_CHUNK_KEYS = ("slide_method", "slide_unit", "slide_window_s")
# Khoá của mục ``chunk`` chỉ dùng khi thêm chữ Qwen chép từ màn hình code (``use_code_text: true``).
CODE_TEXT_KEYS = ("use_code_text", "code_text_method", "code_text_replaces_ocr")
# Khoá của mục ``chunk`` chỉ dùng khi sinh câu ngữ cảnh cho từng đoạn (``contextual: true``).
CONTEXTUAL_KEYS = ("contextual_model", "contextual_neighbor_chars", "contextual_chunk_chars", "contextual_max_tokens")


def slide_files(method):
    """Tên các file mà cách chia theo slide đọc: trạng thái (``vskr slides``), nhóm (``vskr slide_ocr``), loại màn hình (``vskr slide_classify``)."""
    return (f"slide_states.{method}.json", f"slide_groups.{method}.json", f"slide_kinds.{method}.json")


def chunk_signature(chunk_cfg):
    """Phần cấu hình chia đoạn quyết định kết quả, để so chỉ mục đã dựng với cấu hình hiện tại.

    Chỉ mục dựng trước khi có khoá ``mode`` được coi là ``scene``, trước khi có ``use_code_text`` thì coi là tắt.
    Khoá ``slide_*`` khi không chia theo slide, ``code_text_method`` khi không dùng chữ code và ``contextual*``
    khi không sinh câu ngữ cảnh không ảnh hưởng tới kết quả nên không được so.
    """
    signature = dict(chunk_cfg or {})
    if signature.get("mode", "scene") == "scene":
        signature.pop("mode", None)
        for key in SLIDE_CHUNK_KEYS:
            signature.pop(key, None)
    if not signature.get("use_code_text", False):
        for key in CODE_TEXT_KEYS:
            signature.pop(key, None)
    else:
        signature.setdefault("code_text_replaces_ocr", False)  # khoá vắng mặt (bản trước khi có khoá này) là tắt
    if not signature.get("contextual", False):
        signature.pop("contextual", None)  # chỉ mục dựng trước khi có Contextual Retrieval vẫn nạp được
        for key in CONTEXTUAL_KEYS:
            signature.pop(key, None)
    if isinstance(signature.get("screen_text_filter"), dict):
        screen_text_filter = dict(signature["screen_text_filter"])
        if not screen_text_filter.get("collapse_repeats", False):
            screen_text_filter.pop("collapse_repeats", None)
        signature["screen_text_filter"] = screen_text_filter
    return signature


def _screen_kinds(path, groups):
    """Loại màn hình theo id nhóm, từ ``slide_kinds.<method>.json``.

    Bỏ qua cả file nếu nó được tạo từ kết quả gộp khác (đã chạy lại ``vskr slide_ocr`` sau đó), và bỏ nhãn
    ``unknown``.
    """
    if not path.is_file():
        return {}
    payload = read_json(path)
    current = [[g["id"], g["rep_id"], g["frame_t"]] for g in groups]
    if (payload.get("source") or {}).get("groups") != current:
        print(f"[index] bỏ qua {path.name}: được tạo từ kết quả gộp cũ; chạy lại vskr slide_classify")
        return {}
    return {row["group_id"]: row["label"] for row in payload.get("groups", [])
            if row.get("label") not in (None, "unknown")}


def slide_units(vdir, method, unit):
    """Đơn vị slide của một video để chia đoạn; None nếu chưa có file hoặc chỉ có màn hình trống.

    ``unit="group"`` đọc nhóm trong ``slide_groups.<method>.json`` (sau ``vskr slide_ocr``), kèm loại màn
    hình nếu đã chạy ``vskr slide_classify``; ``unit="state"`` đọc trạng thái thô trong
    ``slide_states.<method>.json`` (sau ``vskr slides``).
    """
    states_name, groups_name, kinds_name = slide_files(method)
    path = vdir / (groups_name if unit == "group" else states_name)
    if not path.is_file():
        return None
    rows = read_json(path).get("groups" if unit == "group" else "states", [])
    units = [{"id": int(row["id"]), "start": float(row["start"]), "blank": bool(row.get("blank"))} for row in rows]
    if unit == "group":
        kinds = _screen_kinds(vdir / kinds_name, rows)
        for item in units:
            if item["id"] in kinds:
                item["screen_kind"] = kinds[item["id"]]
    return units if any(not item["blank"] for item in units) else None


def _screen_text(video_id, vdir, filter_options, log=True):
    """screen_text.json đã lọc chữ rác (menu, watermark, mã số sinh viên); file gốc không bị sửa."""
    kept, stats = load_screen_text(vdir, filter_options)
    if log and stats and stats["kept"] != stats["rows"]:
        print(f"[index] {video_id}: OCR giữ {stats['kept']}/{stats['rows']} dòng "
              f"(bỏ {stats['boilerplate']} dòng lặp ở mép màn hình, {stats['persistent']} dòng lặp ở giữa màn hình, "
              f"{stats['long_number']} dòng có dãy số dài)")
    return kept


def screen_sources(ch, vdir, video_id="", log=False):
    """Chữ trên màn hình mà chỉ mục dùng cho một video, theo mục ``chunk`` của models.yaml.

    Trả về dict: ``ocr`` (dòng EasyOCR đã lọc rác), ``captions`` (mô tả hình của VLM), ``code`` (chữ Qwen chép màn
    hình code khi ``use_code_text``) và ``code_file`` (file code_text có tồn tại không; ``None`` khi không dùng).
    Khi ``code_text_replaces_ocr`` thì bỏ dòng OCR nằm trong khoảng thời gian của nhóm code. Dựng chỉ mục và API xem
    nội dung video (``/api/videos/{id}/outline``) cùng gọi hàm này, nên tab "Chữ trên màn hình" khớp với chữ được tìm.
    """
    ocr, captions, code, code_file = [], [], [], None
    if ch.get("use_screen_text", True):
        ocr = _screen_text(video_id, vdir, ch.get("screen_text_filter") or {}, log=log)
        if (vdir / "captions.json").is_file():
            captions = read_json(vdir / "captions.json")
    if ch.get("use_code_text", False):
        from ..pipeline.code_text import code_text_path

        cfile = code_text_path(vdir, ch["code_text_method"])
        code_file = cfile.is_file()
        rows = [row for row in read_json(cfile).get("rows", []) if row.get("text")] if code_file else []
        code = [{"start": row["start"], "end": row["end"], "text": row["text"], "type": "code"} for row in rows]
        if log and not code_file:
            print(f"[index] {video_id}: chưa có {cfile.name}; không có chữ code từ Qwen")
        if ch.get("code_text_replaces_ocr"):
            # Màn hình code: bỏ dòng EasyOCR trong khoảng thời gian của nhóm code, dùng chữ Qwen chép thay. Qwen chỉ
            # chép ảnh đại diện (bước cuối, đầy đủ nhất) nên chữ chỉ có ở bước giữa rồi mất (ví dụ cuộn trang) sẽ mất.
            ocr = [r for r in ocr if not any(r["end"] > c["start"] and r["start"] < c["end"] for c in code)]
    return {"ocr": ocr, "captions": captions, "code": code, "code_file": code_file}


def list_video_ids(cfg):
    """Id của mọi video đã có ``meta.json``, theo thứ tự tên."""
    d = videos_dir(cfg)
    if not d.exists():
        return []
    return sorted(p.name for p in d.iterdir() if (p / "meta.json").exists())


def load_meta(cfg):
    """Metadata của mọi video: ``{video_id: meta}``."""
    return {vid: read_json(video_dir(cfg, vid) / "meta.json") for vid in list_video_ids(cfg)}


def build(cfg, embedder, progress=None, output_dir=None):
    """Dựng lại toàn bộ chỉ mục từ lời giảng, chữ OCR, mô tả VLM và tài liệu.

    Chia đoạn theo slide (``chunk.mode: slide``, video nào chưa có dữ liệu slide thì quay về cách dưới), theo
    cảnh (nếu có ``scenes.json``) hoặc cửa sổ trượt; lọc chữ rác OCR, nhúng vector, dựng đồ thị tri thức rồi
    ghi ``chunks.json``, ``vectors.npy``, ``knowledge_graph.json`` và ``index_info.json`` vào thư mục chỉ mục
    (hoặc ``output_dir``). ``index_info.json`` ghi cách chia của từng video (``chunking``).
    """
    ch = cfg["chunk"]
    mode = ch.get("mode", "scene")
    if mode not in CHUNK_MODES:
        raise ValueError(f"chunk.mode không hợp lệ: {mode!r} (chọn một trong {', '.join(CHUNK_MODES)})")
    if mode == "slide":
        from ..pipeline.slide_change import METHODS

        # Kiểm trước khi đọc video nào, để cấu hình sai không làm hỏng việc dựng chỉ mục giữa chừng.
        missing = [f"chunk.{key}" for key in SLIDE_CHUNK_KEYS if key not in ch]
        if missing:
            raise ValueError(f"chunk.mode: slide cần thêm {', '.join(missing)} trong models.yaml")
        if float(ch["slide_window_s"]) <= float(ch["overlap_s"]):
            raise ValueError("chunk.slide_window_s phải lớn hơn chunk.overlap_s")
        if ch["slide_method"] not in METHODS or ch["slide_unit"] not in SLIDE_UNITS:
            raise ValueError(f"chunk.slide_method phải là một trong {', '.join(METHODS)} và chunk.slide_unit "
                             f"một trong {', '.join(SLIDE_UNITS)}")
    use_code_text = bool(ch.get("use_code_text", False))
    if use_code_text:
        from ..pipeline.slide_change import METHODS

        if ch.get("code_text_method") not in METHODS:
            raise ValueError(f"chunk.code_text_method phải là một trong {', '.join(METHODS)} khi chunk.use_code_text: true")
    contextual = bool(ch.get("contextual", False))
    context_gen = None
    if contextual:
        # Dựng chỉ mục vào ``output_dir`` thì cache nằm cạnh nó, không đụng chỉ mục thật.
        cache_dir = Path(output_dir) if output_dir is not None else index_dir(cfg)
        live_cache = index_dir(cfg) / CONTEXT_CACHE_FILE
        context_gen = ContextGenerator(cfg, cache_dir / CONTEXT_CACHE_FILE,
                                       seed_path=live_cache if cache_dir != index_dir(cfg) else None)
    chunks = []
    chunking = {}
    code_rows = {}
    for vid in list_video_ids(cfg):
        vdir = video_dir(cfg, vid)
        video_meta = read_json(vdir / "meta.json")
        owner_id = video_meta.get("owner_id")
        project_id = video_meta.get("project_id")
        tp = vdir / "transcript.json"
        if not tp.exists():
            print(f"[index] bỏ qua {vid}: chưa có transcript.json")
            continue
        segs = read_json(tp)["segments"]
        screen = screen_sources(ch, vdir, vid, log=True)
        screen_rows, captions, code_extras = screen["ocr"], screen["captions"], screen["code"]
        if use_code_text:
            code_rows[vid] = len(code_extras)
        extras = screen_rows + captions + code_extras
        if not extras:
            extras = None
        screen_filter_cfg = ch.get("screen_text_filter") or {}
        collapse_repeats = bool(screen_filter_cfg.get("enabled", True) and screen_filter_cfg.get("collapse_repeats", False))
        how = None
        if mode == "slide":
            units = slide_units(vdir, ch["slide_method"], ch["slide_unit"])
            if units:
                video_chunks = make_slide_chunks(
                    vid, segs, units, ch["slide_window_s"], ch["overlap_s"], ch.get("min_chars", 20), extras,
                    unit=ch["slide_unit"], collapse_repeats=collapse_repeats,
                )
                how = "slide"
                print(f"[index] {vid}: chia theo {sum(1 for u in units if not u['blank'])} slide "
                      f"({ch['slide_unit']}, {ch['slide_method']}) → {len(video_chunks)} đoạn")
            else:
                needed = slide_files(ch["slide_method"])[1 if ch["slide_unit"] == "group" else 0]
                print(f"[index] {vid}: chưa có {needed}; chia theo cảnh như cũ")
        if how is None:
            scene_starts = load_scene_starts(vdir, vid)
            if scene_starts:
                video_chunks = make_scene_chunks(
                    vid, segs, scene_starts, ch["window_s"], ch["overlap_s"],
                    ch.get("min_chars", 20), extras, collapse_repeats=collapse_repeats,
                )
                how = "scene"
            else:
                video_chunks = make_chunks(
                    vid, segs, ch["window_s"], ch["overlap_s"], ch.get("min_chars", 20), extras,
                    collapse_repeats=collapse_repeats,
                )
                how = "window"
        chunking[vid] = how
        if context_gen is not None:
            context_gen.apply(video_chunks, video_meta.get("title"))
        for chunk in video_chunks:
            if owner_id:
                chunk["owner_id"] = owner_id
            if project_id:
                chunk["project_id"] = project_id
        chunks += video_chunks
    document_root = data_dir(cfg) / "documents"
    if document_root.exists():
        for section_file in sorted(document_root.glob("*/sections.json")):
            document_chunks = read_json(section_file).get("chunks", [])
            meta_path = section_file.parent / "meta.json"
            document_meta = read_json(meta_path) if meta_path.is_file() else {}
            owner_id = document_meta.get("owner_id")
            project_id = document_meta.get("project_id")
            for chunk in document_chunks:
                if owner_id:
                    chunk["owner_id"] = owner_id
                if project_id:
                    chunk["project_id"] = project_id
            chunks.extend(document_chunks)
    if not chunks:
        raise RuntimeError("Không có nội dung để lập chỉ mục. Hãy thêm video và chạy ASR, hoặc nhập tài liệu.")
    context_info = None
    if context_gen is not None:
        context_gen.save()
        document_count = sum(1 for c in chunks if c.get("document_id"))
        context_info = {**context_gen.stats, "model": context_gen.model, "skipped_document_chunks": document_count}
        print(f"[contextual] {context_info['with_context']} đoạn có ngữ cảnh "
              f"({context_info['from_cache']} từ cache), {context_info['without_context']} đoạn không có, "
              f"bỏ qua {document_count} đoạn tài liệu")
        if context_info["without_context"]:
            print(f"[contextual] CẢNH BÁO: {context_info['without_context']} đoạn video không có câu ngữ cảnh (Ollama tắt "
                  "hoặc lỗi?); tìm kiếm vẫn chạy nhưng kém hơn số đo. Chạy lại `vskr index` khi Ollama chạy để sinh nốt.")
    t0 = time.time()
    idir = Path(output_dir) if output_dir is not None else index_dir(cfg)
    idir.mkdir(parents=True, exist_ok=True)
    passages = [retrieval_text(c) for c in chunks]
    cache_stats = commit_cache = None
    if bool(cfg["embedding"].get("cache", False)):
        # Như cache ngữ cảnh: dựng vào ``output_dir`` thì mồi thêm từ cache của chỉ mục đang chạy.
        live_vectors = index_dir(cfg) / embedding_cache.CACHE_FILE
        vectors, cache_stats, commit_cache = embedding_cache.encode_with_cache(
            embedder, passages, cfg["embedding"], idir / embedding_cache.CACHE_FILE,
            seed_path=live_vectors if idir != index_dir(cfg) else None,
        )
    else:
        vectors = embedder.encode_passages(passages)
        stale = idir / embedding_cache.CACHE_FILE
        if stale.exists():
            # Cache tắt thì không ai cắt tỉa nó nữa: xoá để vector của video đã xoá không nằm lại trên đĩa.
            stale.unlink()
            print(f"[embed-cache] embedding.cache tắt: đã xoá {stale.name} cũ")
    if progress:
        progress("graph", "Đang dựng đồ thị khái niệm…")
    old_graph_path = idir / "knowledge_graph.json"
    old_graph = None
    if old_graph_path.is_file():
        try:
            old_graph = read_json(old_graph_path)
        except (OSError, ValueError):
            old_graph = None
    kg_cfg = cfg.get("knowledge_graph", {})
    clean_concepts = bool(kg_cfg.get("clean_concepts", False))
    graph = build_graph(
        chunks,
        vectors=vectors,
        link_threshold=float(kg_cfg.get("link_threshold", 0.78)),
        max_links=int(kg_cfg.get("max_links_per_section", 2)),
        relation_extractor=_relation_extractor(cfg),
        clean_concepts=clean_concepts,
    )
    preserve_relations = (
        bool(kg_cfg.get("preserve_relations", False))
        and bool(kg_cfg.get("extract_relations", True))
    )
    if old_graph is not None and preserve_relations:
        graph = preserve_verified_relations(graph, old_graph, chunks, clean_concepts=clean_concepts)
    np.save(idir / "vectors.npy", vectors)
    write_json(idir / "chunks.json", chunks)
    if commit_cache is not None:
        commit_cache()  # ghi sau vectors.npy và chunks.json: lỗi giữa chừng không để cache đi trước chỉ mục
    write_json(idir / "knowledge_graph.json", graph)
    info = {
        "version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "chunk_count": len(chunks),
        "n_chunks": len(chunks),
        "embedding": cfg["embedding"],
        "chunk": ch,
        "chunking": chunking,
        "code_text": code_rows,
        "embed_seconds": round(time.time() - t0, 1),
    }
    if context_info is not None:
        info["contextual"] = context_info
    info["embedding_cache"] = {"enabled": cache_stats is not None, **(cache_stats or {"hits": 0, "computed": len(chunks)})}
    write_json(idir / "index_info.json", info)
    cache_note = (f" (cache: {cache_stats['hits']} đoạn dùng lại, {cache_stats['computed']} đoạn nhúng mới)"
                  if cache_stats is not None else "")
    print(f"[index] {len(chunks)} chunk, nhúng trong {info['embed_seconds']}s{cache_note}")
    return info


def load(cfg):
    """Nạp chỉ mục từ đĩa (BM25 được dựng lại trong RAM); ném ``FileNotFoundError`` nếu chưa chạy ``vskr index``."""
    idir = index_dir(cfg)
    if not (idir / "chunks.json").exists():
        raise FileNotFoundError("Chưa có chỉ mục. Chạy: vskr index")
    chunks = read_json(idir / "chunks.json")
    vectors = np.load(idir / "vectors.npy")
    subtokens = bool((cfg.get("retrieval") or {}).get("bm25_subtokens", False))
    bm25 = BM25([tokenize(retrieval_text(c), subtokens=subtokens) for c in chunks])
    info = read_json(idir / "index_info.json")
    graph_path = idir / "knowledge_graph.json"
    graph = read_json(graph_path) if graph_path.exists() else {"version": 1, "nodes": [], "edges": []}
    return Index(chunks, vectors, bm25, info, graph)
