"""Báo cáo phân bố điểm vector và đề xuất ngưỡng lọc dựa trên câu có và không có đáp án."""

import argparse
import json
import math
import statistics
from pathlib import Path

import numpy as np

from vskr.config import load_config
from vskr.evaluation import matches_reference
from vskr.retrieval.embedder import Embedder
from vskr.retrieval.index import load


def percentile(values, fraction):
    """Tính phân vị nội suy tuyến tính trên danh sách điểm số."""
    ordered = sorted(values)
    if not ordered:
        raise ValueError("At least one score is required.")
    position = (len(ordered) - 1) * fraction
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def _quantiles(values):
    """Tính các mốc min, p05, median, p95, max cho một tập điểm."""
    return {
        "min": float(min(values)),
        "p05": float(percentile(values, 0.05)),
        "median": float(statistics.median(values)),
        "p95": float(percentile(values, 0.95)),
        "max": float(max(values)),
    }


def _read_jsonl(path):
    """Đọc các dòng JSON hợp lệ từ tệp JSONL (bỏ qua dòng trống)."""
    return [
        json.loads(line)
        for line in Path(path).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def validate_unanswerable(records):
    """Kiểm tra danh sách câu hỏi không có đáp án: mỗi dòng phải có id và question hợp lệ."""
    if not records:
        raise ValueError("Tệp câu hỏi không có đáp án không chứa bản ghi nào.")
    seen_ids = set()
    for position, record in enumerate(records, 1):
        if not isinstance(record, dict):
            raise ValueError(f"Bản ghi không có đáp án thứ {position} phải là một đối tượng JSON.")
        qid = record.get("id")
        question = record.get("question")
        if not isinstance(qid, str) or not qid.strip():
            raise ValueError(f"Bản ghi không có đáp án thứ {position} thiếu trường id hợp lệ.")
        if not isinstance(question, str) or not question.strip():
            raise ValueError(f"{qid}: trường question của câu không có đáp án không được để trống.")
        if qid in seen_ids:
            raise ValueError(f"Trùng mã câu hỏi không có đáp án: {qid}")
        seen_ids.add(qid)
    return records


def _evaluate_threshold(threshold, positive_best_scores, corpus_best_scores, unanswerable_top_scores):
    """Tính TPR (theo nguồn khớp và top-1) và FPR (trên câu không đáp án) tại một ngưỡng."""
    tpr_relevant = sum(s >= threshold for s in positive_best_scores) / len(positive_best_scores)
    tpr_top1 = sum(s >= threshold for s in corpus_best_scores) / len(corpus_best_scores)
    fpr_unanswerable = sum(s >= threshold for s in unanswerable_top_scores) / len(unanswerable_top_scores)
    return {
        "threshold": float(threshold),
        "tpr_relevant": float(tpr_relevant),
        "tpr_top1": float(tpr_top1),
        "fpr_unanswerable": float(fpr_unanswerable),
    }


def _build_unanswerable_warning(pos_q, top_q, unans_q, candidate_eval, youden_opt, low_fpr):
    """Tạo cảnh báo tiếng Việt phản ánh mức chồng lấn giữa hai phân bố điểm."""
    fpr_p05 = candidate_eval["fpr_unanswerable"]
    j_val = youden_opt["youden_j"]
    heavy_overlap = (
        (unans_q["p95"] >= pos_q["p05"] or unans_q["p95"] >= top_q["p05"])
        and (fpr_p05 >= 0.25 or unans_q["median"] >= min(pos_q["p05"], top_q["p05"]) or j_val < 0.5)
    )
    if heavy_overlap:
        detail = (
            f"Cảnh báo: phân bố điểm của câu có đáp án (top-1 p05={top_q['p05']:.4f}, khớp nguồn p05={pos_q['p05']:.4f}) "
            f"và câu không có đáp án (median={unans_q['median']:.4f}, p95={unans_q['p95']:.4f}) chồng lấn mạnh. "
            f"Tại ngưỡng p05 ({candidate_eval['threshold']:.4f}), tỉ lệ nhận nhầm FPR={fpr_p05:.2%}; "
            f"Youden's J (theo cổng cắt top-1) tối ưu đạt {j_val:.4f} tại ngưỡng {youden_opt['threshold']:.4f} "
            f"(TPR_top1={youden_opt['tpr_top1']:.2%}, khớp nguồn={youden_opt['tpr_relevant']:.2%}, "
            f"FPR={youden_opt['fpr_unanswerable']:.2%})."
        )
        if low_fpr is None:
            detail += " Không có ngưỡng quan sát nào đạt FPR <= 10%."
        else:
            detail += (
                f" Để giữ FPR <= 10% (ngưỡng {low_fpr['threshold']:.4f}, FPR={low_fpr['fpr_unanswerable']:.2%}), "
                f"TPR_top1 còn {low_fpr['tpr_top1']:.2%} (khớp nguồn {low_fpr['tpr_relevant']:.2%})."
            )
        detail += " Không nên chỉ dựa vào ngưỡng cosine đơn lẻ để từ chối câu hỏi."
        return detail

    return (
        f"Hai phân bố tách biệt tương đối tốt trên tập mẫu đo: ở ngưỡng p05 ({candidate_eval['threshold']:.4f}), "
        f"TPR_top1={candidate_eval['tpr_top1']:.2%} (khớp nguồn {candidate_eval['tpr_relevant']:.2%}), FPR={fpr_p05:.2%}; "
        f"Youden's J (theo top-1) tối ưu đạt {j_val:.4f} tại ngưỡng {youden_opt['threshold']:.4f}. "
        "Cần kiểm tra thêm trên dữ liệu đa dạng trước khi chốt retrieval.min_vector_score."
    )


def calibrate_thresholds(questions, index, embedder, unanswerable=None):
    """Đo phân bố điểm cosine cho câu có đáp án và (tuỳ chọn) câu không có đáp án."""
    positive_best_scores = []
    corpus_best_scores = []
    missing_references = []
    for question in questions:
        scores = index.vectors @ embedder.encode_query(question["question"])
        corpus_best_scores.append(float(np.max(scores)))
        matching_scores = [
            float(scores[position])
            for position, chunk in enumerate(index.chunks)
            if any(matches_reference(chunk, ref) for ref in question["relevant"])
        ]
        if not matching_scores:
            missing_references.append(question.get("id", question["question"]))
        else:
            positive_best_scores.append(max(matching_scores))

    if missing_references:
        raise ValueError(
            "Ground-truth references did not match indexed chunks for: "
            + ", ".join(map(str, missing_references[:10]))
        )

    candidate = percentile(positive_best_scores, 0.05)
    pos_quantiles = _quantiles(positive_best_scores)
    top_quantiles = _quantiles(corpus_best_scores)

    report = {
        "question_count": len(questions),
        "positive_reference_score_quantiles": pos_quantiles,
        "top_corpus_score_quantiles": top_quantiles,
        "recall_oriented_candidate_min_vector_score": candidate,
        "warning": (
            "Candidate is the 5th percentile of best known-relevant scores. "
            "This dataset has no verified unanswerable queries and cannot estimate false accepts; "
            "do not enable the threshold based on this report alone."
        ),
    }
    if unanswerable is None:
        return report

    validate_unanswerable(unanswerable)
    unanswerable_top_scores = [
        float(np.max(index.vectors @ embedder.encode_query(record["question"])))
        for record in unanswerable
    ]
    unans_quantiles = _quantiles(unanswerable_top_scores)
    candidate_eval = _evaluate_threshold(
        candidate, positive_best_scores, corpus_best_scores, unanswerable_top_scores
    )

    observed_thresholds = sorted(
        set(corpus_best_scores) | set(positive_best_scores) | set(unanswerable_top_scores)
    )
    evaluated = []
    for threshold in observed_thresholds:
        metrics = _evaluate_threshold(
            threshold, positive_best_scores, corpus_best_scores, unanswerable_top_scores
        )
        # Cổng retrieval.min_vector_score cắt theo điểm top-1 toàn chỉ mục (vec_scores.max() < thr),
        # nên Youden's J tối ưu phải tính trên tpr_top1; vẫn giữ kèm youden_j_relevant để đối chiếu.
        metrics["youden_j"] = float(metrics["tpr_top1"] - metrics["fpr_unanswerable"])
        metrics["youden_j_relevant"] = float(metrics["tpr_relevant"] - metrics["fpr_unanswerable"])
        evaluated.append(metrics)

    youden_opt = max(
        evaluated,
        key=lambda item: (
            round(item["youden_j"], 12),
            item["tpr_top1"],
            item["tpr_relevant"],
            -item["threshold"],
        ),
    )
    low_fpr_matches = [item for item in evaluated if item["fpr_unanswerable"] <= 0.10 + 1e-12]
    low_fpr_candidate = (
        {
            "threshold": low_fpr_matches[0]["threshold"],
            "tpr_relevant": low_fpr_matches[0]["tpr_relevant"],
            "tpr_top1": low_fpr_matches[0]["tpr_top1"],
            "fpr_unanswerable": low_fpr_matches[0]["fpr_unanswerable"],
        }
        if low_fpr_matches
        else None
    )

    report.update({
        "unanswerable_count": len(unanswerable),
        "unanswerable_top_score_quantiles": unans_quantiles,
        "candidate_evaluation": candidate_eval,
        "youden_j_optimal": youden_opt,
        "low_fpr_candidate": low_fpr_candidate,
        "warning": _build_unanswerable_warning(
            pos_quantiles, top_quantiles, unans_quantiles, candidate_eval, youden_opt, low_fpr_candidate
        ),
    })
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--questions", type=Path, default=Path("data/eval/questions.jsonl"))
    parser.add_argument(
        "--unanswerable",
        type=Path,
        default=None,
        help="File JSONL các câu hỏi không có đáp án trong học liệu (cần trường id và question).",
    )
    args = parser.parse_args()
    if not args.questions.is_file():
        parser.error(f"Question file not found: {args.questions}")
    questions = _read_jsonl(args.questions)
    if not questions:
        parser.error("Question file has no records.")

    unanswerable = None
    if args.unanswerable is not None:
        if not args.unanswerable.is_file():
            parser.error(f"Không tìm thấy tệp câu hỏi không có đáp án: {args.unanswerable}")
        try:
            unanswerable = validate_unanswerable(_read_jsonl(args.unanswerable))
        except ValueError as exc:
            parser.error(str(exc))

    cfg = load_config()
    index = load(cfg)
    embedder = Embedder(cfg["embedding"])
    try:
        report = calibrate_thresholds(questions, index, embedder, unanswerable=unanswerable)
    except ValueError as exc:
        parser.error(str(exc))
    finally:
        embedder.close()

    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
