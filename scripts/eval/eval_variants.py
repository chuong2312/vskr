"""So sánh retrieval khi index chỉ có transcript, có thêm OCR, có thêm OCR + VLM, hoặc chia đoạn theo slide.

Với mỗi biến thể, script chép các file JSON cần cho việc lập chỉ mục từ data/ sang một thư mục
tạm, dựng index ở đó, rồi chạy 5 chế độ tìm kiếm trên bộ câu hỏi. Không đọc hay ghi data/index
thật và không sửa file nào trong data/videos. Kết quả in ra là Recall@5 / MRR, chia theo nơi chứa
đáp án (evidence). Bản đầy đủ được ghi vào data/eval/variants.json.

    python scripts/eval/eval_variants.py
    python scripts/eval/eval_variants.py --questions data/eval/drafts/spoken.jsonl --variants transcript
    python scripts/eval/eval_variants.py --variants ocr_vlm,slide_group_diff,slide_group_knn,slide_state_diff,slide_state_knn
    python scripts/eval/eval_variants.py --variants ocr_vlm,ocr_vlm_code,vlm_code --out data/eval/variants-code.json

Các biến thể ``slide_*`` dùng cùng nguồn với ``ocr_vlm``, chỉ khác cách chia đoạn (``chunk.mode: slide``),
nên so với ``ocr_vlm``. Video chưa có dữ liệu slide thì vẫn chia theo cảnh; báo cáo ghi số video thật sự
được chia theo slide và độ dài đoạn trung bình. ``ocr_vlm_code`` thêm chữ Qwen chép từ màn hình code
(``vskr code_text``), ``vlm_code`` dùng chữ đó thay hẳn EasyOCR, ``ocr_code_route`` chỉ thay EasyOCR trong khoảng
thời gian của nhóm code (màn hình khác giữ EasyOCR).
Các biến thể ``*_rerank`` (``ocr_vlm_rerank``, ``ocr_vlm_code_rerank``, ``ocr_code_route_rerank``) dùng đúng chỉ mục của
biến thể gốc, chỉ bật ``retrieval.rerank`` (cross-encoder, chạy CPU); báo cáo ghi thêm thời gian tìm kiếm mỗi câu hỏi.

``--transcripts transcript.json,transcript.hotwords2.json`` chạy mỗi biến thể với từng bản chép lời: video có file
được chọn thì dùng nó làm ``transcript.json`` của chỉ mục tạm, video không có thì giữ ``transcript.json``. Dùng để đo
bản chép lời thử (ví dụ ``vskr asr --screen-hotwords --out-stem transcript.hotwords``) trước khi thay bản đang dùng.

    python scripts/eval/eval_variants.py --variants ocr_code_route --transcripts transcript.json,transcript.hotwords.json \
        --out data/eval/drafts/<file-mới>.json

Mặc định không gọi Ollama để trích quan hệ cho đồ thị (thêm --relations để bật), vì đầu ra của
LLM thay đổi giữa các lần dựng và sẽ làm nhiễu phép so sánh giữa các biến thể.
"""
import argparse
import copy
import json
import re
import shutil
import tempfile
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from vskr.retrieval import index as index_mod
from vskr.config import data_dir, load_config
from vskr.evaluation import EVIDENCE_TYPES, score_results, validate_question
from vskr.retrieval.retriever import Retriever

MODES = ("vector", "bm25", "hybrid", "graph", "hybrid_graph")
# Biến thể: (file phụ được chép, ghi đè cấu hình chunk). ocr_info.json đi kèm OCR để bộ lọc chữ rác
# biết danh sách frame; ocr_raw tắt bộ lọc để so trước/sau khi lọc.
OCR_FILES = ("screen_text.json", "ocr_info.json")
VARIANTS = {
    "transcript": ((), {}),
    "ocr_raw": (OCR_FILES, {"screen_text_filter": {"enabled": False}}),
    "ocr": (OCR_FILES, {}),
    "vlm": (("captions.json",), {}),
    "ocr_vlm": (OCR_FILES + ("captions.json",), {}),
    # Thử nghiệm: bỏ thêm chữ có mặt ở hầu hết frame dù nằm giữa màn hình (screen_filter.persistent_ratio).
    "ocr_vlm_persistent": (OCR_FILES + ("captions.json",), {"screen_text_filter": {"persistent_ratio": 0.6}}),
}
# Chia đoạn theo slide (ROADMAP mục 9, bước 3): cùng nguồn với ocr_vlm, chỉ đổi cách chia đoạn.
for _method in ("diff", "knn"):
    for _unit in ("group", "state"):
        VARIANTS[f"slide_{_unit}_{_method}"] = (
            OCR_FILES + ("captions.json",) + index_mod.slide_files(_method),
            {"mode": "slide", "slide_unit": _unit, "slide_method": _method},
        )
# Chữ Qwen chép từ màn hình code (vskr code_text): thêm vào OCR + VLM, hoặc thay hẳn EasyOCR.
CODE_FILES = ("code_text.diff.json",)
VARIANTS["ocr_vlm_code"] = (OCR_FILES + ("captions.json",) + CODE_FILES, {"use_code_text": True, "code_text_method": "diff"})
VARIANTS["vlm_code"] = (("captions.json",) + CODE_FILES, {"use_code_text": True, "code_text_method": "diff"})
# Định tuyến: màn hình code dùng chữ Qwen thay EasyOCR, màn hình khác giữ EasyOCR.
VARIANTS["ocr_code_route"] = (OCR_FILES + ("captions.json",) + CODE_FILES,
                              {"use_code_text": True, "code_text_method": "diff", "code_text_replaces_ocr": True})
# Biến thể sửa lỗi thuật ngữ trên nền ocr_code_route: tách subtoken BM25, gộp cụm lặp khi index, và cả hai.
VARIANTS["ocr_code_route_subtokens"] = VARIANTS["ocr_code_route"]
VARIANTS["ocr_code_route_collapse"] = (
    OCR_FILES + ("captions.json",) + CODE_FILES,
    {"use_code_text": True, "code_text_method": "diff", "code_text_replaces_ocr": True,
     "screen_text_filter": {"collapse_repeats": True}},
)
VARIANTS["ocr_code_route_subtokens_collapse"] = VARIANTS["ocr_code_route_collapse"]
# Biến thể xếp hạng lại: dùng chung chỉ mục với biến thể gốc, chỉ ghi đè mục `retrieval` (bật cross-encoder).
RERANK_ON = {"rerank": {"enabled": True}}
# Biến thể khác luôn tắt xếp hạng lại, kể cả khi models.yaml bật, để làm mốc so sánh không xếp hạng lại.
RERANK_OFF = {"rerank": {"enabled": False}}
RETRIEVAL_OVERRIDES = {
    "ocr_code_route_subtokens": {"bm25_subtokens": True},
    "ocr_code_route_subtokens_collapse": {"bm25_subtokens": True},
}
for _base in ("ocr_vlm", "ocr_vlm_code", "ocr_code_route"):
    VARIANTS[f"{_base}_rerank"] = VARIANTS[_base]
    RETRIEVAL_OVERRIDES[f"{_base}_rerank"] = RERANK_ON
VARIANT_LABELS = {"transcript": "chỉ transcript", "ocr_raw": "+ OCR chưa lọc", "ocr": "+ OCR",
                  "vlm": "+ VLM", "ocr_vlm": "+ OCR + VLM", "ocr_vlm_persistent": "+ OCR + VLM, lọc thêm",
                  "slide_group_diff": "nhóm slide diff", "slide_group_knn": "nhóm slide knn",
                  "slide_state_diff": "trạng thái diff", "slide_state_knn": "trạng thái knn",
                  "ocr_vlm_code": "OCR+VLM+code", "vlm_code": "VLM+code", "ocr_code_route": "code thay OCR",
                  "ocr_code_route_subtokens": "code+subtoken",
                  "ocr_code_route_collapse": "code+gộp lặp",
                  "ocr_code_route_subtokens_collapse": "code+sub+gộp",
                  "ocr_vlm_rerank": "OCR+VLM+rerank", "ocr_vlm_code_rerank": "OCR+VLM+code+rr",
                  "ocr_code_route_rerank": "code thay OCR+rr"}
REQUIRED_EXTRAS = ("screen_text.json", "captions.json")
GROUP_LABELS = {"spoken": "lời nói", "screen": "màn hình", "figure": "hình vẽ",
                "unspecified": "chưa gắn", "all": "tất cả"}
VIDEO_FILES = ("meta.json", "transcript.json", "scenes.json", "frames.json")
DOCUMENT_FILES = ("meta.json", "sections.json")
VISUAL_MARKER = "[Trên màn hình]"
DEFAULT_TRANSCRIPT = "transcript.json"
# Bản chép lời thử ghi bằng `vskr asr --out-stem transcript.<tên>` (cùng dạng tên với asr.check_out_stem).
TRANSCRIPT_NAME = re.compile(r"transcript(\.[A-Za-z0-9_-]+)?\.json\Z")


def read_questions(path):
    questions = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            questions.append(validate_question(json.loads(line)))
        except (json.JSONDecodeError, ValueError) as exc:
            raise SystemExit(f"{path}:{number}: {exc}") from exc
    ids = [q["id"] for q in questions]
    duplicates = sorted({qid for qid in ids if ids.count(qid) > 1})
    if duplicates:
        raise SystemExit(f"{path}: trùng id câu hỏi: {', '.join(duplicates)}")
    return questions


def stage_variant(source, target, extra_files, transcript=DEFAULT_TRANSCRIPT):
    """Chép file JSON của video/tài liệu từ source sang target; trả về số video có từng file phụ.

    ``transcript`` khác mặc định: video có file đó thì chép nó thành ``transcript.json`` của target (số video như vậy
    ghi ở khoá mang tên file đó), video không có thì chép ``transcript.json`` như thường.
    """
    found = {name: 0 for name in extra_files}
    if transcript != DEFAULT_TRANSCRIPT:
        found[transcript] = 0
    videos = source / "videos"
    for vdir in sorted(videos.iterdir()) if videos.is_dir() else []:
        if not (vdir / "meta.json").is_file():
            continue
        out = target / "videos" / vdir.name
        out.mkdir(parents=True)
        if transcript != DEFAULT_TRANSCRIPT and (vdir / transcript).is_file():
            shutil.copy2(vdir / transcript, out / DEFAULT_TRANSCRIPT)
            found[transcript] += 1
        for name in VIDEO_FILES + tuple(extra_files):
            if (out / name).exists():
                continue
            if (vdir / name).is_file():
                shutil.copy2(vdir / name, out / name)
                if name in found:
                    found[name] += 1
    documents = source / "documents"
    for ddir in sorted(documents.iterdir()) if documents.is_dir() else []:
        if not (ddir / "sections.json").is_file():
            continue
        out = target / "documents" / ddir.name
        out.mkdir(parents=True)
        for name in DOCUMENT_FILES:
            if (ddir / name).is_file():
                shutil.copy2(ddir / name, out / name)
    return found


def parse_transcripts(text):
    """Danh sách tên bản chép lời từ ``--transcripts`` (bỏ trùng, giữ thứ tự); tên sai dạng thì ``ValueError``."""
    transcripts = list(dict.fromkeys(t.strip() for t in text.split(",") if t.strip()))
    bad = [t for t in transcripts if not TRANSCRIPT_NAME.match(t)]
    if bad or not transcripts:
        raise ValueError(f"Tên bản chép lời không hợp lệ: {', '.join(bad) or '(trống)'} (dạng transcript.json hoặc "
                         "transcript.<tên>.json)")
    return transcripts


def transcript_videos(source, transcript):
    """Các video có bản chép lời ``transcript``; file hỏng (ví dụ ASR bị ngắt giữa chừng) thì ``ValueError`` nêu tên
    video, để không phát hiện ra giữa lượt đo sau khi đã dựng xong vài chỉ mục."""
    videos = source / "videos"
    found = []
    for vdir in sorted(videos.iterdir()) if videos.is_dir() else []:
        path = vdir / transcript
        if not (vdir / "meta.json").is_file() or not path.is_file():
            continue
        try:
            segments = json.loads(path.read_text(encoding="utf-8")).get("segments")
        except (json.JSONDecodeError, AttributeError, UnicodeDecodeError):
            segments = None
        if not isinstance(segments, list):
            raise ValueError(f"{vdir.name}/{transcript} hỏng: không đọc được danh sách segments")
        found.append(vdir.name)
    return found


def apply_chunk_overrides(chunk_cfg, overrides):
    """Ghép tuỳ chọn riêng của biến thể vào cấu hình chunk; khoá dạng dict được gộp, không thay cả khối."""
    merged = dict(chunk_cfg)
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = {**merged[key], **value}
        else:
            merged[key] = value
    return merged


def apply_retrieval_overrides(retrieval_cfg, overrides):
    """Ghép tuỳ chọn `retrieval` riêng của biến thể; khoá dạng dict (như `rerank`) được gộp, không thay cả khối."""
    return apply_chunk_overrides(retrieval_cfg, overrides)


def result_key(name, transcript):
    """Tên kết quả: tên biến thể, thêm ``@<tên bản chép lời>`` khi không dùng ``transcript.json``."""
    if transcript == DEFAULT_TRANSCRIPT:
        return name
    return f"{name}@{transcript[len('transcript.'):-len('.json')]}"


def run_variant(cfg, name, questions, embedder, workdir, relations=False, transcript=DEFAULT_TRANSCRIPT):
    vcfg = copy.deepcopy(cfg)
    key = result_key(name, transcript)
    vdata = Path(workdir) / key
    files, chunk_overrides = VARIANTS[name]
    found = stage_variant(data_dir(cfg), vdata, files, transcript)
    if transcript != DEFAULT_TRANSCRIPT and found[transcript] == 0:
        print(f"[cảnh báo] {key}: chưa video nào có {transcript}, biến thể này sẽ giống '{name}'.")
    for artifact, count in found.items():
        if count == 0 and artifact in REQUIRED_EXTRAS:
            print(f"[cảnh báo] {name}: chưa video nào có {artifact}, biến thể này sẽ giống 'transcript'.")
    if chunk_overrides.get("use_code_text") and found.get(CODE_FILES[0]) == 0:
        print(f"[cảnh báo] {name}: chưa video nào có {CODE_FILES[0]}; chạy trước: vskr code_text --video <id>")
    if chunk_overrides.get("mode") == "slide":
        states_name, groups_name, _kinds = index_mod.slide_files(chunk_overrides["slide_method"])
        needed = groups_name if chunk_overrides["slide_unit"] == "group" else states_name
        if found.get(needed) == 0:
            print(f"[cảnh báo] {name}: chưa video nào có {needed}, biến thể này sẽ giống 'ocr_vlm'.")
    vcfg["paths"]["data_dir"] = str(vdata)
    vcfg["chunk"]["use_screen_text"] = True
    vcfg["chunk"] = apply_chunk_overrides(vcfg["chunk"], chunk_overrides)
    vcfg["retrieval"] = apply_retrieval_overrides(vcfg["retrieval"], RERANK_OFF)
    vcfg["retrieval"] = apply_retrieval_overrides(vcfg["retrieval"], RETRIEVAL_OVERRIDES.get(name, {}))
    vcfg.setdefault("knowledge_graph", {})["extract_relations"] = bool(relations)
    print(f"\n[{key}] dựng index tạm ở {vdata / 'index'}")
    index_mod.build(vcfg, embedder)
    idx = index_mod.load(vcfg)
    retriever = Retriever(idx, embedder, vcfg["retrieval"])
    hits, errors, latency_ms = {}, {}, {}
    if vcfg["retrieval"].get("rerank", {}).get("enabled"):
        try:
            retriever.search(questions[0]["question"], mode="vector", top_k=5)  # nạp model trước, không tính giờ
        except RuntimeError:
            pass  # lỗi của chế độ sẽ được ghi ở vòng dưới
    for mode in MODES:
        try:
            started = time.perf_counter()
            hits[mode] = {q["id"]: retriever.search(q["question"], mode=mode, top_k=5) for q in questions}
            latency_ms[mode] = round((time.perf_counter() - started) * 1000 / len(questions), 1)
        except RuntimeError as exc:
            errors[mode] = str(exc)
            print(f"[cảnh báo] {key}/{mode}: {exc}")
    video_chunks = [c for c in idx.chunks if c.get("video_id")]
    return {
        "label": VARIANT_LABELS[name] + (f" @{key.split('@', 1)[1]}" if "@" in key else ""),
        "files_found": found,
        "chunks": len(idx.chunks),
        "chunks_with_visual_text": sum(1 for c in idx.chunks if VISUAL_MARKER in c["text"]),
        "mean_chunk_s": round(sum(c["end"] - c["start"] for c in video_chunks) / len(video_chunks), 1)
        if video_chunks else 0.0,
        "chunking": dict(Counter((idx.info.get("chunking") or {}).values())),
        "errors": errors,
        "latency_ms_per_question": latency_ms,
        **score_results(questions, hits, k=5),
    }


def run_variants(cfg, questions, variants, embedder, workdir, relations=False, transcripts=(DEFAULT_TRANSCRIPT,)):
    return {result_key(name, transcript): run_variant(cfg, name, questions, embedder, workdir, relations, transcript)
            for name in variants for transcript in transcripts}


def _cell(res, mode, group):
    data = res["summary"].get(mode, {}).get("all") if group == "all" else res["by_evidence"].get(mode, {}).get(group)
    return f"{data['recall_at_5']:.2f} / {data['mrr']:.2f}" if data else "—"


def format_report(results):
    details = next(iter(results.values()))["details"]
    counts = Counter(d["evidence"] for d in details)
    counts["all"] = len(details)
    groups = [g for g in EVIDENCE_TYPES + ("unspecified",) if counts[g]] + ["all"]
    width = max([16] + [len(res["label"]) + 1 for res in results.values()])
    header = f"{'':{width}}" + "".join(f"{GROUP_LABELS[g] + f' ({counts[g]})':>18}" for g in groups)
    lines = ["Recall@5 / MRR theo nơi chứa đáp án (số câu trong ngoặc)."]
    for mode in MODES:
        lines += ["", f"== {mode}{' (mặc định)' if mode == 'hybrid' else ''} ==", header]
        for res in results.values():
            lines.append(f"{res['label']:{width}}" + "".join(f"{_cell(res, mode, g):>18}" for g in groups))
    lines += ["", "Số chunk (có chữ màn hình / tổng), độ dài trung bình của đoạn video, số video chia theo slide:"]
    for res in results.values():
        chunking = res.get("chunking") or {}
        lines.append(f"  {res['label']:{width}} {res['chunks_with_visual_text']} / {res['chunks']}"
                     f" · {res.get('mean_chunk_s', 0):.0f} giây"
                     f" · theo slide {chunking.get('slide', 0)}/{sum(chunking.values())} video")
    lines += ["", "Thời gian tìm kiếm trung bình mỗi câu hỏi (ms, CPU, không tính nạp model):"]
    for res in results.values():
        lat = res.get("latency_ms_per_question") or {}
        lines.append(f"  {res['label']:{width + 2}}" + "".join(f" {m} {lat[m]:.0f}" for m in MODES if m in lat))
    best = Counter()
    for res in results.values():
        for det in res["details"]:
            best[det["id"]] = max([best[det["id"]]] + [m["recall_at_5"] for m in det["methods"].values()])
    never = [d for d in details if best[d["id"]] == 0]
    if never:
        lines += ["", "Câu không chế độ/biến thể nào tìm thấy (nên kiểm tra lại mốc thời gian hoặc câu hỏi):"]
        lines += [f"  {d['id']}: {d['question']}" for d in never]
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--questions", type=Path, help="mặc định: data/eval/questions.jsonl")
    parser.add_argument("--variants", default="transcript,ocr_raw,ocr,ocr_vlm",
                        help=f"danh sách cách nhau bằng dấu phẩy, chọn trong: {', '.join(VARIANTS)}")
    parser.add_argument("--out", type=Path, help="mặc định: data/eval/variants.json")
    parser.add_argument("--transcripts", default=DEFAULT_TRANSCRIPT,
                        help="các bản chép lời cần so, cách nhau bằng dấu phẩy (transcript.json, transcript.<tên>.json)")
    parser.add_argument("--relations", action="store_true", help="gọi Ollama trích quan hệ khi dựng đồ thị")
    parser.add_argument("--keep-tmp", action="store_true", help="giữ lại thư mục index tạm để xem")
    args = parser.parse_args()

    cfg = load_config()
    eval_dir = data_dir(cfg) / "eval"
    questions_path = args.questions or eval_dir / "questions.jsonl"
    if not questions_path.is_file():
        parser.error(f"Không thấy file câu hỏi: {questions_path}")
    questions = read_questions(questions_path)
    if not questions:
        parser.error(f"File câu hỏi rỗng: {questions_path}")
    variants = [v.strip() for v in args.variants.split(",") if v.strip()]
    unknown = [v for v in variants if v not in VARIANTS]
    if unknown or not variants:
        parser.error(f"Biến thể không hợp lệ: {', '.join(unknown) or '(trống)'}")
    try:
        transcripts = parse_transcripts(args.transcripts)
        trial_videos = {t: transcript_videos(data_dir(cfg), t) for t in transcripts if t != DEFAULT_TRANSCRIPT}
    except ValueError as exc:
        parser.error(str(exc))
    if trial_videos and args.out is None:
        # Kết quả bản thử không ghi đè data/eval/variants.json (kết quả đo của bản đang dùng).
        parser.error("đo bản chép lời thử cần --out, ví dụ data/eval/drafts/<file-mới>.json")
    for name, vids in trial_videos.items():
        print(f"{name}: {len(vids)} video có ({', '.join(vids) or 'không video nào'}); video khác dùng transcript.json")
    if not args.relations:
        print("Không gọi Ollama trích quan hệ (thêm --relations để bật); đồ thị chỉ dùng khái niệm và liên kết.")

    from vskr.retrieval.embedder import Embedder

    embedder = Embedder(cfg["embedding"])
    workdir = Path(tempfile.mkdtemp(prefix="vskr-eval-variants-"))
    try:
        results = run_variants(cfg, questions, variants, embedder, workdir, args.relations, transcripts)
    finally:
        embedder.close()
        if args.keep_tmp:
            print(f"Giữ thư mục tạm: {workdir}")
        else:
            shutil.rmtree(workdir, ignore_errors=True)
    print("\n" + format_report(results))
    out = args.out or eval_dir / "variants.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "questions_file": str(questions_path),
        "question_count": len(questions),
        "relations": args.relations,
        "transcripts": transcripts,
        "transcript_videos": trial_videos,
        "embedding": cfg["embedding"].get("model"),
        "variants": results,
    }
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nĐã ghi {out}")


if __name__ == "__main__":
    main()
