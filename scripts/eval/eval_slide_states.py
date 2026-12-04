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

Kết quả in ra màn hình và ghi vào ``data/eval/slides/<id>.<method>.eval.json``.
"""
import argparse
from pathlib import Path
from datetime import datetime, timezone

from vskr.config import data_dir, load_config, video_dir
from vskr.pipeline.slide_change import METHODS, states_path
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
    if len(results) > 1:
        print(format_comparison(results))


if __name__ == "__main__":
    main()
