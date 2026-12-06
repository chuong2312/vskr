"""So hai cách trả lời câu hỏi theo khoảng thời gian: ``sample`` (top_k đoạn rải đều) và ``map_reduce`` (tóm tắt từng phần).

Mỗi dòng của file câu hỏi (JSONL) có ``id``, ``video_id``, ``question`` và tuỳ chọn ``time_from``/``time_to`` (giây);
các trường khác (vd. ``reference_notes``) được chép sang kết quả để người chấm dùng. Với mỗi câu script chạy
``Service.ask`` hai lần, một lần mỗi chế độ ``retrieval.time_range_mode``, thứ tự hai chế độ xáo ngẫu nhiên
theo ``--seed`` (mặc định cố định) để thứ tự không thiên vị chế độ nào. Bộ đệm tóm tắt được xoá trước mỗi
lần chạy nên thời gian ``map_reduce`` đo là thời gian tóm tắt từ đầu.

Cần Ollama đang chạy và chỉ mục đã dựng; script chỉ đọc chỉ mục. Hỏi với quyền admin (thấy cả video riêng).

    python scripts/eval/eval_time_ranges.py --questions câu-hỏi.jsonl --out kết-quả.jsonl [--seed 0]

``--out`` đã tồn tại thì báo lỗi, không ghi đè. Mỗi dòng kết quả là một cặp (câu hỏi, chế độ): câu trả lời, nguồn
(``n``, ``start``, ``end``, ``text``, ``cited``), ``timing`` của Service, ``seconds`` đo ngoài, cùng ``model`` (model trả lời), ``map_model`` (model tóm tắt) và ``num_ctx``.
Mỗi dòng được ghi và flush ngay khi xong. Script không tự chấm; file này lộ chế độ nên KHÔNG đưa cho người chấm: dùng
``blind_time_ranges.py`` để xuất file chấm mù.
"""
import argparse
import json
import random
import sys
import time
from pathlib import Path

MODES = ("sample", "map_reduce")


def load_questions(path):
    """Đọc file câu hỏi JSONL, kiểm các trường bắt buộc; ném ``ValueError`` kèm số dòng nếu thiếu."""
    questions = []
    for number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        row = json.loads(line)
        missing = [key for key in ("id", "video_id", "question") if not row.get(key)]
        if missing:
            raise ValueError(f"{path}:{number}: thiếu {', '.join(missing)}")
        questions.append(row)
    ids = [q["id"] for q in questions]
    if len(ids) != len(set(ids)):
        raise ValueError(f"{path}: id câu hỏi bị trùng")
    return questions


def ask_once(service, question, mode):
    """Hỏi một câu với chế độ khoảng ``mode``; trả một dòng kết quả."""
    from vskr import time_range

    rcfg = service.cfg["retrieval"]
    rcfg["time_range_mode"] = mode
    service.summary_cache = time_range.SummaryCache(rcfg["time_summary_cache_size"])
    started = time.time()
    result = service.ask(question["question"], admin=True, time_video_id=question["video_id"],
                         time_from=question.get("time_from"), time_to=question.get("time_to"))
    return {
        **question, "mode": mode, "model": service.cfg["llm"]["model"], "map_model": rcfg["time_map_model"],
        "num_ctx": service.cfg["llm"]["num_ctx"],
        "answer": result["answer"], "found": result["found"], "time_window": result.get("time_window"),
        "sources": [{"n": s["n"], "start": s.get("start"), "end": s.get("end"), "text": s.get("text"),
                     "cited": s.get("cited")} for s in result["sources"]],
        "timing": result["timing"], "seconds": round(time.time() - started, 1),
    }


def run(service, questions, out_path, seed=0, log=print):
    """Chạy mọi câu ở cả hai chế độ, ghi từng dòng vào ``out_path`` ngay khi xong; ``FileExistsError`` nếu file đã có.

    Ghi và flush từng dòng nên lỗi giữa chừng (vd. Ollama sập) không làm mất các kết quả đã chạy.
    """
    out = Path(out_path)
    if out.exists():
        raise FileExistsError(f"{out} đã tồn tại, không ghi đè; chọn --out khác.")
    rng = random.Random(seed)
    original = service.cfg["retrieval"]["time_range_mode"]
    rows = []
    try:
        with out.open("x", encoding="utf-8") as f:
            for number, question in enumerate(questions, start=1):
                order = list(MODES)
                rng.shuffle(order)
                for mode in order:
                    log(f"[{number}/{len(questions)}] {question['id']} ({mode})")
                    row = ask_once(service, question, mode)
                    rows.append(row)
                    f.write(json.dumps(row, ensure_ascii=False) + "\n")
                    f.flush()
                    log(f"    {row['seconds']} s, {len(row['sources'])} nguồn, timing {row['timing']}")
    finally:
        service.cfg["retrieval"]["time_range_mode"] = original
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--questions", required=True, help="file JSONL câu hỏi")
    parser.add_argument("--out", required=True, help="file JSONL kết quả (không được tồn tại)")
    parser.add_argument("--seed", type=int, default=0, help="hạt giống xáo thứ tự hai chế độ")
    args = parser.parse_args(argv)
    if Path(args.out).exists():
        sys.exit(f"{args.out} đã tồn tại, không ghi đè; chọn --out khác.")
    questions = load_questions(args.questions)
    from vskr.config import load_config
    from vskr.service import Service

    service = Service(load_config())
    run(service, questions, args.out, seed=args.seed)
    print(f"Đã ghi {args.out}")


if __name__ == "__main__":
    main()
