r"""Đo độ chính xác của OCR so với chữ chép tay: tỉ lệ ký tự sai (CER) và phần sai chỉ do dấu tiếng Việt.

    python scripts/eval/eval_ocr_cer.py --truth data/eval/ocr/transcripts.json --mapping data/eval/ocr/mapping.json
    python scripts/eval/eval_ocr_cer.py --truth ... --mapping ... --pred ket-qua-ocr-khac.json --label senocr

Đáp án (``--truth``) là ``{ảnh: [dòng chép tay]}``; dòng có ``[?]`` (người chép không chắc) bị bỏ. Kết quả OCR
(``--pred``) cùng dạng ``{ảnh: [dòng OCR]}``. Không có ``--pred`` thì lấy kết quả EasyOCR đã có trong
``data/videos/<video>/slide_text.<method>.json`` theo ``--mapping`` (danh sách ``{image, video_id, state_id}``),
nên không phải chạy lại OCR.

Cách chấm (chuẩn hoá NFC, gộp khoảng trắng; dòng có ``[?]`` bị bỏ). Chữ OCR thừa (menu, thanh tiêu đề...)
không bị tính, vì người chép đã bỏ phần khung cố định. Ba thước đo:
- **CER nội dung** (thước đo chính): mỗi dòng đáp án so với đoạn giống nó nhất ở bất kỳ đâu trong chữ OCR
  của ảnh (khoảng cách tới đoạn con, Sellers 1980), nên không bị phạt khi OCR nối hai cột cùng hàng thành một
  dòng hay tách một dòng làm hai. CER = tổng khoảng cách / tổng số ký tự đáp án.
- **CER theo dòng**: ghép một-một mỗi dòng đáp án với một dòng OCR (cặp giống nhất trước, độ giống ``difflib``
  ít nhất ``MIN_MATCH``); dòng không ghép được tính sai hết. Số này gồm cả lỗi cắt dòng.
- **Tỉ lệ tìm thấy từ**: phần trăm từ của đáp án (không phân biệt hoa thường) có trong chữ OCR, đếm theo túi từ.
Mỗi thước đo tính thêm bản bỏ dấu ở cả hai bên (``đ`` thành ``d``); chênh lệch giữa hai bản là phần sai chỉ do
dấu. Báo cáo chung, theo từng video, và các dòng sai nhiều nhất để xem tận mắt.

Giới hạn đã biết: CER nội dung không ghép một-một, nên dòng đáp án lặp lại có thể cùng khớp một đoạn OCR, và dòng
rất ngắn (1–2 ký tự) gần như luôn khớp được ở đâu đó; nên đọc kèm CER theo dòng. Thước đo từ tách theo ``\w+``
nên ``C++`` và ``C#`` chỉ còn ``c``.

Kết quả in ra màn hình và ghi vào ``--out`` (mặc định ``data/eval/ocr/<label>.cer.json``).
"""
import argparse
import json
import re
import unicodedata
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path

UNSURE = "[?]"
MIN_MATCH = 0.3


def normalize(text):
    """NFC và gộp khoảng trắng."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", str(text))).strip()


def strip_diacritics(text):
    """Bỏ dấu tiếng Việt: tách dấu (NFD), bỏ dấu kết hợp, ``đ``/``Đ`` thành ``d``/``D``."""
    decomposed = unicodedata.normalize("NFD", text)
    base = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return unicodedata.normalize("NFC", base.replace("đ", "d").replace("Đ", "D"))


def levenshtein(a, b):
    """Số phép thêm, xoá, thay ký tự ít nhất để biến ``a`` thành ``b``."""
    if len(a) < len(b):
        a, b = b, a
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb)))
        previous = current
    return previous[-1]


def substring_distance(pattern, text):
    """Khoảng cách Levenshtein nhỏ nhất giữa ``pattern`` và một đoạn con bất kỳ của ``text`` (Sellers 1980)."""
    if not pattern:
        return 0
    previous = [0] * (len(text) + 1)  # bắt đầu ở vị trí nào của text cũng không tốn gì
    for i, cp in enumerate(pattern, 1):
        current = [i]
        for j, ct in enumerate(text, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (cp != ct)))
        previous = current
    return min(previous)


def _words(text):
    return re.findall(r"\w+", text.casefold())


def match_lines(truth, pred, min_ratio=MIN_MATCH):
    """Ghép một-một dòng đáp án với dòng OCR, cặp giống nhất trước; trả về ``[(dòng đáp án, dòng OCR hoặc None)]``."""
    pairs = sorted(((SequenceMatcher(None, t, p).ratio(), i, j)
                    for i, t in enumerate(truth) for j, p in enumerate(pred)), reverse=True)
    chosen, used = {}, set()
    for ratio, i, j in pairs:
        if ratio < min_ratio:
            break
        if i in chosen or j in used:
            continue
        chosen[i] = j
        used.add(j)
    return [(t, pred[chosen[i]] if i in chosen else None) for i, t in enumerate(truth)]


def score_image(truth_lines, pred_lines):
    """Số ký tự, số lỗi theo ba thước đo (có dấu và không dấu) và các cặp dòng của một ảnh."""
    truth = [normalize(t) for t in truth_lines if normalize(t) and UNSURE not in t]
    pred = [normalize(p) for p in pred_lines if normalize(p)]
    all_text = " ".join(pred)
    all_base = strip_diacritics(all_text)
    out = {"chars": 0, "errors": 0, "errors_base": 0, "line_errors": 0, "line_errors_base": 0,
           "lines": len(truth), "unmatched": 0, "words": 0, "words_found": 0, "words_found_base": 0, "pairs": []}
    for t, p in match_lines(truth, pred):
        content = substring_distance(t, all_text)
        content_base = substring_distance(strip_diacritics(t), all_base)
        line = levenshtein(t, p) if p is not None else len(t)
        out["chars"] += len(t)
        out["errors"] += content
        out["errors_base"] += content_base
        out["line_errors"] += line
        out["line_errors_base"] += levenshtein(strip_diacritics(t), strip_diacritics(p)) if p is not None else len(t)
        out["unmatched"] += p is None
        out["pairs"].append({"truth": t, "pred": p, "errors": content, "errors_base": content_base, "line_errors": line})
    for found_key, transform in (("words_found", lambda x: x), ("words_found_base", strip_diacritics)):
        bag = {}
        for word in _words(transform(all_text)):
            bag[word] = bag.get(word, 0) + 1
        for word in _words(transform(" ".join(truth))):
            if bag.get(word):
                bag[word] -= 1
                out[found_key] += 1
    out["words"] = len(_words(" ".join(truth)))
    return out


def summarize(scores):
    """Gộp điểm của nhiều ảnh theo ba thước đo; ``*_no_diacritics`` là bản bỏ dấu, ``diacritic_share`` là phần sai chỉ do dấu."""
    total = {key: sum(s[key] for s in scores) for key in
             ("chars", "errors", "errors_base", "line_errors", "line_errors_base", "lines", "unmatched", "words",
              "words_found", "words_found_base")}
    rate = lambda num, den: round(num / den, 4) if den else 0.0
    return {
        "images": len(scores), "lines": total["lines"], "unmatched_lines": total["unmatched"], "chars": total["chars"],
        "cer": rate(total["errors"], total["chars"]),
        "cer_no_diacritics": rate(total["errors_base"], total["chars"]),
        "diacritic_share": rate(total["errors"] - total["errors_base"], total["chars"]),
        "line_cer": rate(total["line_errors"], total["chars"]),
        "line_cer_no_diacritics": rate(total["line_errors_base"], total["chars"]),
        "words": total["words"],
        "word_recall": rate(total["words_found"], total["words"]),
        "word_recall_no_diacritics": rate(total["words_found_base"], total["words"]),
    }


def predictions_from_slide_text(mapping, data_root, method="diff", warn=print):
    """Kết quả EasyOCR đã có (``slide_text.<method>.json``) cho từng ảnh trong ``mapping``.

    Ảnh mà trạng thái không có trong file hoặc bị lỗi lúc OCR vẫn được chấm (OCR rỗng, sai hết) nhưng có cảnh báo,
    để không lẫn với trường hợp OCR thật sự không đọc được gì.
    """
    cache, out = {}, {}
    for item in mapping:
        video = item["video_id"]
        if video not in cache:
            path = Path(data_root) / "videos" / video / f"slide_text.{method}.json"
            if not path.is_file():
                raise SystemExit(f"Chưa có {path}; chạy trước: vskr slide_ocr --video {video} --method {method}, "
                                 f"hoặc dùng --pred")
            cache[video] = {row["id"]: row for row in json.loads(path.read_text(encoding="utf-8")).get("states", [])}
        row = cache[video].get(item["state_id"])
        if row is None or row.get("error"):
            reason = "không có trong" if row is None else f"bị lỗi ({row['error']}) trong"
            warn(f"[cảnh báo] {item['image']}: trạng thái {item['state_id']} {reason} slide_text.{method}.json của {video}")
        out[item["image"]] = [line.get("text", "") for line in (row or {}).get("lines", [])]
    return out


def evaluate(truth, pred, groups=None):
    """Chấm mọi ảnh có trong đáp án; ``groups`` là ``{ảnh: tên nhóm}`` để báo cáo theo nhóm (ví dụ theo video)."""
    per_image = {image: score_image(lines, pred.get(image, [])) for image, lines in sorted(truth.items())}
    by_group = {}
    for image, score in per_image.items():
        by_group.setdefault((groups or {}).get(image, "khác"), []).append(score)
    worst = sorted((dict(pair, image=image) for image, score in per_image.items() for pair in score["pairs"]
                    if pair["errors"]), key=lambda pair: pair["errors"], reverse=True)
    return {
        "overall": summarize(list(per_image.values())),
        "by_group": {name: summarize(scores) for name, scores in sorted(by_group.items())},
        "per_image": {image: {k: v for k, v in score.items() if k != "pairs"} for image, score in per_image.items()},
        "worst": worst,
    }


def format_report(label, result, worst=10):
    """Bản tóm tắt dễ đọc của kết quả ``evaluate``."""
    def row(name, s):
        return (f"{name:28} {s['images']:3} ảnh · {s['lines']:4} dòng · {s['chars']:6} ký tự · "
                f"CER nội dung {s['cer']:.3f} (không dấu {s['cer_no_diacritics']:.3f}, do dấu {s['diacritic_share']:.3f}) · "
                f"CER theo dòng {s['line_cer']:.3f} ({s['unmatched_lines']} dòng không ghép được) · "
                f"tìm thấy từ {s['word_recall']:.3f} (không dấu {s['word_recall_no_diacritics']:.3f})")
    lines = [f"OCR: {label}", row("Tất cả", result["overall"])]
    lines += [row(name, s) for name, s in result["by_group"].items()]
    if result["worst"][:worst]:
        lines.append(f"{min(worst, len(result['worst']))} dòng sai nhiều nhất (đáp án → OCR):")
        for pair in result["worst"][:worst]:
            lines.append(f"  [{pair['image']}] {pair['errors']} lỗi: {pair['truth']!r} → {pair['pred']!r}")
    return "\n".join(lines)


def main():
    """Đọc đáp án, kết quả OCR (hoặc EasyOCR đã có), in và ghi bản đo."""
    from vskr.config import data_dir, load_config

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--truth", required=True, type=Path, help="chữ chép tay: {ảnh: [dòng]}")
    ap.add_argument("--mapping", required=True, type=Path,
                    help="[{image, video_id, state_id}]: luôn dùng để chia nhóm theo video, và để lấy EasyOCR khi không có --pred")
    ap.add_argument("--pred", type=Path, help="kết quả OCR cần chấm: {ảnh: [dòng]} (mặc định: EasyOCR trong slide_text)")
    ap.add_argument("--method", default="diff", help="cách dò của slide_text khi không có --pred (mặc định diff)")
    ap.add_argument("--label", default="easyocr", help="tên OCR trong báo cáo và tên file kết quả")
    ap.add_argument("--out", type=Path, help="file kết quả (mặc định data/eval/ocr/<label>.cer.json)")
    args = ap.parse_args()

    cfg = load_config()
    truth = json.loads(args.truth.read_text(encoding="utf-8"))
    mapping = json.loads(args.mapping.read_text(encoding="utf-8"))
    pred = (json.loads(args.pred.read_text(encoding="utf-8")) if args.pred
            else predictions_from_slide_text(mapping, data_dir(cfg), args.method))
    groups = {item["image"]: item["video_id"] for item in mapping}
    result = evaluate(truth, pred, groups)
    print(format_report(args.label, result))
    out = args.out or data_dir(cfg) / "eval" / "ocr" / f"{args.label}.cer.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "label": args.label, "evaluated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "truth_file": str(args.truth), "pred_file": str(args.pred) if args.pred else f"slide_text.{args.method}.json",
        **result,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Đã ghi {out}")


if __name__ == "__main__":
    main()
