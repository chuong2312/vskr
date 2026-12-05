"""Phân loại ảnh đại diện của từng nhóm slide là slide, code, terminal hay khác, bằng Qwen2.5-VL.

Đầu vào là ``slide_groups.<method>.json`` và ``slide_text.<method>.json`` do ``vskr slide_ocr`` ghi; ảnh
đã được cắt sẵn trong ``slide_frames/<method>/``. Mỗi nhóm hỏi model một lần trên ảnh của trạng thái
đại diện (bước cuối, đầy đủ nhất), kèm một đoạn chữ OCR của ảnh đó. Kết quả ghi ``slide_kinds.<method>.json``.

Cách làm là hỏi VLM không cần huấn luyện (zero-shot), do chủ dự án chọn (DECISIONS 2026-12-04). Chưa thấy
bài công bố nào phân loại đúng ba loại slide/code/terminal theo cách này, nên chỉ tin được sau khi đo bằng
nhãn của ta (``scripts/eval/eval_slide_states.py``). Yêu cầu viết bằng tiếng Anh vì model 3B hay từ chối
với yêu cầu tiếng Việt (xem ``vlm.build_prompt``).

Model và cách nạp (``model``, ``load_in_4bit``, ``max_pixels``) lấy từ mục ``vlm`` trong models.yaml. Bước
chạy trong venv của mục ``slide_classify`` (mặc định ``.venv-vlm``) qua ``pipeline.steps.run_step``. Thử
nghiệm: ingest tự chạy khi ``code_text.ingest: true``, hoặc chạy tay bằng ``vskr slide_classify --video <id> [--method diff --method knn]``.
"""
import re
import time

from ..config import video_dir
from ..util import read_json, write_json

LABELS = ("slide", "code", "terminal", "other")
UNKNOWN = "unknown"
# Tăng khi đổi yêu cầu gửi model, để kết quả cũ bị hỏi lại.
PROMPT_VERSION = 1
# Khoá của mục ``vlm`` ảnh hưởng tới câu trả lời của model.
VLM_KEYS = ("model", "load_in_4bit", "max_pixels")

# Nhận cả số nhiều ("Slides") vì model đôi khi trả lời như vậy.
_LABEL_WORD = re.compile(r"\b(" + "|".join(LABELS) + r")s?\b")


def kinds_path(vdir, method):
    """File kết quả phân loại của một cách dò: ``slide_kinds.<method>.json``."""
    return vdir / f"slide_kinds.{method}.json"


def build_prompt(ocr_text=""):
    """Yêu cầu gửi model: chọn đúng một trong bốn nhãn, trả lời một từ; kèm chữ OCR để tham khảo."""
    prompt = (
        "This is a frame from a lecture video. What does the screen mainly show? Choose exactly one:\n"
        "slide - a presentation slide (title, bullet points, figures, tables)\n"
        "code - a code editor or IDE showing source code\n"
        "terminal - a command line, console or shell with commands and their output\n"
        "other - anything else (a person or webcam, a web page, a desktop, a blank screen)\n"
        "Answer with one word: slide, code, terminal or other."
    )
    ocr_text = " ".join((ocr_text or "").split())
    if ocr_text:
        prompt += f"\nText read from the frame (for reference only): {ocr_text}"
    return prompt


def parse_label(answer):
    """Nhãn trong câu trả lời của model (từ đầu tiên khớp một nhãn), hoặc ``unknown`` nếu không có."""
    found = _LABEL_WORD.search(str(answer or "").casefold())
    return found.group(1) if found else UNKNOWN


def ocr_text_of(text_row, limit):
    """Chữ OCR của một trạng thái, nối theo thứ tự dòng, cắt còn ``limit`` ký tự."""
    lines = (text_row or {}).get("lines", [])
    joined = " ".join(str(line.get("text", "")) for line in lines if isinstance(line, dict))
    return " ".join(joined.split())[:limit]


def source_signature(groups_payload, text_payload, vcfg, ccfg):
    """Dấu nhận biết đầu vào; kết quả cũ chỉ được dùng lại khi dấu này trùng.

    Gồm ảnh đại diện của các nhóm, dấu của kết quả OCR (chữ được đưa vào yêu cầu), model và cách hỏi.
    """
    return {
        "prompt_version": PROMPT_VERSION,
        "ocr_chars": int(ccfg["ocr_chars"]),
        "max_new_tokens": int(ccfg["max_new_tokens"]),
        "vlm": {key: vcfg.get(key) for key in VLM_KEYS},
        "text_source": text_payload.get("source"),
        "groups": [[g["id"], g["rep_id"], g["frame_t"]] for g in groups_payload.get("groups", [])],
    }


def _ask_model(loaded, image_path, prompt, max_pixels, max_new_tokens):
    from PIL import Image

    from .vlm import _caption, fit_pixels

    torch, processor, model = loaded
    with Image.open(image_path) as raw:
        image = fit_pixels(raw.convert("RGB"), max_pixels)
    return _caption(torch, processor, model, image, prompt, max_new_tokens)


def run(cfg, video_ids=None, force=False):
    """Phân loại các nhóm slide của từng video; ghi ``slide_kinds.<method>.json``.

    Video chưa có kết quả của ``vskr slide_ocr`` bị bỏ qua kèm lời nhắc. Nhóm màn hình trống không hỏi
    model mà ghi ``other``. Model chỉ được nạp khi có nhóm cần hỏi; nạp lỗi thì dừng cả bước. Một ảnh lỗi chỉ
    ghi ``error`` cho nhóm đó, và kết quả có lỗi không được dùng lại ở lần chạy sau (hỏi lại cả video).
    """
    from .slide_change import METHODS
    from .slide_ocr import groups_path, text_path

    method = cfg["slide_change"]["method"]
    if method not in METHODS:
        raise ValueError(f"slide_change.method không hợp lệ: {method!r} (chọn một trong {', '.join(METHODS)})")
    vcfg = cfg.get("vlm", {})
    ccfg = cfg["slide_classify"]
    max_pixels = int(vcfg["max_pixels"])
    max_new_tokens = int(ccfg["max_new_tokens"])
    ocr_chars = int(ccfg["ocr_chars"])
    loaded = None
    results = []
    for video_id in video_ids or []:
        vdir = video_dir(cfg, video_id)
        gfile, tfile = groups_path(vdir, method), text_path(vdir, method)
        if not gfile.is_file() or not tfile.is_file():
            print(f"[slide_classify] bỏ qua {video_id}: chưa có {gfile.name}; chạy trước: "
                  f"vskr slide_ocr --video {video_id} --method {method}")
            continue
        groups_payload, text_payload = read_json(gfile), read_json(tfile)
        signature = source_signature(groups_payload, text_payload, vcfg, ccfg)
        out = kinds_path(vdir, method)
        cached = read_json(out) if out.is_file() and not force else None
        if cached and cached.get("source") == signature and not cached.get("error_count"):
            print(f"[slide_classify] dùng lại {out.name} của {video_id} (cùng đầu vào; --force để hỏi lại)")
            continue
        texts = {row["id"]: row for row in text_payload.get("states", [])}
        started = time.time()
        rows = []
        groups = groups_payload.get("groups", [])
        for n, group in enumerate(groups, start=1):
            row = {"group_id": group["id"], "rep_id": group["rep_id"], "frame_t": group["frame_t"]}
            text_row = texts.get(group["rep_id"])
            if group.get("blank") or text_row is None:
                row.update(label="other", answer=None, blank=True)  # màn hình trống: không có ảnh để hỏi
            elif text_row.get("error"):
                row.update(path=text_row.get("path"), label=UNKNOWN, answer=None,
                           error=f"không có ảnh vì slide_ocr lỗi: {text_row['error']}"[:300])
            else:
                row["path"] = text_row.get("path")
                if loaded is None:
                    # Nạp model ngoài try: lỗi nạp (ví dụ hết VRAM) dừng cả bước, không ghi kết quả toàn unknown.
                    from .vlm import _load

                    loaded = _load(cfg, vcfg)
                try:
                    answer = _ask_model(loaded, vdir / text_row["path"],
                                        build_prompt(ocr_text_of(text_row, ocr_chars)), max_pixels, max_new_tokens)
                    row.update(label=parse_label(answer), answer=answer)
                except Exception as exc:  # một ảnh lỗi không được làm mất cả video đã hỏi
                    row.update(label=UNKNOWN, answer=None, error=f"{type(exc).__name__}: {exc}"[:300])
            if row.get("error"):
                print(f"[slide_classify] {video_id}: lỗi ở nhóm {group['id']} ({row['error']}); bỏ qua", flush=True)
            rows.append(row)
            if n % 25 == 0 or n == len(groups):
                print(f"[slide_classify] {video_id}: {n}/{len(groups)} nhóm ({time.time() - started:.0f}s)", flush=True)
        counts = {label: sum(1 for r in rows if r["label"] == label) for label in (*LABELS, UNKNOWN)}
        payload = {"video_id": video_id, "method": method, "source": signature,
                   "seconds": round(time.time() - started, 1), "counts": counts,
                   "error_count": sum(1 for r in rows if r.get("error")), "groups": rows}
        write_json(out, payload)
        summary = ", ".join(f"{label} {n}" for label, n in counts.items() if n)
        print(f"[slide_classify] {video_id}: {len(rows)} nhóm ({summary}) ({payload['seconds']}s)")
        results.append(payload)
    if loaded is not None:
        torch = loaded[0]
        del loaded
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    return results
