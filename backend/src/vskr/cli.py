"""Điểm vào dòng lệnh. Mỗi bước chạy trong tiến trình riêng nên VRAM tự được giải phóng sau mỗi bước."""
import argparse

from .config import load_config


def main():
    """Đọc tham số dòng lệnh và chạy lệnh tương ứng: doctor, ingest, asr, frames, slides, slide_ocr, slide_classify, code_text, chapters, ocr, vlm, index, doc, ask, serve, admin, backup."""
    ap = argparse.ArgumentParser(prog="vskr")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("doctor", help="kiểm tra môi trường")
    p.add_argument("--gpu-test", action="store_true", help="chạy thử faster-whisper thật trên GPU (tải model tiny ~75MB)")
    p.add_argument("--egress", action="store_true", help="chỉ kiểm tường lửa egress: thử UDP/TCP tới đích nội bộ, không gửi dữ liệu; thoát mã 1 nếu chưa chắc bị chặn")
    p = sub.add_parser("ingest", help="tải video/âm thanh từ URL được yt-dlp hỗ trợ")
    p.add_argument("urls", nargs="+")
    p.add_argument("--audio-only", action="store_true", help="chỉ tải audio, bỏ phát hiện phân cảnh")
    p = sub.add_parser("asr", help="nhận dạng giọng nói")
    p.add_argument("--video", action="append", help="video_id (mặc định: tất cả)")
    p.add_argument("--force", action="store_true")
    p.add_argument("--screen-hotwords", action=argparse.BooleanOptionalAction, default=None,
                   help="ép bật/tắt hotwords từ thuật ngữ trên màn hình của video (mặc định theo asr.screen_hotwords)")
    p.add_argument("--out-stem",
                   help="tên file kết quả: transcript (mặc định, lập chỉ mục đọc) hoặc transcript.<tên>, "
                        "ví dụ transcript.thu để thử mà không ghi đè bản chép lời đang dùng")
    p.add_argument("--word-timestamps", action=argparse.BooleanOptionalAction, default=None,
                   help="ép bật/tắt mốc từng từ và chia lại đoạn theo câu (mặc định theo asr.word_timestamps)")
    p.add_argument("--show-hotwords", action="store_true",
                   help="chỉ in thuật ngữ của từng phần rồi thoát: không nạp model, không ghi file")
    p = sub.add_parser("frames", help="trích frame (PySceneDetect + lấy mẫu định kỳ + lọc trùng)")
    p.add_argument("--video", action="append", help="video_id (mặc định: tất cả)")
    p.add_argument("--force", action="store_true")
    p = sub.add_parser("slides", help="dò trạng thái slide (thử nghiệm): ghi slide_states.<cách dò>.json, lập chỉ mục chỉ dùng khi chunk.mode: slide")
    p.add_argument("--video", action="append", help="video_id (mặc định: tất cả)")
    p.add_argument("--method", action="append", choices=["diff", "knn"],
                   help="cách dò, lặp lại để chạy nhiều cách (mặc định: slide_change.method trong models.yaml)")
    p.add_argument("--force", action="store_true")
    p = sub.add_parser("slide_ocr", help="đọc chữ trên ảnh đại diện của từng trạng thái slide và gộp bản dựng dần (thử nghiệm, chạy trong .venv-vlm)")
    p.add_argument("--video", action="append", help="video_id (mặc định: tất cả)")
    p.add_argument("--method", action="append", choices=["diff", "knn"],
                   help="cách dò đã chạy bằng vskr slides, lặp lại được (mặc định: slide_change.method)")
    p.add_argument("--force", action="store_true")
    p = sub.add_parser("slide_classify", help="phân loại ảnh đại diện của nhóm slide: slide/code/terminal/other bằng Qwen2.5-VL (thử nghiệm, chạy trong .venv-vlm, sau slide_ocr)")
    p.add_argument("--video", action="append", help="video_id (mặc định: tất cả)")
    p.add_argument("--method", action="append", choices=["diff", "knn"],
                   help="cách dò đã chạy bằng vskr slides và slide_ocr, lặp lại được (mặc định: slide_change.method)")
    p.add_argument("--force", action="store_true")
    p = sub.add_parser("code_text", help="chép nguyên văn chữ trên màn hình code/terminal bằng Qwen2.5-VL (thử nghiệm, chạy trong .venv-vlm, sau slide_classify)")
    p.add_argument("--video", action="append", help="video_id (mặc định: tất cả)")
    p.add_argument("--method", action="append", choices=["diff", "knn"],
                   help="cách dò đã chạy bằng vskr slides, slide_ocr và slide_classify, lặp lại được (mặc định: slide_change.method)")
    p.add_argument("--force", action="store_true")
    p = sub.add_parser("chapters", help="chia chương video bằng lời giảng + chữ slide (thử nghiệm, kiểu Chapter-Llama): ghi chapters.json; dùng Ollama (GPU), đừng chạy khi đang nạp video")
    p.add_argument("--video", action="append", help="video_id (mặc định: tất cả)")
    p.add_argument("--llm", choices=("auto", "ollama", "gemini"), default="auto",
                   help="auto: Gemini nếu bật, có khoá và video được gửi ra ngoài (public không chủ hoặc admin đã duyệt), không thì Ollama; ollama; gemini: báo lỗi nếu video không được gửi ra ngoài, còn Gemini lỗi hoặc hết lượt thì vẫn quay về Ollama (ghi ở fallback)")
    p.add_argument("--method", choices=("llm", "texttiling"), default="llm",
                   help="llm (mặc định) hoặc texttiling (mốc so sánh không dùng LLM, Hearst 1997)")
    p.add_argument("--out-stem", default="chapters",
                   help="tên file kết quả: chapters (mặc định) hoặc chapters.<tên> để thử mà không ghi đè")
    p = sub.add_parser("ocr", help="đọc chữ trên frame bằng EasyOCR (chạy trong .venv-vlm, xem README)")
    p.add_argument("--video", action="append", help="video_id (mặc định: tất cả)")
    p.add_argument("--force", action="store_true")
    p = sub.add_parser("vlm", help="mô tả sơ đồ/hình bằng VLM, sau OCR (chạy trong .venv-vlm, xem README)")
    p.add_argument("--video", action="append", help="video_id (mặc định: tất cả)")
    p.add_argument("--force", action="store_true")
    sub.add_parser("index", help="chunk + embedding + lưu chỉ mục")
    p = sub.add_parser("doc", help="thêm tài liệu bài giảng và lập chỉ mục")
    p.add_argument("file", help="tệp TXT, MD, RST, PDF hoặc DOCX")
    p = sub.add_parser("ask", help="hỏi thử trên dòng lệnh")
    p.add_argument("question")
    p.add_argument("--mode", choices=["vector", "bm25", "hybrid", "graph", "hybrid_graph"])
    p = sub.add_parser("serve", help="chạy trang demo")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p = sub.add_parser("backup", help="sao lưu thư mục dữ liệu (an toàn khi máy chủ đang chạy) hoặc kiểm tra một bản sao lưu")
    p.add_argument("--dest", help="thư mục đích đã tồn tại, ngoài data/ và ngoài mã nguồn (nên là ổ ngoài)")
    p.add_argument("--include-env", action="store_true", help="chép thêm file .env (chứa bí mật) vào env/.env")
    p.add_argument("--keep", type=int, help="giữ N bản mới nhất do công cụ này tạo trong đích, xoá bản cũ hơn (mặc định: không xoá)")
    p.add_argument("--force", action="store_true", help="vẫn sao lưu khi còn job đang xếp hàng hoặc đang chạy (không nên)")
    p.add_argument("--verify", metavar="DIR", help="kiểm tra hash và integrity_check của một bản sao lưu rồi thoát")
    p = sub.add_parser("admin", help="tiện ích quản trị an toàn")
    admin_sub = p.add_subparsers(dest="admin_cmd", required=True)
    admin_sub.add_parser("hash-password", help="tạo hash argon2id, không ghi mật khẩu vào argv")
    args = ap.parse_args()
    if args.cmd == "admin":
        from getpass import getpass
        from .access.auth import hash_password

        password = getpass("Mật khẩu admin: ")
        confirmation = getpass("Nhập lại mật khẩu: ")
        if password != confirmation:
            ap.error("mật khẩu nhập lại không khớp")
        try:
            print(hash_password(password))
        except (RuntimeError, ValueError) as exc:
            ap.error(str(exc))
        return

    cfg = load_config()

    if args.cmd == "backup":
        import sys

        from . import backup
        from .config import ROOT, data_dir

        try:
            if args.verify:
                ok, lines = backup.verify_backup(args.verify)
                print("\n".join(lines))
                sys.exit(0 if ok else 1)
            if not args.dest:
                ap.error("cần --dest (hoặc --verify DIR)")
            backup.create_backup(data_dir(cfg), args.dest, env_path=ROOT / ".env" if args.include_env else None, keep=args.keep, force=args.force)
        except backup.BackupError as exc:
            print(f"[backup] LỖI: {exc}", file=sys.stderr)
            sys.exit(1)
    elif args.cmd == "doctor":
        from . import doctor

        doctor.main(cfg, gpu_test=args.gpu_test, egress=args.egress)
    elif args.cmd == "ingest":
        from .pipeline.ingest import ingest

        for u in args.urls:
            m = ingest(u, cfg, with_video=not args.audio_only)
            if not args.audio_only:
                from .pipeline.frames import detect_scenes_only

                detected = detect_scenes_only(cfg, m["video_id"])
                print(f"[scenes] {detected['scene_count']} phân cảnh")
            print(f"[ingest] {m['video_id']} | {m['title']} | {m['duration']}s")
    elif args.cmd == "asr":
        from .pipeline import asr
        from .retrieval.index import list_video_ids

        out_stem = args.out_stem or "transcript"
        try:
            asr.check_out_stem(out_stem)
        except ValueError as exc:
            ap.error(str(exc))
        video_ids = args.video or list_video_ids(cfg)
        if args.show_hotwords:
            asr.show_hotwords(cfg, video_ids)
        else:
            asr.run(cfg, video_ids, force=args.force, screen_hotwords=args.screen_hotwords,
                    out_stem=out_stem, word_timestamps=args.word_timestamps)
    elif args.cmd == "chapters":
        from .pipeline import chapters
        from .retrieval.index import list_video_ids

        try:
            chapters.check_out_stem(args.out_stem)
        except ValueError as exc:
            ap.error(str(exc))
        for vid in args.video or list_video_ids(cfg):
            try:
                res = chapters.run(cfg, vid, llm=args.llm, method=args.method, out_stem=args.out_stem)
            except (ValueError, RuntimeError, OSError) as exc:
                print(f"[chapters] {vid}: lỗi: {exc}")
                continue
            note = f" (Gemini không dùng được: {res['fallback']['reason']})" if res["fallback"] else ""
            print(f"[chapters] {vid}: {len(res['chapters'])} chương, {res['llm'] or res['method']}{note}")
    elif args.cmd == "frames":
        from .pipeline import frames
        from .retrieval.index import list_video_ids

        for vid in args.video or list_video_ids(cfg):
            frames.run(cfg, vid, force=args.force)
    elif args.cmd == "slides":
        from .pipeline import slide_change
        from .retrieval.index import list_video_ids

        for vid in args.video or list_video_ids(cfg):
            for method in args.method or [None]:
                slide_change.run(cfg, vid, force=args.force, method=method)
    elif args.cmd in ("slide_ocr", "slide_classify", "code_text"):
        from .pipeline import slide_ocr

        video_ids = args.video
        if not video_ids:
            from .retrieval.index import list_video_ids

            video_ids = list_video_ids(cfg)
        # Tiến trình con trong .venv-vlm được gọi không kèm --method: nó đọc cách dò từ biến môi trường mà
        # run_methods đặt, rồi run_step chạy bước ngay tại chỗ.
        slide_ocr.run_methods(cfg, video_ids, args.method, force=args.force, step=args.cmd)
    elif args.cmd in ("ocr", "vlm"):
        from .pipeline.steps import run_step

        video_ids = args.video
        if not video_ids:
            # Chỉ nạp index (kéo theo numpy/BM25) khi cần; tiến trình con trong .venv-vlm luôn nhận --video.
            from .retrieval.index import list_video_ids

            video_ids = list_video_ids(cfg)
        run_step(cfg, args.cmd, video_ids, force=args.force)
    elif args.cmd == "index":
        from .retrieval import index
        from .retrieval.embedder import Embedder

        emb = Embedder(cfg["embedding"])
        try:
            index.build(cfg, emb)
        finally:
            emb.close()
    elif args.cmd == "doc":
        from .retrieval import index
        from .pipeline.documents import ingest_document
        from .retrieval.embedder import Embedder

        meta = ingest_document(args.file, cfg)
        emb = Embedder(cfg["embedding"])
        try:
            index.build(cfg, emb)
        finally:
            emb.close()
        print(f"[doc] {meta['document_id']} | {meta['title']} | đã lập chỉ mục")
    elif args.cmd == "ask":
        from .service import Service
        from .util import fmt_time

        res = Service(cfg).ask(args.question, mode=args.mode)
        print("\n" + res["answer"] + "\n")
        for s in res["sources"]:
            tag = "" if s["cited"] else " (liên quan, mô hình không dẫn nguồn)"
            print(f"  [{s['n']}] {s['title']} | {s['label']}{tag}\n      {s['link']}")
        print(f"\nthời gian: tìm {res['timing']['retrieve_s']}s, LLM {res['timing']['llm_s']}s, chế độ {res['mode']}")
    elif args.cmd == "serve":
        import uvicorn
        from .access.auth import admin_is_configured, warn_if_unconfigured

        warn_if_unconfigured(host=args.host)
        if args.host == "0.0.0.0" and not admin_is_configured():
            print("Cảnh báo: server bind 0.0.0.0 nhưng xác thực quản trị chưa được cấu hình.")
        from .retrieval.reranker import start_warmup

        start_warmup(load_config())  # nạp sẵn model xếp hạng lại ở luồng nền, không chặn server
        uvicorn.run("vskr.api:app", host=args.host, port=args.port, proxy_headers=False)


if __name__ == "__main__":
    main()
