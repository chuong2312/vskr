"""Lọc chữ rác khỏi kết quả OCR trước khi lập chỉ mục; screen_text.json gốc giữ nguyên.

Đo trên video thật: menu/thanh công cụ của phần mềm (pgAdmin), watermark kênh và thanh trạng thái
lặp lại ở gần như mọi frame, nằm ở mép trên/dưới màn hình, làm loãng từ khóa của mọi đoạn. OCR đọc
chúng hơi khác nhau mỗi frame ("WECOMMIT.COM.VN" / "WECOMMIT COMVN"), nên đếm theo TỪ chứ không theo
cả dòng: một dòng là rác nếu phần lớn từ của nó có mặt ở nhiều frame (đã lọc trùng dHash, nên một
slide chiếu lâu chỉ còn vài frame) và nó nằm ở mép màn hình.

Tuỳ chọn ``persistent_ratio`` (mặc định tắt) bỏ thêm dòng ở bất kỳ vị trí nào khi phần lớn từ của nó có
mặt ở ít nhất tỉ lệ frame đó: watermark lọt vào giữa màn hình, nhãn cố định của khung phần mềm.

Ngoài ra bỏ dòng có dãy số dài: thường là mã số sinh viên trong khung chat họp trực tuyến.
"""
import bisect
import re
from pathlib import Path

from ..util import read_json

_TOKEN = re.compile(r"\w+")
_LONG_NUMBER = re.compile(r"\d{9,}")

DEFAULTS = {
    "enabled": True,
    "frequent_ratio": 0.3,
    "frequent_share": 0.6,
    "top_band": 0.25,
    "bottom_band": 0.1,
    "min_frames": 20,
    "drop_long_numbers": True,
    "persistent_ratio": None,
    "collapse_repeats": False,
}


def collapse_repeated_ngrams(text, max_n=8, min_repeats=4):
    """Gộp các cụm 1..``max_n`` từ bị lặp vòng liên tiếp từ ``min_repeats`` lần trở lên về 1 lần.

    Token đơn (``n == 1``) không chứa chữ cái (chữ số, dấu câu như ``0`` hay ``--``) yêu cầu lặp tối thiểu
    ``max(6, min_repeats)`` lần liên tiếp để không làm hỏng CSS ``margin: 0 0 0 0;`` hoặc dãy số hợp lệ,
    đồng thời vẫn thu gọn được lỗi lặp vòng hàng chục/trăm lần của VLM (``"0 0 0 ..."``, ``"| | | ..."``, ``"Aa Aa ..."``).
    """
    if not text or not text.strip() or max_n < 1:
        return text
    base_repeats = max(2, int(min_repeats))
    out_lines = []
    for line in text.split("\n"):
        words = line.split()
        if len(words) < base_repeats:
            out_lines.append(line)
            continue
        line_changed = False
        changed = True
        while changed:
            changed = False
            upper_n = min(max_n, len(words) // base_repeats)
            for n in range(1, upper_n + 1):
                collapsed = []
                i = 0
                while i < len(words):
                    ngram = words[i:i + n]
                    if len(ngram) == n:
                        needed = (
                            max(6, base_repeats)
                            if (n == 1 and not any(ch.isalpha() for ch in ngram[0]))
                            else base_repeats
                        )
                        repeats = 1
                        while (
                            i + (repeats + 1) * n <= len(words)
                            and words[i + repeats * n:i + (repeats + 1) * n] == ngram
                        ):
                            repeats += 1
                        if repeats >= needed:
                            collapsed.extend(ngram)
                            i += repeats * n
                            changed = True
                            line_changed = True
                            continue
                    collapsed.append(words[i])
                    i += 1
                words = collapsed
        out_lines.append(" ".join(words) if line_changed else line)
    return "\n".join(out_lines)


def _tokens(text):
    return {t for t in _TOKEN.findall(text.lower()) if len(t) >= 2 and not t.isdigit()}


def _frames_covered(row, frame_times):
    """Chỉ số các frame mà dòng (đã gộp qua merge_runs thành khoảng start–end) có mặt."""
    lo = bisect.bisect_left(frame_times, row["start"] - 1e-6)
    hi = bisect.bisect_right(frame_times, row["end"] + 1e-6)
    return range(lo, hi)


def _y_center(box):
    ys = [point[1] for point in box]
    return (min(ys) + max(ys)) / 2


def frame_height(rows, frame_size=None):
    """Chiều cao frame: lấy từ ocr_info nếu có, không thì ước lượng bằng mép dưới thấp nhất của chữ."""
    if frame_size and len(frame_size) == 2 and frame_size[1]:
        return float(frame_size[1])
    bottoms = [max(point[1] for point in row["box"]) for row in rows if row.get("box")]
    return max(bottoms) if bottoms else None


def filter_screen_text(rows, frame_times, height, options=None):
    """Trả về (các dòng giữ lại, thống kê). rows là screen_text.json; frame_times là t của các frame đã OCR."""
    opts = {**DEFAULTS, **(options or {})}
    stats = {"rows": len(rows), "kept": len(rows), "boilerplate": 0, "long_number": 0, "persistent": 0}
    if not opts["enabled"] or not rows:
        return list(rows), stats
    times = sorted(frame_times)
    use_frequency = len(times) >= int(opts["min_frames"]) and bool(height)
    ratio = {}
    if use_frequency:
        token_frames = {}
        for row in rows:
            covered = _frames_covered(row, times)
            for token in _tokens(row["text"]):
                token_frames.setdefault(token, set()).update(covered)
        ratio = {token: len(frames) / len(times) for token, frames in token_frames.items()}
    kept = []
    for row in rows:
        if opts["drop_long_numbers"] and _LONG_NUMBER.search(row["text"]):
            stats["long_number"] += 1
            continue
        if use_frequency and row.get("box"):
            tokens = _tokens(row["text"])
            if tokens:
                share = sum(ratio.get(t, 0.0) >= opts["frequent_ratio"] for t in tokens) / len(tokens)
                y = _y_center(row["box"]) / height
                at_edge = y <= opts["top_band"] or y >= 1 - opts["bottom_band"]
                if share >= opts["frequent_share"] and at_edge:
                    stats["boilerplate"] += 1
                    continue
                persistent = opts["persistent_ratio"]
                if persistent and sum(ratio.get(t, 0.0) >= persistent for t in tokens) / len(tokens) >= opts["frequent_share"]:
                    stats["persistent"] += 1
                    continue
        if opts.get("collapse_repeats") and row.get("type") in ("code", "caption"):
            collapsed = collapse_repeated_ngrams(row["text"])
            if collapsed != row["text"]:
                row = {**row, "text": collapsed}
        kept.append(row)
    stats["kept"] = len(kept)
    return kept, stats


def load_screen_text(vdir, options):
    """Đọc ``screen_text.json`` của một video rồi lọc chữ rác bằng ``filter_screen_text``; file gốc không bị sửa.

    Trả về (các dòng giữ lại, thống kê); chưa có ``screen_text.json`` thì trả về danh sách rỗng và ``None``.
    """
    path = Path(vdir) / "screen_text.json"
    if not path.is_file():
        return [], None
    rows = read_json(path)
    info_path = Path(vdir) / "ocr_info.json"
    info = read_json(info_path) if info_path.is_file() else {}
    frame_times = [frame["t"] for frame in info.get("frames", [])]
    return filter_screen_text(rows, frame_times, frame_height(rows, info.get("frame_size")), options)
