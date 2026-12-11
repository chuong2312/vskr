"""Chia lời giảng (ASR) thành đoạn: cửa sổ trượt, theo cảnh hoặc theo slide. Nguồn phụ (OCR, mô tả hình...) gắn theo thời gian."""
from .screen_filter import collapse_repeated_ngrams


def make_chunks(video_id, segments, window_s=50.0, overlap_s=10.0, min_chars=20, extras=None,
                collapse_repeats=False):
    """segments: [{start,end,text}], extras: [{start,end,text,type}] (tùy chọn).

    Trả về [{chunk_id, video_id, start, end, text, source_types}].
    Chunk gồm các đoạn ASR liên tiếp có tổng độ dài <= window_s (ít nhất 1 đoạn).
    Chunk kế tiếp bắt đầu ở đoạn đầu tiên có start >= start_chunk + (window - overlap).
    Khi ``collapse_repeats=True``, gộp cụm 1..8 từ bị lặp vòng liên tiếp trong chữ VLM/code_text
    (không sửa dòng OCR của slide).
    """
    if overlap_s >= window_s:
        raise ValueError("overlap_s phải nhỏ hơn window_s")
    segs = sorted((s for s in segments if s["text"].strip()), key=lambda s: s["start"])
    stride = window_s - overlap_s
    out = []
    i, n = 0, len(segs)
    while i < n:
        t0 = segs[i]["start"]
        j = i + 1
        while j < n and segs[j]["end"] - t0 <= window_s:
            j += 1
        group = segs[i:j]
        start, end = group[0]["start"], group[-1]["end"]
        text = " ".join(s["text"].strip() for s in group)
        types = ["speech"]
        if extras:
            seen = []
            for e in extras:
                t = e["text"].strip()
                if collapse_repeats and t and e.get("type") in ("code", "caption"):
                    t = collapse_repeated_ngrams(t)
                if t and e["end"] > start and e["start"] < end and t not in seen:
                    seen.append(t)
                    if e.get("type", "screen") not in types:
                        types.append(e.get("type", "screen"))
            if seen:
                text += "\n[Trên màn hình] " + " | ".join(seen)
        if len(text) >= min_chars:
            out.append(
                {
                    "chunk_id": f"{video_id}:{len(out):04d}",
                    "video_id": video_id,
                    "start": start,
                    "end": end,
                    "text": text,
                    "source_types": types,
                }
            )
        if j >= n:
            break
        k = i + 1
        while k < j and segs[k]["start"] < t0 + stride:
            k += 1
        i = k
    return out


def make_scene_chunks(video_id, segments, scene_starts, window_s=50.0, overlap_s=10.0,
                      min_chars=20, extras=None, collapse_repeats=False):
    """Chia lời giảng thành các đoạn có mốc thời gian, khớp với ranh giới cảnh đã dò được.

    Cảnh dài được chia tiếp bằng cửa sổ trượt như bình thường. Lời giảng không gần ranh giới cảnh nào
    được gom vào một cảnh dự phòng.
    """
    starts = sorted({max(0.0, float(t)) for t in scene_starts if float(t) >= 0})
    if not starts or starts[0] > 0:
        starts.insert(0, 0.0)
    clean = sorted((s for s in segments if s.get("text", "").strip()), key=lambda s: s["start"])
    if not clean:
        return []
    boundaries = starts + [float("inf")]
    out = []
    for scene_number, (start, end) in enumerate(zip(boundaries, boundaries[1:])):
        group = [s for s in clean if start <= float(s["start"]) < end]
        if not group:
            continue
        scene_chunks = make_chunks(
            video_id, group, window_s, overlap_s, min_chars, extras, collapse_repeats=collapse_repeats
        )
        for chunk in scene_chunks:
            chunk["chunk_id"] = f"{video_id}:scene:{len(out):04d}"
            chunk["scene_id"] = f"{video_id}:scene:{scene_number:04d}"
            chunk["scene_start"] = start
            chunk["scene_end"] = end if end != float("inf") else chunk["end"]
            chunk["source_types"] = list(dict.fromkeys(chunk.get("source_types", []) + ["scene"]))
            out.append(chunk)
    return out


def _speech_chars(segments):
    return len(" ".join(s["text"].strip() for s in segments))


def make_slide_chunks(video_id, segments, slides, window_s=50.0, overlap_s=10.0, min_chars=20, extras=None,
                      unit="group", collapse_repeats=False):
    """Chia lời giảng theo slide: mỗi slide không trống là một khoảng từ đầu slide tới đầu slide kế tiếp.

    ``slides`` là danh sách ``{id, start, blank, screen_kind?}``: nhóm trong ``slide_groups.<method>.json``
    (``unit="group"``) hoặc trạng thái trong ``slide_states.<method>.json`` (``unit="state"``). Quy tắc:

    - Màn hình trống không tạo ranh giới nên thuộc slide đứng trước; lời giảng trước slide đầu tiên thuộc
      slide đầu tiên.
    - Câu nói vắt qua lúc đổi slide thuộc slide mà nó bắt đầu (như ``make_scene_chunks``).
    - Slide có quá ít lời (ngắn hơn ``min_chars``) được gộp vào slide có lời đứng trước, slide đầu thì gộp vào
      slide sau, để lời giảng không bị bỏ khỏi chỉ mục như khi ``make_chunks`` bỏ đoạn quá ngắn.
    - Slide dài hơn ``window_s`` được cắt tiếp bằng cửa sổ trượt (``make_chunks``).

    Mỗi đoạn mang ``slide_id`` (``<video>:<unit>:<id>``), ``slide_start``, ``slide_end``, ``screen_kind`` nếu
    có, và ``scene_*`` cùng giá trị để đồ thị tri thức vẫn có nút cảnh. Không có slide nào không trống thì
    trả về danh sách rỗng; nơi gọi tự quay về cách chia khác.
    """
    kept = sorted((s for s in slides if not s.get("blank")), key=lambda s: float(s["start"]))
    clean = sorted((s for s in segments if s.get("text", "").strip()), key=lambda s: s["start"])
    if not kept or not clean:
        return []
    boundaries = [0.0] + [float(s["start"]) for s in kept[1:]] + [float("inf")]
    spans = []
    for slide, start, end in zip(kept, boundaries, boundaries[1:]):
        group = [s for s in clean if start <= float(s["start"]) < end]
        if group:
            spans.append({"slide": slide, "start": start, "end": end, "segments": group})
    merged = []
    for span in spans:
        if merged and _speech_chars(span["segments"]) < min_chars:
            merged[-1]["segments"].extend(span["segments"])
            merged[-1]["end"] = span["end"]
        else:
            merged.append(span)
    if len(merged) > 1 and _speech_chars(merged[0]["segments"]) < min_chars:
        first = merged.pop(0)
        merged[0]["segments"][:0] = first["segments"]
        merged[0]["start"] = first["start"]
    out = []
    for span in merged:
        slide = span["slide"]
        slide_id = f"{video_id}:{unit}:{int(slide['id']):04d}"
        # Slide cuối kéo tới hết video: lấy mốc hết lời giảng thay cho vô cực (JSON không ghi được vô cực).
        end = span["end"] if span["end"] != float("inf") else max(float(s["end"]) for s in span["segments"])
        for chunk in make_chunks(video_id, span["segments"], window_s, overlap_s, min_chars, extras,
                                 collapse_repeats=collapse_repeats):
            chunk.update({
                "chunk_id": f"{video_id}:slide:{len(out):04d}",
                "slide_id": slide_id, "slide_start": span["start"], "slide_end": end,
                "scene_id": slide_id, "scene_start": span["start"], "scene_end": end,
                "source_types": list(dict.fromkeys(chunk.get("source_types", []) + ["slide"])),
            })
            if slide.get("screen_kind"):
                chunk["screen_kind"] = slide["screen_kind"]
            out.append(chunk)
    return out
