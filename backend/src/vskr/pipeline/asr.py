"""ASR bằng faster-whisper. Nạp model một lần cho tất cả video rồi giải phóng.

``asr.screen_hotwords`` (mặc định bật): lấy thuật ngữ trên màn hình của chính video (``screen_terms``) làm ``hotwords`` cho
từng phần âm thanh. Kết quả có thể ghi ra ``transcript.<tên>.json`` để so với bản chép lời đang dùng mà không ghi đè.

``asr.word_timestamps`` (mặc định bật): lấy mốc từng từ rồi chia lại đoạn theo câu (``split_words``), vì hotwords làm Whisper
trả đoạn dài hơn nhiều (đo 2026-12-07: trung vị 2,5 → 10 giây, có đoạn 51 giây) nên mốc trích dẫn thô hơn.
"""
import gc
import re
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from ..config import video_dir
from . import screen_terms
from .ingest import probe_duration
from ..util import fmt_time, to_srt, write_json

# Tên file kết quả: "transcript" (bản lập chỉ mục đọc) hoặc "transcript.<tên>" (bản thử, lập chỉ mục không đọc).
_OUT_STEM = re.compile(r"transcript(\.[A-Za-z0-9_-]+)?\Z")


_SENTENCE_END = (".", "?", "!", "…")
_SOFT_BREAK = (",", ";", ":")
_CLOSING = "\"')]}”’»"  # dấu đóng Whisper gắn sau dấu câu ("xong.)", "nói.”")


def _ends_with(text, marks):
    return text.rstrip().rstrip(_CLOSING).endswith(marks)


def _starts_upper(text):
    first = next((ch for ch in text if ch.isalpha()), "")
    return first.isupper()


def split_words(words, max_s):
    """Chia các từ ``[(start, end, chữ)]`` của một đoạn Whisper thành các đoạn ngắn theo câu.

    Cắt sau từ kết thúc bằng dấu chấm, hỏi, than (kể cả có dấu đóng ngoặc, nháy phía sau) khi từ kế tiếp viết hoa, để
    không cắt ở viết tắt ("v.v. là") hay chỗ ngập ngừng ("à... thì"). Câu nào vẫn dài hơn ``max_s`` giây thì cắt tiếp ở
    dấu phẩy (chấm phẩy, hai chấm) gần giữa câu nhất, không có thì ở chỗ ngắt hơi dài nhất giữa hai từ, tới khi mọi
    đoạn ≤ ``max_s`` (trừ đoạn chỉ còn một từ). Đây là cách WhisperX (tách câu) và stable-ts
    (``split_by_punctuation``, ``split_by_gap``) chia lại đoạn bằng mốc từng từ. Trả về ``[(start, end, chữ)]``.
    """
    sentences, current = [], []
    for i, word in enumerate(words):
        current.append(word)
        last = i == len(words) - 1
        if not last and _ends_with(word[2], _SENTENCE_END) and _starts_upper(words[i + 1][2]):
            sentences.append(current)
            current = []
    if current:
        sentences.append(current)
    pieces = [piece for sentence in sentences for piece in _split_long(sentence, max_s)]
    return [(piece[0][0], piece[-1][1], "".join(w[2] for w in piece).strip()) for piece in pieces]


def _split_long(words, max_s):
    """Cắt đôi đệ quy một câu dài hơn ``max_s`` giây (xem ``split_words``)."""
    if len(words) < 2 or words[-1][1] - words[0][0] <= max_s:
        return [words]
    start, end = words[0][0], words[-1][1]
    middle = (start + end) / 2
    cuts = range(len(words) - 1)  # cắt sau từ thứ i
    # Chỉ nhận dấu phẩy khi mỗi bên dài ít nhất 1/4 câu (tự chọn), để "Vâng, …" ở đầu câu không thành mẩu 1 giây.
    margin = (end - start) / 4
    soft = [i for i in cuts if _ends_with(words[i][2], _SOFT_BREAK)
            and words[i][1] - start >= margin and end - words[i + 1][0] >= margin]
    if soft:
        cut = min(soft, key=lambda i: abs(words[i][1] - middle))
    else:
        cut = max(cuts, key=lambda i: (words[i + 1][0] - words[i][1], -abs(words[i][1] - middle)))
    return _split_long(words[:cut + 1], max_s) + _split_long(words[cut + 1:], max_s)


def _part_bounds(duration, part_duration):
    """Các phần ``(bắt_đầu, độ_dài)`` giây mà ASR nhận dạng riêng, phủ ``[0, duration]``."""
    if duration <= part_duration:
        return [(0.0, duration)]
    bounds, start = [], 0.0
    while start < duration:
        length = min(part_duration, duration - start)
        bounds.append((start, length))
        start += length
    return bounds


@contextmanager
def _audio_parts(audio_path, duration, part_duration, temp_root):
    """Cắt audio thành các file WAV có độ dài giới hạn, kèm vị trí bắt đầu của mỗi phần trong audio gốc."""
    if duration <= part_duration:
        yield [(0.0, Path(audio_path), duration)]
        return

    with tempfile.TemporaryDirectory(prefix="asr-parts-", dir=temp_root) as temp_dir:
        parts = []
        for part_number, (start, length) in enumerate(_part_bounds(duration, part_duration)):
            part_path = Path(temp_dir) / f"part-{part_number:04d}.wav"
            proc = subprocess.run(
                [
                    "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                    "-protocol_whitelist", "file,pipe", "-ss", f"{start:.3f}", "-i", str(audio_path), "-t", f"{length:.3f}",
                    "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(part_path),
                ],
                capture_output=True,
                text=True,
                timeout=1800,
            )
            if proc.returncode != 0 or not part_path.is_file():
                raise RuntimeError(f"ffmpeg không thể cắt audio phần {part_number + 1}: {proc.stderr[-800:]}")
            parts.append((start, part_path, length))
        yield parts


def check_out_stem(out_stem):
    """Báo ``ValueError`` nếu ``out_stem`` không phải ``transcript`` hoặc ``transcript.<tên>`` (chữ, số, _ hoặc -)."""
    if not _OUT_STEM.match(out_stem):
        raise ValueError(f"tên file kết quả phải là transcript hoặc transcript.<tên> (chữ, số, _ hoặc -), nhận {out_stem!r}")


def _token_counter(model_name, model=None):
    """Hàm đếm token như faster-whisper đếm ``hotwords`` (thêm dấu cách đầu, không token đặc biệt).

    Dùng tokenizer của ``model`` đã nạp; chưa nạp model (xem trước) thì đọc ``tokenizer.json`` của model trong bộ đệm
    HF, không tải gì. Không đọc được thì dùng ước lượng ``screen_terms.approx_tokens``.
    """
    tokenizer = getattr(model, "hf_tokenizer", None)
    if tokenizer is None:
        try:
            import tokenizers
            from faster_whisper.utils import download_model

            path = Path(download_model(model_name, local_files_only=True)) / "tokenizer.json"
            tokenizer = tokenizers.Tokenizer.from_file(str(path))
        except Exception as exc:  # thiếu gói, model chưa tải về, file hỏng: chỉ ảnh hưởng tới số đếm khi xem trước
            print(f"[asr] không đọc được tokenizer của Whisper ({exc.__class__.__name__}), đếm token theo ước lượng")
            return screen_terms.approx_tokens
    return lambda text: len(tokenizer.encode(" " + text.strip(), add_special_tokens=False).ids)


def _hotword_parts(cfg, video_id, bounds, count_tokens):
    """Thuật ngữ trên màn hình cho từng phần ``(bắt_đầu, độ_dài)``; ``None`` nếu video chưa có chữ màn hình.

    ``initial_prompt`` cũng nằm trong prompt ở cửa sổ đầu của mỗi phần, nên số token của nó được trừ khỏi
    ``asr.hotwords_max_tokens`` để tổng prompt không lấn chỗ của lời chép.
    """
    a = cfg["asr"]
    sources = screen_terms.load_sources(cfg, video_id)
    if not sources:
        return None
    prompt = (a.get("initial_prompt") or "").strip()
    budget = int(a["hotwords_max_tokens"]) - (count_tokens(prompt) if prompt else 0)
    return [screen_terms.part_terms(sources, start, start + length, int(a["hotwords_max_terms"]), budget, count_tokens)
            for start, length in bounds]


def show_hotwords(cfg, video_ids):
    """In thuật ngữ sẽ dùng làm ``hotwords`` cho từng phần của mỗi video; không nạp model, không ghi file."""
    a = cfg["asr"]
    if not a["screen_hotwords"]:
        print("[asr] asr.screen_hotwords đang tắt: chạy thật cần bật cấu hình hoặc thêm --screen-hotwords")
    count_tokens = _token_counter(a["model"])
    part_duration = max(60, int(a.get("segment_duration_s", 900)))
    for vid in video_ids:
        audio_path = video_dir(cfg, vid) / "audio.wav"
        if not audio_path.exists():
            print(f"[asr] {vid}: thiếu audio.wav")
            continue
        bounds = _part_bounds(probe_duration(audio_path), part_duration)
        parts = _hotword_parts(cfg, vid, bounds, count_tokens)
        if parts is None:
            print(f"[asr] {vid}: chưa có chữ màn hình (screen_text.json, code_text), không có hotwords")
            continue
        for (start, length), terms in zip(bounds, parts):
            joined = ", ".join(terms)
            print(f"[asr] {vid} {fmt_time(start)}–{fmt_time(start + length)}: {len(terms)} thuật ngữ, "
                  f"{count_tokens(joined) if terms else 0} token: {joined}")


def run(cfg, video_ids, force=False, progress=None, screen_hotwords=None, out_stem="transcript", word_timestamps=None):
    """Nhận dạng giọng nói cho các video chưa có ``<out_stem>.json`` (mọi video nếu ``force``).

    Nạp model faster-whisper một lần cho cả lượt, nhận dạng theo từng phần ``asr.segment_duration_s``
    giây nhưng giữ mốc thời gian theo video gốc, ghi ``<out_stem>.json``, ``.txt`` và ``.srt`` rồi
    giải phóng VRAM. ``progress(video_id, phần, tổng_số_phần, bắt_đầu, kết_thúc)`` được gọi trước
    mỗi phần.

    ``screen_hotwords`` (``None`` thì theo ``asr.screen_hotwords``): mỗi phần nhận thuật ngữ trên màn hình trong phần
    đó làm ``hotwords``; video chưa có chữ màn hình thì chạy như thường. ``out_stem`` là ``transcript`` hoặc
    ``transcript.<tên>``; lập chỉ mục chỉ đọc ``transcript.json``.

    ``word_timestamps`` (``None`` thì theo ``asr.word_timestamps``): lấy mốc từng từ và chia lại mỗi đoạn theo câu, tối
    đa khoảng ``asr.split_max_s`` giây (``split_words``).
    """
    check_out_stem(out_stem)
    a = cfg["asr"]
    use_terms = bool(a["screen_hotwords"] if screen_hotwords is None else screen_hotwords)
    use_words = bool(a["word_timestamps"] if word_timestamps is None else word_timestamps)
    split_max_s = float(a["split_max_s"]) if use_words else None
    todo = []
    for vid in video_ids:
        vdir = video_dir(cfg, vid)
        if (vdir / f"{out_stem}.json").exists() and not force:
            print(f"[asr] bỏ qua {vid} (đã có {out_stem}.json, dùng --force để chạy lại)")
            continue
        if not (vdir / "audio.wav").exists():
            print(f"[asr] {vid}: thiếu audio.wav, hãy chạy ingest trước")
            continue
        todo.append(vid)
    if not todo:
        return

    if a.get("unload_ollama_first", True):
        from ..qa import unload_all_ollama

        if unload_all_ollama(cfg):
            print("[asr] đã yêu cầu Ollama nhả model khỏi VRAM")

    from faster_whisper import WhisperModel

    model = WhisperModel(a["model"], device=a["device"], compute_type=a["compute_type"])
    count_tokens = _token_counter(a["model"], model) if use_terms else None
    try:
        for vid in todo:
            vdir = video_dir(cfg, vid)
            t0 = time.time()
            out = []
            audio_path = vdir / "audio.wav"
            audio_duration = probe_duration(audio_path)
            part_duration = max(60, int(a.get("segment_duration_s", 900)))
            detected_info = None
            hotword_parts = None
            if use_terms:
                hotword_parts = _hotword_parts(cfg, vid, _part_bounds(audio_duration, part_duration), count_tokens)
                if hotword_parts is None:
                    print(f"[asr] {vid}: chưa có chữ màn hình (screen_text.json, code_text), chạy không có hotwords")
            used_hotwords = []
            with _audio_parts(audio_path, audio_duration, part_duration, vdir) as parts:
                for part_index, (offset, part_path, part_length) in enumerate(parts, 1):
                    if progress:
                        progress(vid, part_index, len(parts), offset, offset + part_length)
                    terms = hotword_parts[part_index - 1] if hotword_parts else []
                    if use_terms:
                        used_hotwords.append({"start": round(offset, 2), "end": round(offset + part_length, 2),
                                              "terms": terms})
                    segments, info = model.transcribe(
                        str(part_path),
                        language=a.get("language"),
                        vad_filter=a.get("vad_filter", True),
                        beam_size=a.get("beam_size", 5),
                        condition_on_previous_text=a.get("condition_on_previous_text", False),
                        initial_prompt=a.get("initial_prompt") or None,
                        hotwords=", ".join(terms) or None,
                        word_timestamps=use_words,
                    )
                    if detected_info is None:
                        detected_info = info
                    for s in segments:
                        if use_words and s.words:
                            pieces = split_words([(w.start, w.end, w.word) for w in s.words], split_max_s)
                        else:
                            pieces = [(s.start, s.end, s.text)]
                        # Mẩu chia lại mang avg_logprob / no_speech_prob của cả đoạn Whisper gốc.
                        for start, end, text in pieces:
                            if not text.strip():
                                continue
                            out.append(
                                {
                                    "id": len(out),
                                    "start": round(offset + start, 2),
                                    "end": round(offset + end, 2),
                                    "text": text.strip(),
                                    "avg_logprob": round(s.avg_logprob, 3),
                                    "no_speech_prob": round(s.no_speech_prob, 3),
                                }
                            )
            elapsed = time.time() - t0
            dur = audio_duration
            info = detected_info
            write_json(
                vdir / f"{out_stem}.json",
                {
                    "video_id": vid,
                    "engine": a.get("engine", "faster-whisper"),
                    "model": a["model"],
                    "compute_type": a["compute_type"],
                    "language": a.get("language"),
                    "detected_language": getattr(info, "language", None),
                    "language_probability": round(float(getattr(info, "language_probability", 0) or 0), 3),
                    "vad_filter": a.get("vad_filter", True),
                    "initial_prompt": a.get("initial_prompt") or "",
                    "screen_hotwords": use_terms,
                    "hotwords": used_hotwords,
                    "word_timestamps": use_words,
                    "split_max_s": split_max_s,
                    "audio_duration_s": dur,
                    "part_duration_s": part_duration,
                    "parts_processed": max(1, (int(dur) + part_duration - 1) // part_duration),
                    "elapsed_s": round(elapsed, 1),
                    "realtime_factor": round(elapsed / dur, 3) if dur else None,
                    "segments": out,
                },
            )
            with open(vdir / f"{out_stem}.txt", "w", encoding="utf-8") as f:
                for s in out:
                    f.write(f"[{fmt_time(s['start'])}] {s['text']}\n")
            with open(vdir / f"{out_stem}.srt", "w", encoding="utf-8") as f:
                f.write(to_srt(out))
            print(f"[asr] {vid}: {len(out)} đoạn, {elapsed:.0f}s xử lý cho {dur:.0f}s âm thanh → {out_stem}.json")
    finally:
        del model
        gc.collect()
        try:
            import torch

            torch.cuda.empty_cache()
        except Exception:
            pass
