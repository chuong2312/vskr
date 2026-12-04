"""Chép nguyên văn chữ trên màn hình code và terminal bằng Qwen2.5-VL, chỉ cho nhóm slide có nhãn tương ứng.

Đo ngày 2026-12-05 trên 25 ảnh (``scripts/eval/eval_ocr_cer.py``): trên màn hình code SSMS, EasyOCR sai 54% ký tự,
còn Qwen2.5-VL-3B chép nguyên văn chỉ sai 4,5%. Đổi lại, Qwen chậm hơn khoảng 19 lần và đôi khi lặp vô hạn. Vì vậy
bước này chỉ chạy cho nhóm mà ``vskr slide_classify`` gắn nhãn trong ``code_text.labels`` (mặc định code, terminal),
và có chặn lặp (DECISIONS 2026-12-05).

Đầu vào:
- ``slide_groups.<method>.json``;
- ``slide_kinds.<method>.json``, chỉ dùng khi được tạo từ đúng các nhóm hiện có;
- ``slide_text.<method>.json``, để lấy đường dẫn ảnh đại diện đã cắt sẵn.

Đầu ra: ``code_text.<method>.json`` gồm ``rows``, mỗi phần tử là ``{start, end, text, type: "code", group_id, rep_id,
label, lines}``. ``vskr index`` gắn các dòng này vào đoạn theo thời gian khi ``chunk.use_code_text: true``.

Chặn lặp: trong lúc sinh, dừng khi ``REPEAT_STOP`` dòng cuối giống hệt nhau; sau đó chỉ giữ tối đa
``code_text.max_repeat`` dòng giống nhau liên tiếp. Giới hạn đã biết (review 2026-12-05):
- màn hình thật có từ ``REPEAT_STOP`` dòng giống nhau liên tiếp (ví dụ ``GO``, bảng nhiều dòng ``NULL``) sẽ bị dừng
  sớm, phần còn lại của ảnh không được chép;
- vòng lặp dòng rất dài (6 dòng không vừa khoảng 400 token cuối) hoặc lặp xen kẽ (ABAB) không bị bắt, nên chạy tới
  hết ``max_new_tokens``;
- thụt đầu dòng của code bị bỏ, vì chỉ dùng để tìm kiếm. Yêu cầu viết bằng tiếng Anh như bước ``vlm``; model và cách nạp
lấy từ mục ``vlm``. Bước chạy trong venv của mục ``code_text`` (mặc định ``.venv-vlm``) qua ``pipeline.steps.run_step``.
Đây là bước thử nghiệm: ingest tự chạy khi ``code_text.ingest: true``, hoặc chạy tay bằng ``vskr code_text --video <id> [--method diff]``.
"""
import time

from ..config import video_dir
from ..util import read_json, write_json

PROMPT = (
    "Transcribe all the text visible in this screenshot exactly as written, line by line from top to bottom. "
    "Keep Vietnamese diacritics, letter case, punctuation and code symbols exactly as shown. "
    "Do not translate, summarize, explain or correct anything. Output only the text, one screen line per line."
)
# Tăng khi đổi yêu cầu gửi model hoặc cách làm sạch, để kết quả cũ bị chép lại.
PROMPT_VERSION = 1
# Dừng sinh khi chừng này dòng cuối giống hệt nhau (model đang lặp vô hạn).
REPEAT_STOP = 6
# Khoá của mục ``vlm`` ảnh hưởng tới câu trả lời.
VLM_KEYS = ("model", "load_in_4bit")


def code_text_path(vdir, method):
    """File kết quả của một cách dò: ``code_text.<method>.json``."""
    return vdir / f"code_text.{method}.json"


def answer_lines(answer):
    """Tách câu trả lời thành các dòng chữ, bỏ dòng trống và dấu rào code Markdown."""
    return [line.strip() for line in str(answer or "").splitlines() if line.strip() and not line.strip().startswith("```")]


def collapse_repeats(lines, max_repeat):
    """Giữ tối đa ``max_repeat`` dòng giống nhau liên tiếp (bỏ phần model lặp vô hạn)."""
    out, run = [], 0
    for line in lines:
        run = run + 1 if out and line == out[-1] else 1
        if run <= max_repeat:
            out.append(line)
    return out


def is_looping(text, repeat=REPEAT_STOP):
    """``repeat`` dòng hoàn chỉnh cuối cùng của ``text`` có giống hệt nhau không (bỏ dòng cuối đang viết dở)."""
    lines = text.split("\n")
    complete = [line.strip() for line in lines[:-1] if line.strip()]
    tail = complete[-repeat:]
    return len(tail) == repeat and len(set(tail)) == 1


def _stopping(processor):
    """Điều kiện dừng cho ``generate``: cứ 16 token kiểm một lần xem phần cuối có đang lặp không."""
    import torch
    from transformers import StoppingCriteria, StoppingCriteriaList

    class RepeatStop(StoppingCriteria):
        def __init__(self):
            self.calls = 0

        def __call__(self, input_ids, scores, **kwargs):
            self.calls += 1
            flag = False
            if self.calls % 16 == 0:
                # Khoảng 400 token cuối là đủ thấy 6 dòng lặp; token ảnh và token đặc biệt bị bỏ khi giải mã.
                tail = processor.batch_decode(input_ids[:, -400:], skip_special_tokens=True)[0]
                flag = is_looping(tail)
            return torch.full((input_ids.shape[0],), flag, dtype=torch.bool, device=input_ids.device)

    return StoppingCriteriaList([RepeatStop()])


def _transcribe(loaded, image_path, max_pixels, max_new_tokens):
    from PIL import Image

    from .vlm import _caption, fit_pixels

    torch, processor, model = loaded
    with Image.open(image_path) as raw:
        image = fit_pixels(raw.convert("RGB"), max_pixels)
    return _caption(torch, processor, model, image, PROMPT, max_new_tokens, stopping_criteria=_stopping(processor))


def source_signature(targets, vcfg, ccfg):
    """Dấu nhận biết đầu vào; kết quả cũ chỉ được dùng lại khi dấu này trùng và lần trước không có lỗi."""
    return {
        "prompt_version": PROMPT_VERSION,
        "vlm": {key: vcfg.get(key) for key in VLM_KEYS},
        "labels": sorted(ccfg["labels"]),
        "max_new_tokens": int(ccfg["max_new_tokens"]),
        "max_pixels": int(ccfg["max_pixels"]),
        "max_repeat": int(ccfg["max_repeat"]),
        "targets": [[g["id"], g["rep_id"], g["frame_t"]] for g in targets],
    }


def run(cfg, video_ids=None, force=False):
    """Chép chữ cho các nhóm code/terminal của từng video; ghi ``code_text.<method>.json``.

    Video thiếu kết quả của ``vskr slide_ocr`` hoặc ``vskr slide_classify``, hoặc có ``slide_kinds`` cũ hơn kết quả gộp,
    bị bỏ qua kèm lời nhắc. Model chỉ được nạp khi có nhóm cần chép; nạp lỗi thì dừng cả bước. Một ảnh lỗi chỉ ghi
    ``error`` cho nhóm đó, và kết quả có lỗi được chép lại ở lần chạy sau.
    """
    from .slide_change import METHODS
    from .slide_classify import kinds_path
    from .slide_ocr import groups_path, text_path

    method = cfg["slide_change"]["method"]
    if method not in METHODS:
        raise ValueError(f"slide_change.method không hợp lệ: {method!r} (chọn một trong {', '.join(METHODS)})")
    vcfg = cfg.get("vlm", {})
    ccfg = cfg["code_text"]
    labels = set(ccfg["labels"])
    max_pixels, max_new_tokens, max_repeat = int(ccfg["max_pixels"]), int(ccfg["max_new_tokens"]), int(ccfg["max_repeat"])
    loaded = None
    results = []
    for video_id in video_ids or []:
        vdir = video_dir(cfg, video_id)
        gfile, tfile, kfile = groups_path(vdir, method), text_path(vdir, method), kinds_path(vdir, method)
        if not (gfile.is_file() and tfile.is_file()):
            print(f"[code_text] bỏ qua {video_id}: chưa có {gfile.name}; chạy trước: vskr slide_ocr --video {video_id} --method {method}")
            continue
        if not kfile.is_file():
            print(f"[code_text] bỏ qua {video_id}: chưa có {kfile.name}; chạy trước: vskr slide_classify --video {video_id} --method {method}")
            continue
        groups = read_json(gfile).get("groups", [])
        kinds = read_json(kfile)
        if (kinds.get("source") or {}).get("groups") != [[g["id"], g["rep_id"], g["frame_t"]] for g in groups]:
            print(f"[code_text] bỏ qua {video_id}: {kfile.name} được tạo từ kết quả gộp cũ; chạy lại: "
                  f"vskr slide_classify --video {video_id} --method {method}")
            continue
        label_of = {row["group_id"]: row["label"] for row in kinds.get("groups", [])}
        targets = [g for g in groups if not g.get("blank") and label_of.get(g["id"]) in labels]
        unknown = sum(1 for g in groups if label_of.get(g["id"]) == "unknown")
        if unknown:
            print(f"[code_text] {video_id}: {unknown} nhóm có nhãn unknown (slide_classify không chắc), không chép")
        signature = source_signature(targets, vcfg, ccfg)
        out = code_text_path(vdir, method)
        cached = read_json(out) if out.is_file() and not force else None
        if cached and cached.get("source") == signature and not cached.get("error_count"):
            print(f"[code_text] dùng lại {out.name} của {video_id} (cùng đầu vào; --force để chép lại)")
            continue
        texts = {row["id"]: row for row in read_json(tfile).get("states", [])}
        print(f"[code_text] {video_id}: chép {len(targets)}/{len(groups)} nhóm có nhãn {', '.join(sorted(labels))}", flush=True)
        started = time.time()
        rows = []
        for n, group in enumerate(targets, start=1):
            row = {"group_id": group["id"], "rep_id": group["rep_id"], "start": group["start"], "end": group["end"],
                   "label": label_of[group["id"]], "type": "code"}
            text_row = texts.get(group["rep_id"])
            if text_row is None or text_row.get("error") or not text_row.get("path"):
                row.update(lines=[], text="", error="không có ảnh đại diện (slide_ocr chưa cắt hoặc bị lỗi)")
            else:
                if loaded is None:
                    # Nạp model ngoài try: lỗi nạp (ví dụ hết VRAM) dừng cả bước, không ghi kết quả rỗng.
                    from .vlm import _load

                    loaded = _load(cfg, vcfg)
                try:
                    begun = time.time()
                    raw = answer_lines(_transcribe(loaded, vdir / text_row["path"], max_pixels, max_new_tokens))
                    lines = collapse_repeats(raw, max_repeat)
                    row.update(lines=lines, text=" ".join(lines), dropped_repeats=len(raw) - len(lines),
                               seconds=round(time.time() - begun, 1))
                except Exception as exc:  # một ảnh lỗi không được làm mất cả video đã chép
                    row.update(lines=[], text="", error=f"{type(exc).__name__}: {exc}"[:300])
            if row.get("error"):
                print(f"[code_text] {video_id}: lỗi ở nhóm {group['id']} ({row['error']}); bỏ qua", flush=True)
            rows.append(row)
            if n % 10 == 0 or n == len(targets):
                print(f"[code_text] {video_id}: {n}/{len(targets)} nhóm ({time.time() - started:.0f}s)", flush=True)
        payload = {"video_id": video_id, "method": method, "source": signature, "seconds": round(time.time() - started, 1),
                   "error_count": sum(1 for r in rows if r.get("error")),
                   "dropped_repeats": sum(r.get("dropped_repeats", 0) for r in rows), "rows": rows}
        write_json(out, payload)
        print(f"[code_text] {video_id}: {len(rows)} nhóm, {sum(len(r['lines']) for r in rows)} dòng, bỏ "
              f"{payload['dropped_repeats']} dòng lặp ({payload['seconds']}s)")
        results.append(payload)
    if loaded is not None:
        torch = loaded[0]
        del loaded
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    return results
