"""Xuất file chấm mù từ kết quả của ``eval_time_ranges.py``: ẩn chế độ, xáo thứ tự hai câu trả lời thành A/B.

Với mỗi câu hỏi, hai câu trả lời (``sample`` và ``map_reduce``) được gán nhãn ``A``/``B`` theo thứ tự ngẫu nhiên có
hạt giống. File chấm mù chỉ có chữ câu trả lời (bỏ tiền tố "Tóm tắt tự động" nếu lọt vào; không có ``mode``,
``timing``, ``sources``), kèm câu hỏi, ``reference_notes`` và chữ gốc của các đoạn trong khoảng (đọc từ
``chunks.json`` của chỉ mục) để người chấm kiểm ý nào có thật. Bảng ánh xạ ``A/B -> chế độ`` ghi ra file khoá riêng.

    python scripts/eval/blind_time_ranges.py --results kết-quả.jsonl --questions câu-hỏi.jsonl \\
        --out chấm-mù.jsonl --key-out khoá.json [--seed 0]

Không ghi đè file nào: ``--out`` hoặc ``--key-out`` đã tồn tại thì báo lỗi. Chỉ đọc chỉ mục. Đọc được cả file kết
quả do bản cũ của ``eval_time_ranges.py`` ghi (một lần ở cuối, mỗi dòng một bản ghi JSON).
"""
import argparse
import json
import re
import random
import sys
from pathlib import Path

MODES = ("sample", "map_reduce")
SUMMARY_PREFIX = "Tóm tắt tự động"
# Số trích dẫn lộ chế độ (sample chỉ có [1]..[top_k], map-reduce có thể có [7], [12]) nên bị bỏ; người chấm không có
# danh sách nguồn nên cũng không chấm trích dẫn.
_CITATION = re.compile(r"\s*\[\s*(?:Nguồn\s*)?\d+(?:\s*[,;]\s*(?:Nguồn\s*)?\d+)*\s*\]", re.IGNORECASE)


def read_jsonl(path):
    """Đọc file JSONL, bỏ dòng trống."""
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def clean_answer(text):
    """Chỉ giữ chữ câu trả lời: bỏ tiền tố "Tóm tắt tự động" (kèm dấu hai chấm) nếu nằm đầu và bỏ số trích dẫn [n]."""
    text = str(text).strip()
    if text.startswith(SUMMARY_PREFIX):
        text = text[len(SUMMARY_PREFIX):].lstrip(" :：").lstrip()
    return _CITATION.sub("", text).strip()


def range_chunks(chunks, video_id, window):
    """Các đoạn của ``video_id`` giao khoảng ``window`` (``{"start", "end"}``), theo thứ tự thời gian; không có khoảng thì rỗng."""
    if not window:
        return []
    start, end = window["start"], window["end"]
    found = [c for c in chunks if c.get("video_id") == video_id and c["end"] > start and c["start"] < end]
    found.sort(key=lambda c: (c["start"], c.get("chunk_id", "")))
    return [{"start": c["start"], "end": c["end"], "text": c["text"]} for c in found]


def build(results, questions, chunks, seed=0):
    """Trả ``(rows, key)``: các dòng chấm mù và bảng khoá ``{id: {"A": mode, "B": mode}}``."""
    by_id = {q["id"]: q for q in questions}
    grouped = {}
    for row in results:
        grouped.setdefault(row["id"], {})[row["mode"]] = row
    rng = random.Random(seed)
    rows, key = [], {}
    for qid, modes in grouped.items():   # dict giữ thứ tự câu như trong file kết quả
        if set(modes) != set(MODES):
            raise ValueError(f"câu {qid} thiếu một trong hai chế độ: có {sorted(modes)}")
        question = by_id.get(qid)
        if question is None:
            raise ValueError(f"câu {qid} không có trong file câu hỏi")
        order = list(MODES)
        rng.shuffle(order)
        window = modes[order[0]].get("time_window") or modes[order[1]].get("time_window")
        rows.append({
            "id": qid, "question": question["question"], "reference_notes": question.get("reference_notes"),
            "time_window": window,
            "source_chunks": range_chunks(chunks, question["video_id"], window),
            "answers": {label: clean_answer(modes[mode]["answer"]) for label, mode in zip("AB", order)},
        })
        key[qid] = {label: mode for label, mode in zip("AB", order)}
    return rows, key


def write_new(path, text):
    """Ghi ``text`` vào file mới; ``FileExistsError`` nếu đã có."""
    with Path(path).open("x", encoding="utf-8") as f:
        f.write(text)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--results", required=True, help="file JSONL kết quả của eval_time_ranges.py")
    parser.add_argument("--questions", required=True, help="file JSONL câu hỏi (có reference_notes)")
    parser.add_argument("--out", required=True, help="file JSONL chấm mù (không được tồn tại)")
    parser.add_argument("--key-out", required=True, help="file JSON khoá A/B -> chế độ (không được tồn tại)")
    parser.add_argument("--seed", type=int, default=0, help="hạt giống xáo nhãn A/B")
    args = parser.parse_args(argv)
    for path in (args.out, args.key_out):
        if Path(path).exists():
            sys.exit(f"{path} đã tồn tại, không ghi đè; chọn tên khác.")
    from vskr.config import data_dir, load_config
    from vskr.util import read_json

    cfg = load_config()
    chunks = read_json(data_dir(cfg) / "index" / "chunks.json")
    rows, key = build(read_jsonl(args.results), read_jsonl(args.questions), chunks, seed=args.seed)
    write_new(args.out, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    write_new(args.key_out, json.dumps(key, ensure_ascii=False, indent=2) + "\n")
    print(f"Đã ghi {args.out} ({len(rows)} câu) và khoá {args.key_out}")


if __name__ == "__main__":
    main()
