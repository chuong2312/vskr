"""Đọc chữ trên ảnh bằng Qwen2.5-VL theo lối chép nguyên văn, để so với EasyOCR bằng ``eval_ocr_cer.py``.

Chạy trong ``.venv-vlm`` (cần torch bản CUDA), ví dụ:

    PYTHONPATH=backend/src .venv-vlm/bin/python scripts/eval/vlm_ocr.py --images data/eval/ocr/images --out data/eval/ocr/qwen.pred.json
    python scripts/eval/eval_ocr_cer.py --truth data/eval/ocr/transcripts.agent.json --mapping data/eval/ocr/mapping.json \\
        --pred data/eval/ocr/qwen.pred.json --label qwen

Model và cách nạp (``model``, ``load_in_4bit``) lấy từ mục ``vlm`` trong models.yaml. Yêu cầu viết bằng tiếng Anh
như bước ``vlm``. Ảnh được giữ gần cỡ gốc (``--max-pixels``, mặc định 1280×720) vì chữ code nhỏ. Thử nghiệm: model
có thể bịa chữ dù đã tắt lấy mẫu; phép đo CER sẽ cho thấy điều đó. Kết quả ghi ``{ảnh: [dòng]}``.
"""
import argparse
import json
import time
from pathlib import Path

PROMPT = (
    "Transcribe all the text visible in this screenshot exactly as written, line by line from top to bottom. "
    "Keep Vietnamese diacritics, letter case, punctuation and code symbols exactly as shown. "
    "Do not translate, summarize, explain or correct anything. Output only the text, one screen line per line."
)


def answer_lines(answer):
    """Tách câu trả lời của model thành các dòng chữ, bỏ dòng trống và dấu rào code Markdown."""
    return [line.strip() for line in str(answer or "").splitlines() if line.strip() and not line.strip().startswith("```")]


def transcribe(images, loaded, max_pixels, max_new_tokens, log=print):
    """Chép chữ cho từng ảnh; ``loaded`` là (torch, processor, model) từ ``vlm._load``."""
    from PIL import Image

    from vskr.pipeline.vlm import _caption, fit_pixels

    torch, processor, model = loaded
    out = {}
    for n, path in enumerate(images, start=1):
        started = time.time()
        with Image.open(path) as raw:
            image = fit_pixels(raw.convert("RGB"), max_pixels)
        out[path.name] = answer_lines(_caption(torch, processor, model, image, PROMPT, max_new_tokens))
        log(f"[vlm_ocr] {n}/{len(images)} {path.name}: {len(out[path.name])} dòng ({time.time() - started:.0f}s)")
    return out


def main():
    """Nạp model một lần, chép chữ mọi ảnh ``*.jpg``/``*.png`` trong thư mục rồi ghi kết quả."""
    from vskr.config import load_config
    from vskr.pipeline.vlm import _load

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--images", required=True, type=Path, help="thư mục ảnh")
    ap.add_argument("--out", required=True, type=Path, help="file kết quả {ảnh: [dòng]}")
    ap.add_argument("--max-pixels", type=int, default=1280 * 720, help="thu nhỏ ảnh lớn hơn mức này (mặc định 1280×720)")
    ap.add_argument("--max-new-tokens", type=int, default=1024, help="số token tối đa cho mỗi ảnh (mặc định 1024)")
    args = ap.parse_args()

    images = sorted(p for p in args.images.iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png"))
    if not images:
        ap.error(f"không có ảnh trong {args.images}")
    cfg = load_config()
    loaded = _load(cfg, cfg.get("vlm", {}))
    result = transcribe(images, loaded, args.max_pixels, args.max_new_tokens)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Đã ghi {args.out} ({len(result)} ảnh)")


if __name__ == "__main__":
    main()
