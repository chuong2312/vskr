"""Đo bộ dò trạng thái slide so với nhãn gán tay: Precision, Recall, F1 và danh sách dò thừa, dò thiếu.

    python scripts/eval/eval_slide_states.py --video user-4a6f11cb6615
    python scripts/eval/eval_slide_states.py --video <id> --method knn
    python scripts/eval/eval_slide_states.py --video <id> --labels /mnt/c/Users/<tên>/Downloads/<id>.json

Đọc ``data/videos/<id>/slide_states.<method>.json`` (do ``vskr slides`` ghi; mặc định đo mọi cách dò đã có
file, rồi in bảng so sánh) và file nhãn từ trang gán nhãn (mặc định ``data/eval/slides/<id>.json``). Chỉ tính trong đoạn (start, end] của file nhãn: nhãn đặt đúng ở
giây ``start`` là ảnh đầu tiên của đoạn, không phải một lần đổi, nên bị bỏ qua. Một lần dò
khớp một nhãn nếu lệch không quá ``--tolerance`` giây, và mỗi nhãn khớp tối đa một lần dò. Mặc định cho
lệch 3 giây vì nhãn lấy từ ảnh cứ 2 giây một ảnh còn bộ dò lấy 1 mẫu mỗi giây. Trạng thái màn hình trống
(chuyển cảnh đen hoặc trắng) mặc định không tính là một lần đổi; thêm ``--count-blank`` để tính.

Nếu file nhãn có ``kinds`` (slide mới / thêm nội dung), bản đo thêm Recall theo từng loại nhãn và tỉ lệ
lần dò khớp có cùng loại. Trạng thái "quay lại slide cũ" (``duplicate_of``) vẫn tính là một lần đổi; bản đo
ghi riêng số lần như vậy.

Nếu đã chạy ``vskr slide_ocr`` (có ``slide_groups.<method>.json``), bản đo thêm dòng "sau gộp OCR": đầu mỗi
nhóm slide so với các nhãn loại "slide mới" (nhãn "thêm nội dung" phải nằm trong nhóm, không phải đầu
nhóm). Phần này cần mọi nhãn đã có loại.

Nếu đã chạy ``vskr slide_classify`` (có ``slide_kinds.<method>.json``) và có file nhãn loại màn hình (mặc định
``data/eval/slides/<id>.screen.json``, tạo bằng ``scripts/eval/label_screen_kinds.py``), bản đo thêm phần
phân loại: loại đúng của mỗi nhóm là loại của mốc nhãn gần nhất ở trước hoặc đúng ``frame_t`` của ảnh đại
diện. Chỉ chấm nhóm có ảnh nằm trong đoạn [start, end] của file nhãn và sau mốc đầu tiên; nhóm màn hình trống
không hỏi model nên không chấm. In accuracy, macro-F1 (trung bình F1 của các loại có trong nhãn), P/R/F1
từng loại và bảng nhầm lẫn, cạnh mốc tối thiểu "đoán mọi nhóm là loại nhiều nhất trong nhãn": model chỉ có ích
khi vượt mốc này. Câu trả lời ``unknown`` tính là sai.

Kết quả in ra màn hình và ghi vào ``data/eval/slides/<id>.<method>.eval.json`` (phần phân loại vào
``<id>.<method>.kinds.eval.json``).
"""
import argparse
from pathlib import Path
from datetime import datetime, timezone

from vskr.config import data_dir, load_config, video_dir
from vskr.pipeline.slide_change import METHODS, states_path
from vskr.pipeline.slide_classify import LABELS, UNKNOWN, kinds_path
from vskr.pipeline.slide_ocr import groups_path
from vskr.util import fmt_time, read_json, write_json

KIND_NAMES = {"slide": "slide mới", "partial": "thêm nội dung"}


def match_changes(labels, detected, tolerance):
    """Ghép một-một nhãn với lần dò, ưu tiên cặp lệch ít nhất; trả về số đếm, P/R/F1 và các danh sách."""
    pairs = sorted(
        (abs(d - l), li, di)
        for li, l in enumerate(labels) for di, d in enumerate(detected)
        if abs(d - l) <= tolerance
    )
    used_labels, used_detected, matched = set(), set(), []
    for _gap, li, di in pairs:
        if li in used_labels or di in used_detected:
            continue
        used_labels.add(li)
        used_detected.add(di)
        matched.append((labels[li], detected[di]))
    tp = len(matched)
    fp = len(detected) - tp
    fn = len(labels) - tp
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "tp": tp, "fp": fp, "fn": fn,
        "precision": round(precision, 3), "recall": round(recall, 3), "f1": round(f1, 3),
        "matched": sorted(matched),
        "missed": [l for i, l in enumerate(labels) if i not in used_labels],
        "extra": [d for i, d in enumerate(detected) if i not in used_detected],
    }


def evaluate(states_payload, labels_payload, tolerance=3.0, count_blank=False):
    """So các lần đổi trong ``slide_states.json`` với file nhãn, chỉ trong đoạn (start, end] của nhãn.

    Nhãn đặt đúng ở giây ``start`` (ví dụ giây 0 của video) chỉ là ảnh đầu tiên nên không tính là lần đổi;
    bộ dò cũng không coi trạng thái mở đầu là một lần đổi.
    """
    start = float(labels_payload.get("start", 0.0))
    end = float(labels_payload["end"])
    labels = sorted(float(t) for t in labels_payload.get("changes", []) if start < float(t) <= end)
    states = [
        s for s in states_payload.get("states", [])
        if s.get("kind") != "start" and start <= float(s["start"]) <= end and (count_blank or not s.get("blank"))
    ]
    by_time = {float(s["start"]): s for s in states}
    result = match_changes(labels, sorted(by_time), tolerance)
    result["extra_states"] = [by_time[t] for t in result["extra"]]
    result.update({"start": start, "end": end, "tolerance": tolerance, "count_blank": count_blank,
                   "label_count": len(labels), "detected_count": len(by_time),
                   "method": states_payload.get("method") or (states_payload.get("params") or {}).get("method"),
                   "revisit_count": sum(1 for s in by_time.values() if s.get("duplicate_of") is not None)})
    label_kinds = {float(t): kind for t, kind in (labels_payload.get("kinds") or {}).items() if kind in KIND_NAMES}
    if label_kinds:
        result["by_kind"] = kind_breakdown(labels, label_kinds, result["matched"], by_time)
    return result


def kind_breakdown(labels, label_kinds, matched, by_time):
    """Recall theo từng loại nhãn, và trong các cặp khớp có loại thì bao nhiêu cặp bộ dò đoán đúng loại."""
    found = {label: by_time[detected] for label, detected in matched}
    out = {"untyped_labels": sum(1 for t in labels if t not in label_kinds)}
    agree = typed = 0
    for kind in KIND_NAMES:
        of_kind = [t for t in labels if label_kinds.get(t) == kind]
        hit = [t for t in of_kind if t in found]
        out[kind] = {"labels": len(of_kind), "found": len(hit),
                     "recall": round(len(hit) / len(of_kind), 3) if of_kind else None,
                     "missed": [t for t in of_kind if t not in found]}
        typed += len(hit)
        agree += sum(1 for t in hit if found[t].get("kind") == kind)
    out["kind_agreement"] = {"matched_typed": typed, "same_kind": agree,
                             "ratio": round(agree / typed, 3) if typed else None}
    return out


def format_report(video_id, result, params=None):
    """Bản tóm tắt dễ đọc của kết quả ``evaluate``."""
    method = f" (cách dò {result['method']})" if result.get("method") else ""
    lines = [
        f"Video {video_id}{method}, đoạn {fmt_time(result['start'])}–{fmt_time(result['end'])}, "
        f"cho lệch ±{result['tolerance']:g} giây",
        f"Nhãn: {result['label_count']} · Dò được: {result['detected_count']} · Khớp: {result['tp']}"
        f" · Quay lại slide cũ: {result.get('revisit_count', 0)}",
        f"Precision {result['precision']:.3f} · Recall {result['recall']:.3f} · F1 {result['f1']:.3f}",
    ]
    by_kind = result.get("by_kind")
    if by_kind:
        parts = [f"{KIND_NAMES[k]} {by_kind[k]['found']}/{by_kind[k]['labels']}" for k in KIND_NAMES]
        if by_kind["untyped_labels"]:
            parts.append(f"chưa chọn loại {by_kind['untyped_labels']}")
        lines.append("Recall theo loại nhãn: " + " · ".join(parts))
        agreement = by_kind["kind_agreement"]
        if agreement["matched_typed"]:
            lines.append(f"Đoán đúng loại: {agreement['same_kind']}/{agreement['matched_typed']} lần dò khớp")
    if result["missed"]:
        lines.append("Dò thiếu (có nhãn, không dò ra): " + ", ".join(fmt_time(t) for t in result["missed"]))
    if result["extra_states"]:
        lines.append("Dò thừa (dò ra, không có nhãn):")
        for s in result["extra_states"]:
            again = f" (quay lại trạng thái {s['duplicate_of']})" if s.get("duplicate_of") is not None else ""
            lines.append(f"  {fmt_time(s['start'])} {s['kind']} vùng đổi {s['change_area']} khung {s['bbox']}{again}")
    if params:
        lines.append(f"Tham số: {params}")
    return "\n".join(lines)


def groups_as_states(groups_payload):
    """Đổi các nhóm slide thành dạng trạng thái để dùng lại ``evaluate``: mỗi đầu nhóm là một lần đổi slide."""
    states = [{"start": g["start"], "kind": "start" if i == 0 else "slide", "blank": g.get("blank", False),
               "duplicate_of": None, "change_area": None, "bbox": None}
              for i, g in enumerate(groups_payload.get("groups", []))]
    return {"method": groups_payload.get("method"), "states": states}


def slide_labels(labels_payload):
    """Chỉ giữ nhãn loại "slide mới"; trả về None nếu còn nhãn chưa có loại (không chấm nhóm được)."""
    kinds = {float(t): kind for t, kind in (labels_payload.get("kinds") or {}).items()}
    changes = [float(t) for t in labels_payload.get("changes", [])]
    start = float(labels_payload.get("start", 0.0))
    if any(kinds.get(t) not in KIND_NAMES for t in changes if t > start):
        return None
    return {**labels_payload, "changes": [t for t in changes if kinds.get(t) == "slide"], "kinds": {}}


def screen_kind_at(segments, t):
    """Loại màn hình ở giây ``t``: loại của mốc gần nhất ở trước hoặc đúng ``t``; None nếu trước mốc đầu."""
    kind = None
    for seg_t, seg_kind in sorted((float(a), b) for a, b in segments):
        if seg_t > float(t):
            break
        kind = seg_kind
    return kind


def _class_scores(pairs, labels):
    """P/R/F1 theo từng loại và macro-F1 trên các loại có trong nhãn; ``pairs`` là (đúng, đoán)."""
    scores = {}
    for label in labels:
        tp = sum(1 for truth, pred in pairs if truth == label and pred == label)
        n_pred = sum(1 for _truth, pred in pairs if pred == label)
        n_true = sum(1 for truth, _pred in pairs if truth == label)
        precision = tp / n_pred if n_pred else 0.0
        recall = tp / n_true if n_true else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        scores[label] = {"support": n_true, "predicted": n_pred,
                         "precision": round(precision, 3), "recall": round(recall, 3), "f1": round(f1, 3)}
    present = [label for label in labels if scores[label]["support"]]
    macro = sum(scores[label]["f1"] for label in present) / len(present) if present else 0.0
    return scores, round(macro, 3)


def evaluate_kinds(kinds_payload, screen_payload):
    """Chấm ``slide_kinds.<method>.json`` theo file nhãn loại màn hình; so với mốc "đoán loại nhiều nhất"."""
    start = float(screen_payload.get("start", 0.0))
    end = float(screen_payload["end"])
    segments = [s for s in screen_payload.get("segments", []) if s[1] in LABELS]
    pairs, rows = [], []
    skipped = {"blank": 0, "outside": 0, "unlabeled": 0}
    for group in kinds_payload.get("groups", []):
        t = float(group["frame_t"])
        if group.get("blank"):
            skipped["blank"] += 1
            continue
        if not start <= t <= end:
            skipped["outside"] += 1
            continue
        truth = screen_kind_at(segments, t)
        if truth is None:
            skipped["unlabeled"] += 1
            continue
        pairs.append((truth, group["label"]))
        rows.append({"group_id": group["group_id"], "frame_t": t, "truth": truth, "pred": group["label"],
                     "answer": group.get("answer")})
    n = len(pairs)
    scores, macro = _class_scores(pairs, LABELS)
    truths = [truth for truth, _pred in pairs]
    # Hoà thì lấy loại đứng trước trong LABELS, để kết quả không đổi giữa các lần chạy.
    majority = max(LABELS, key=lambda label: (truths.count(label), -LABELS.index(label))) if n else None
    base_pairs = [(truth, majority) for truth in truths]
    _base_scores, base_macro = _class_scores(base_pairs, LABELS)
    confusion = {truth: {pred: sum(1 for t, p in pairs if t == truth and p == pred) for pred in (*LABELS, UNKNOWN)}
                 for truth in LABELS}
    return {
        "method": kinds_payload.get("method"), "start": start, "end": end, "count": n, "skipped": skipped,
        "accuracy": round(sum(1 for t, p in pairs if t == p) / n, 3) if n else 0.0, "macro_f1": macro,
        "unknown": sum(1 for _t, p in pairs if p == UNKNOWN), "by_label": scores, "confusion": confusion,
        "baseline": {"label": majority, "accuracy": round(truths.count(majority) / n, 3) if n else 0.0,
                     "macro_f1": base_macro},
        "wrong": [r for r in rows if r["truth"] != r["pred"]],
    }


def format_kinds_report(video_id, result):
    """Bản tóm tắt dễ đọc của kết quả ``evaluate_kinds``."""
    base = result["baseline"]
    skipped = result["skipped"]
    lines = [
        f"Phân loại màn hình ({result['method']}), video {video_id}, đoạn "
        f"{fmt_time(result['start'])}–{fmt_time(result['end'])}: chấm {result['count']} nhóm "
        f"(bỏ {skipped['blank']} trống, {skipped['outside']} ngoài đoạn, {skipped['unlabeled']} trước mốc đầu)",
        f"Qwen: accuracy {result['accuracy']:.3f} · macro-F1 {result['macro_f1']:.3f} · unknown {result['unknown']}",
        f"Mốc tối thiểu (mọi nhóm là {base['label']}): accuracy {base['accuracy']:.3f} · macro-F1 {base['macro_f1']:.3f}",
        "Loại | Số nhãn | Model đoán | Precision | Recall | F1",
    ]
    for label, sc in result["by_label"].items():
        if sc["support"] or sc["predicted"]:
            lines.append(f"{label} | {sc['support']} | {sc['predicted']} | {sc['precision']:.3f} | "
                         f"{sc['recall']:.3f} | {sc['f1']:.3f}")
    header = list(LABELS) + [UNKNOWN]
    lines.append("Nhầm lẫn (hàng: nhãn, cột: model đoán) | " + " | ".join(header))
    for truth, row in result["confusion"].items():
        if any(row.values()):
            lines.append(f"{truth} | " + " | ".join(str(row[p]) for p in header))
    for r in result["wrong"]:
        lines.append(f"  sai: nhóm {r['group_id']} ở {fmt_time(r['frame_t'])}: nhãn {r['truth']}, "
                     f"model {r['pred']} (trả lời {r['answer']!r})")
    return "\n".join(lines)


def format_comparison(results):
    """Bảng so các cách dò trên cùng file nhãn; ``results`` là danh sách (cách dò, kết quả ``evaluate``)."""
    lines = ["Cách dò | Dò được | Khớp | Precision | Recall | F1 | Quay lại slide cũ"]
    for method, r in results:
        lines.append(f"{method} | {r['detected_count']} | {r['tp']} | {r['precision']:.3f} | {r['recall']:.3f} | "
                     f"{r['f1']:.3f} | {r.get('revisit_count', 0)}")
    return "\n".join(lines)


def main():
    """Đọc kết quả dò của từng cách và file nhãn của một video, in và ghi bản đo."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--video", required=True, help="video_id")
    ap.add_argument("--method", action="append", choices=list(METHODS),
                    help="cách dò cần đo, lặp lại được (mặc định: mọi cách đã có file kết quả)")
    ap.add_argument("--labels", help="file nhãn (mặc định data/eval/slides/<video_id>.json)")
    ap.add_argument("--tolerance", type=float, default=3.0, help="lệch tối đa giữa nhãn và lần dò, giây")
    ap.add_argument("--count-blank", action="store_true", help="tính cả trạng thái màn hình trống")
    ap.add_argument("--screen-labels",
                    help="file nhãn loại màn hình (mặc định data/eval/slides/<video_id>.screen.json)")
    args = ap.parse_args()

    cfg = load_config()
    vdir = video_dir(cfg, args.video)
    methods = args.method or [m for m in METHODS if states_path(vdir, m).is_file()]
    missing = [m for m in methods if not states_path(vdir, m).is_file()]
    if not methods or missing:
        names = ", ".join(missing) or ", ".join(METHODS)
        ap.error(f"chưa có kết quả dò ({names}) cho {args.video}; chạy trước: "
                 f"vskr slides --video {args.video} --method diff --method knn")
    slides_dir = data_dir(cfg) / "eval" / "slides"
    labels_file = args.labels or (slides_dir / f"{args.video}.json")
    if not Path(labels_file).is_file():
        ap.error(f"chưa có file nhãn {labels_file}. Tạo bằng: python scripts/eval/label_slide_changes.py "
                 f"--video {args.video}, bấm \"Tải file nhãn\" rồi chép file vào {slides_dir}/")
    labels_payload = read_json(labels_file)
    screen_file = Path(args.screen_labels or (slides_dir / f"{args.video}.screen.json"))
    results = []
    for method in methods:
        states_payload = read_json(states_path(vdir, method))
        result = evaluate(states_payload, labels_payload, args.tolerance, args.count_blank)
        results.append((method, result))
        print(format_report(args.video, result, states_payload.get("params")))
        print()
        write_json(slides_dir / f"{args.video}.{method}.eval.json", {
            "video_id": args.video,
            "evaluated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "labels_file": str(labels_file),
            "params": states_payload.get("params"),
            "algorithm_version": states_payload.get("algorithm_version"),
            **result,
        })
        gfile = groups_path(vdir, method)
        if gfile.is_file():
            only_slides = slide_labels(labels_payload)
            if only_slides is None:
                print(f"[{method}] bỏ qua phần sau gộp OCR: còn nhãn chưa chọn loại (mở lại trang nhãn để đánh dấu)")
            else:
                grouped = evaluate(groups_as_states(read_json(gfile)), only_slides, args.tolerance, args.count_blank)
                results.append((f"{method} + gộp OCR", grouped))
                print(f"Sau gộp OCR ({method}), so với nhãn slide mới: Precision {grouped['precision']:.3f} · "
                      f"Recall {grouped['recall']:.3f} · F1 {grouped['f1']:.3f} "
                      f"({grouped['detected_count']} đầu nhóm, {grouped['label_count']} nhãn)")
                print()
        kfile = kinds_path(vdir, method)
        if kfile.is_file():
            if not screen_file.is_file():
                print(f"[{method}] bỏ qua phần phân loại: chưa có {screen_file}. Tạo bằng: "
                      f"python scripts/eval/label_screen_kinds.py --video {args.video}")
            else:
                kinds_result = evaluate_kinds(read_json(kfile), read_json(screen_file))
                print(format_kinds_report(args.video, kinds_result))
                print()
                write_json(slides_dir / f"{args.video}.{method}.kinds.eval.json", {
                    "video_id": args.video,
                    "evaluated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "labels_file": str(screen_file),
                    "source": read_json(kfile).get("source"),
                    **kinds_result,
                })
    if len(results) > 1:
        print(format_comparison(results))


if __name__ == "__main__":
    main()
