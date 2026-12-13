"""Đo kết quả chia chương (``vskr chapters``) so với mốc chương do chủ dự án đánh dấu.

    python scripts/eval/eval_chapters.py
    python scripts/eval/eval_chapters.py --stems chapters,chapters.texttiling --tolerance 30 --tolerance 60

Mốc vàng: ``data/eval/chapters-gold.jsonl``, mỗi dòng ``{"video_id": ..., "chapters": [{"start": giây, "title": ...}]}``
(file mẫu giả: ``scripts/eval/chapters-gold.example.jsonl``; ``data/`` không được git theo dõi). Kết quả cần đo:
``data/videos/<id>/<stem>.json`` cho mỗi ``--stems`` (mặc định ``chapters``; so các cách thì ghi bằng
``vskr chapters --out-stem chapters.<tên>``).

Độ đo:
- Precision / Recall / F1 của mốc ranh giới (bỏ mốc 0 vì chương đầu luôn bắt đầu ở 0), mỗi mốc vàng khớp tối đa một
  mốc dự đoán nếu lệch không quá dung sai. Cách này như Chapter-Llama và VidChapters-7M (F1 ở dung sai 3 và 5 giây
  cho video ngắn vài phút đến vài chục phút). Bài giảng dài cả giờ mà ranh giới thật mơ hồ (giảng viên chuyển ý trong
  vài chục giây) nên mặc định dùng dung sai lớn hơn, 30 và 60 giây; đổi bằng ``--tolerance``. Số "micro" gộp mọi
  video, số "macro" là trung bình F1 từng video.
- Pk (Beeferman, Berger, Lafferty 1999) và WindowDiff (Pevzner, Hearst 2002): sai số phân đoạn, thấp hơn là tốt;
  lấy mẫu mỗi giây, cửa sổ k bằng một nửa độ dài chương vàng trung bình.

Ghi ``data/eval/chapters-eval.json`` và in bảng.
"""
import argparse
import json
from pathlib import Path
from datetime import datetime, timezone

from vskr.config import data_dir, load_config, video_dir


FIRST_CHAPTER_MAX_S = 30.0


def boundaries(chapters):
    """Mốc ranh giới (giây) của một danh sách chương: bỏ mốc trong ``FIRST_CHAPTER_MAX_S`` giây đầu (chương mở đầu
    video, kể cả khi người đánh dấu ghi giây 5 thay vì 0), vì đó không phải chỗ chuyển chủ đề. Chương đầu bắt đầu muộn
    hơn (người đánh dấu bỏ qua phần mở đầu) vẫn được tính là một ranh giới."""
    return sorted({float(c["start"]) for c in chapters if float(c["start"]) > FIRST_CHAPTER_MAX_S})


def match_count(gold, pred, tol):
    """Số cặp khớp một-một (lệch ``<= tol`` giây) giữa hai danh sách mốc đã sắp xếp; tham lam từ đầu là tối ưu trên trục số."""
    i = j = hits = 0
    while i < len(gold) and j < len(pred):
        if abs(gold[i] - pred[j]) <= tol:
            hits += 1
            i += 1
            j += 1
        elif gold[i] < pred[j]:
            i += 1
        else:
            j += 1
    return hits


def prf(hits, n_pred, n_gold):
    p = hits / n_pred if n_pred else 0.0
    r = hits / n_gold if n_gold else 0.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return {"precision": round(p, 4), "recall": round(r, 4), "f1": round(f, 4), "hits": hits,
            "pred": n_pred, "gold": n_gold}


def _labels(bounds, duration):
    """Nhãn chương cho từng giây ``0..duration-1``."""
    out, idx = [], 0
    for sec in range(int(duration)):
        while idx < len(bounds) and sec >= bounds[idx]:
            idx += 1
        out.append(idx)
    return out


def pk_windowdiff(gold_bounds, pred_bounds, duration, k=None):
    """Trả ``(Pk, WindowDiff, k)``; ``k`` mặc định là nửa độ dài chương vàng trung bình (tối thiểu 1 giây)."""
    duration = int(duration)
    if k is None:
        k = max(1, int(round(duration / (len(gold_bounds) + 1) / 2)))
    if duration <= k:
        return 0.0, 0.0, k
    ref, hyp = _labels(gold_bounds, duration), _labels(pred_bounds, duration)
    n = duration - k
    pk = sum((ref[i] == ref[i + k]) != (hyp[i] == hyp[i + k]) for i in range(n)) / n
    wd = sum((ref[i + k] - ref[i]) != (hyp[i + k] - hyp[i]) for i in range(n)) / n
    return round(pk, 4), round(wd, 4), k


def evaluate(gold_rows, load_pred, tolerances):
    """``gold_rows``: danh sách dòng vàng; ``load_pred(video_id)``: file kết quả (dict) hoặc ``None``. Trả dict kết quả."""
    per_video, totals = {}, {t: [0, 0, 0] for t in tolerances}
    for row in gold_rows:
        pred = load_pred(row["video_id"])
        if pred is None:
            per_video[row["video_id"]] = {"missing": True}
            continue
        g, p = boundaries(row["chapters"]), boundaries(pred["chapters"])
        duration = float(pred.get("duration") or max(c["end"] for c in pred["chapters"]))
        entry = {}
        for t in tolerances:
            hits = match_count(g, p, t)
            entry[f"tol{t:g}"] = prf(hits, len(p), len(g))
            totals[t][0] += hits
            totals[t][1] += len(p)
            totals[t][2] += len(g)
        entry["pk"], entry["windowdiff"], entry["k"] = pk_windowdiff(g, p, duration)
        per_video[row["video_id"]] = entry
    done = [v for v in per_video.values() if not v.get("missing")]
    summary = {}
    for t in tolerances:
        micro = prf(*totals[t])
        micro["macro_f1"] = round(sum(v[f"tol{t:g}"]["f1"] for v in done) / len(done), 4) if done else 0.0
        summary[f"tol{t:g}"] = micro
    if done:
        summary["pk"] = round(sum(v["pk"] for v in done) / len(done), 4)
        summary["windowdiff"] = round(sum(v["windowdiff"] for v in done) / len(done), 4)
    return {"videos": per_video, "summary": summary, "n_videos": len(done)}


def read_gold(path):
    rows = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        row = json.loads(line)
        if not isinstance(row.get("video_id"), str) or not isinstance(row.get("chapters"), list) or not row["chapters"]:
            raise ValueError(f"{path}:{n}: cần video_id và chapters không rỗng.")
        rows.append(row)
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--gold", help="file mốc vàng (mặc định data/eval/chapters-gold.jsonl)")
    ap.add_argument("--stems", default="chapters", help="tên file kết quả cần đo, cách nhau bằng dấu phẩy")
    ap.add_argument("--tolerance", action="append", type=float, help="dung sai giây, lặp lại được (mặc định 30 và 60)")
    ap.add_argument("--video", action="append", help="chỉ đo các video này")
    args = ap.parse_args()
    cfg = load_config()
    gold_path = Path(args.gold) if args.gold else data_dir(cfg) / "eval" / "chapters-gold.jsonl"
    rows = [r for r in read_gold(gold_path) if not args.video or r["video_id"] in args.video]
    tolerances = args.tolerance or [30.0, 60.0]
    report = {"created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "gold": str(gold_path),
              "tolerances": tolerances, "stems": {}}
    for stem in [s.strip() for s in args.stems.split(",") if s.strip()]:
        def load_pred(video_id, stem=stem):
            f = video_dir(cfg, video_id) / f"{stem}.json"
            return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else None
        res = evaluate(rows, load_pred, tolerances)
        report["stems"][stem] = res
        print(f"\n== {stem}: {res['n_videos']}/{len(rows)} video có kết quả ==")
        for key, v in res["summary"].items():
            if key.startswith("tol"):
                print(f"  ±{key[3:]} giây: P {v['precision']:.2f}  R {v['recall']:.2f}  F1 {v['f1']:.2f}"
                      f"  (macro F1 {v['macro_f1']:.2f}; {v['hits']}/{v['pred']} dự đoán, {v['gold']} vàng)")
        if "pk" in res["summary"]:
            print(f"  Pk {res['summary']['pk']:.3f}  WindowDiff {res['summary']['windowdiff']:.3f} (thấp hơn là tốt)")
        for vid, v in res["videos"].items():
            if v.get("missing"):
                print(f"  {vid}: chưa có {stem}.json")
    out = data_dir(cfg) / "eval" / "chapters-eval.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nĐã ghi {out}")


if __name__ == "__main__":
    main()
