"""Đo bộ nhận diện câu tổng quan đầy đủ (luật, cổng cosine, LLM phân loại) trên một file câu hỏi có nhãn.

Mỗi dòng JSONL có ``question``, ``category`` (``overview`` là câu tổng quan thật, nhãn khác như ``control`` là câu cụ thể;
thiếu thì lấy từ ``label``: ``overview`` giữ nguyên, ``specific`` và mọi nhãn khác là câu cụ thể)
và tuỳ chọn ``scope`` (``video`` hoặc ``library``; mặc định ``video``) cùng ``id``. Script gọi ``Service._check_overview``
cho từng câu, đúng đường mà ``Service.ask`` dùng khi ``retrieval.overview_route`` bật (không gọi bước trả lời, không đọc
video), rồi in recall của câu tổng quan và tỉ lệ báo nhầm của câu còn lại theo nhãn và phạm vi, kèm số câu theo
``route_check`` và thời gian kiểm trung bình. Câu có phạm vi ``library`` vẫn qua đúng đường kiểm như câu một video.

Cần embedder thật (nạp từ ``cache/huggingface``) và Ollama đang chạy để lớp LLM phân loại; Ollama tắt thì các câu qua cổng cosine
ra ``llm_error`` (coi như không phải tổng quan). Script chỉ đọc chỉ mục. Không bật cờ trong models.yaml.

    python scripts/eval/eval_overview_route.py câu-hỏi.jsonl [--out kết-quả.jsonl]

``--out`` đã tồn tại thì báo lỗi, không ghi đè.
"""
import argparse
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path


def load_rows(path):
    """Đọc file câu hỏi; ném ``ValueError`` kèm số dòng nếu thiếu ``question``."""
    rows = []
    for number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        row = json.loads(line)
        if not row.get("question"):
            raise ValueError(f"{path}:{number}: thiếu question")
        row.setdefault("scope", "video")
        if "category" not in row:  # file dùng trường label (overview/specific): overview giữ nguyên, nhãn khác là câu cụ thể
            row["category"] = "overview" if row.get("label") == "overview" else "control"
        rows.append(row)
    return rows


def summarize(results):
    """Từ danh sách ``{category, scope, detected, route_check}`` tính số liệu theo (nhãn, phạm vi)."""
    groups = defaultdict(lambda: [0, 0])  # (category, scope) -> [số câu, số câu bị nhận là tổng quan]
    for row in results:
        key = (row["category"], row["scope"])
        groups[key][0] += 1
        groups[key][1] += bool(row["detected"])
    return {key: tuple(value) for key, value in groups.items()}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("questions")
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    out_path = Path(args.out) if args.out else None
    if out_path is not None and out_path.exists():
        sys.exit(f"{out_path} đã tồn tại, không ghi đè.")
    rows = load_rows(args.questions)

    from vskr.config import load_config
    from vskr.service import Service

    cfg = load_config()
    service = Service(cfg)
    results = []
    for row in rows:
        started = time.time()
        detected, label = service._check_overview(row["question"], None, 10)
        results.append({**row, "detected": detected, "route_check": label, "check_s": round(time.time() - started, 3)})
    if out_path is not None:
        out_path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in results), encoding="utf-8")

    for (category, scope), (total, hits) in sorted(summarize(results).items()):
        name = "recall" if category == "overview" else "báo nhầm"
        print(f"{category:10s} {scope:8s} n={total:3d}  {name}: {hits}/{total} = {hits / total:.1%}")
    print("route_check:", dict(Counter(r["route_check"] for r in results)))
    llm_times = [r["check_s"] for r in results if r["route_check"].startswith("llm_")]
    if llm_times:
        print(f"thời gian kiểm có LLM: trung bình {sum(llm_times) / len(llm_times):.2f} giây ({len(llm_times)} câu)")
    for r in results:
        if (r["category"] == "overview") != r["detected"]:
            print(f"  sai [{r['category']}/{r['scope']}/{r['route_check']}] {r.get('id', '')} {r['question']}")


if __name__ == "__main__":
    main()
