"""Đọc mốc thời gian trong câu hỏi và liệt kê các khoảng màn hình code của một video.

Hàm thuần, không dùng chỉ mục hay mô hình. Chỉ ``Service.ask`` gọi khi người hỏi đang chọn đúng một video.

Các dạng được nhận: ``mm:ss`` (``36:59``), ``h:mm:ss`` (``1:04:48``), ``phút 37``, ``phút 37 giây 20``,
``37 phút 20 giây``. Hai mốc nối bằng ``đến``/``tới``/``-``/``–``/``—``/``→`` (có thể kèm ``đoạn``,
``phút``, ``mốc``, ``lúc``) tạo thành khoảng; khoảng ghi ngược thì được đổi chỗ. Dạng rút gọn ``phút 5 đến 10``,
``phút 37 - 40`` (số sau từ nối hiểu là phút) cũng là khoảng. Phần thập phân của giây (``1:23:45.5``) bị bỏ.

Rủi ro nhận nhầm (đã tính):
- ``1:1 mapping``, ``tỉ lệ 3:4``: không nhận, vì phần sau dấu ``:`` phải đủ hai chữ số.
- ``tỉ lệ 16:09``, ``10:30 sáng``, ``lúc 08:00`` (giờ trong ngày): bị nhận như mốc video. Bù lại, mốc đứng đơn
  độc vượt độ dài video bị bỏ qua (xem ``Service.ask``), nên chỉ sai khi con số tình cờ nằm trong video.
- Hai mốc không nối bằng từ khoảng (``so sánh 10:00 và 20:00``): bỏ qua cả hai, giữ hành vi cũ.
- ``37 phút`` đứng một mình (``mất 5 phút``) không được nhận; phải có ``phút N`` hoặc ``N phút M giây``.
- Khoảng rút gọn: số sau từ nối luôn hiểu là phút, nên ``phút 1 - 2 người`` thành khoảng phút 1–2 và ``phút 5 đến 100
  người`` thành 5–100 phút (kẹp về cuối video). Không nhận khi số dính ``%``, dính chữ (``10s``) hoặc theo sau là ``giây``.
"""
import re
from dataclasses import dataclass

from ..config import video_dir
from ..util import fmt_time, read_json

_CLOCK = r"(?<![\d:.])(\d{1,3}):(\d{2})(?::(\d{2}))?(?:\.\d+)?(?!\d|:\d)"
_MINUTE_FIRST = r"\bphút\s+(?:thứ\s+)?(\d{1,3})(?:\s*(?:giây|s)\s*(\d{1,2})|\b)(?!\d|:\d)"
_MINUTE_SECOND = r"(?<![\d:.])(\d{1,3})\s*phút\s*(\d{1,2})\s*giây\b"
_MENTION = re.compile(f"{_CLOCK}|{_MINUTE_SECOND}|{_MINUTE_FIRST}", re.IGNORECASE)
_CONNECTOR = re.compile(
    r"\s*[:,;]?\s*(?:đến|tới|[-–—→])\s*(?:đoạn|phút|mốc|lúc|giây)?\s*", re.IGNORECASE
)
# Số phút trần đứng sau ``phút N`` + từ nối (``phút 5 đến 10``); không nhận khi là giây, mốc ``mm:ss``, phần trăm
# hoặc dính chữ (``10%``, ``10s``).
_BARE_MINUTES = re.compile(r"(\d{1,3})(?!\d|[.,:]\d|\s*giây|%|[^\W\d_])(?:\s*phút\b)?", re.IGNORECASE)
_LEAD_WORDS = re.compile(r"(?:\b(?:tại|từ|lúc|ở|vào|khoảng|đoạn|mốc|trong)\s+)+$", re.IGNORECASE)


@dataclass(frozen=True)
class TimeQuery:
    """Mốc đọc được: ``start`` (giây), ``end`` (``None`` nếu là một mốc), ``rest`` là câu hỏi đã bỏ phần mốc."""
    start: float
    end: float | None
    rest: str


def _seconds(match):
    """Đổi một lần khớp ``_MENTION`` ra số giây; ``None`` nếu số không hợp lệ (ví dụ ``12:75``)."""
    g = match.groups()
    if g[0] is not None:  # mm:ss hoặc h:mm:ss
        first, second, third = int(g[0]), int(g[1]), g[2]
        if third is None:
            return first * 60 + second if second < 60 else None
        return first * 3600 + second * 60 + int(third) if second < 60 and int(third) < 60 else None
    if g[3] is not None:  # N phút M giây
        return int(g[3]) * 60 + int(g[4]) if int(g[4]) < 60 else None
    return int(g[5]) * 60 + (int(g[6]) if g[6] is not None else 0) if (g[6] is None or int(g[6]) < 60) else None


def parse_time_query(question):
    """Đọc mốc hoặc khoảng trong ``question``; trả ``TimeQuery`` hoặc ``None`` nếu không có.

    ``rest`` là câu hỏi sau khi bỏ phần mốc (kèm các từ đứng trước như ``Tại``, ``từ``) và dấu câu thừa ở đầu; nếu
    không còn gì thì ``rest`` là chính câu hỏi gốc để vẫn có chữ mà xếp hạng.
    """
    mentions = [(m, _seconds(m)) for m in _MENTION.finditer(question)]
    mentions = [(m, s) for m, s in mentions if s is not None]
    if not mentions or len(mentions) > 2:
        return None
    first, first_s = mentions[0]
    end_s, last_end = None, first.end()
    if len(mentions) == 2:
        last, last_s = mentions[1]
        if not _CONNECTOR.fullmatch(question[first.end():last.start()]):
            return None
        end_s, last_end = last_s, last.end()
    elif first.group(6) is not None and first.group(7) is None:  # "phút N" + từ nối + số phút trần
        connector = _CONNECTOR.match(question, first.end())
        bare = _BARE_MINUTES.match(question, connector.end()) if connector else None
        if bare:
            end_s, last_end = int(bare.group(1)) * 60, bare.end()
    if end_s is None:
        start, end = first_s, None
    else:
        start, end = sorted((first_s, end_s))
    head = question[:first.start()]
    lead = _LEAD_WORDS.search(head)
    head = head[:lead.start()] if lead else head
    rest = (head + " " + question[last_end:]).strip()
    rest = re.sub(r"^[\s:,;.\-–—]+", "", rest)
    rest = re.sub(r"\s+", " ", rest).strip()
    return TimeQuery(float(start), None if end is None else float(end), rest or question.strip())


def _code_rows(cfg, video_id):
    """Các khoảng ``(start, end)`` là màn hình code/terminal của video; rỗng nếu chưa có dữ liệu."""
    method = cfg["chunk"].get("code_text_method")
    if not method:
        return []
    vdir = video_dir(cfg, video_id)
    code_file = vdir / f"code_text.{method}.json"
    if code_file.is_file():
        rows = read_json(code_file).get("rows", [])
        return [(float(r["start"]), float(r["end"])) for r in rows if r.get("text")]
    kinds_file, groups_file = vdir / f"slide_kinds.{method}.json", vdir / f"slide_groups.{method}.json"
    if not (kinds_file.is_file() and groups_file.is_file()):
        return []
    labels = set(cfg["code_text"]["labels"])
    code_ids = {g["group_id"] for g in read_json(kinds_file).get("groups", []) if g.get("label") in labels}
    return [(float(g["start"]), float(g["end"])) for g in read_json(groups_file).get("groups", [])
            if g["id"] in code_ids]


def code_screen_ranges(cfg, video_id, start, end, max_ranges):
    """Các khoảng màn hình code giao với ``[start, end]``, đã cắt vào khoảng, gộp khoảng sát nhau (cách ≤ 2 giây).

    Nhiều hơn ``max_ranges`` khoảng thì chọn ``max_ranges`` khoảng rải đều theo thời gian (không chỉ lấy phần đầu).
    Trả về ``[(a, b), ...]`` theo thời gian; rỗng khi không có dữ liệu.
    """
    merged = []
    for a, b in sorted(_code_rows(cfg, video_id)):
        a, b = max(a, start), min(b, end)
        if b <= a:
            continue
        if merged and a - merged[-1][1] <= 2:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    if len(merged) > max_ranges:
        last = len(merged) - 1
        merged = [merged[round(n * last / (max_ranges - 1))] if max_ranges > 1 else merged[last // 2]
                  for n in range(max_ranges)]
    return [(a, b) for a, b in merged]


def format_ranges(ranges):
    """``[(2322, 2350)]`` thành ``"38:42–39:10"``, các khoảng cách nhau bằng dấu phẩy."""
    return ", ".join(f"{fmt_time(a)}–{fmt_time(b)}" for a, b in ranges)


_OVERVIEW_PATTERNS = (
    # Yêu cầu tóm tắt toàn bài giảng / video / từng phần (không khớp các câu hỏi chi tiết như "tóm tắt hàm sigmoid").
    re.compile(
        r"\btóm\s+tắt(?:\s+lại)?(?:\s+toàn\s+bộ)?\s+(?:nội\s+dung(?:\s+chính)?|bài(?:\s*(?:giảng|học|này))?|video(?:\s+này)?|các\s+phần|từng\s+phần)\b",
        re.IGNORECASE,
    ),
    re.compile(r"^\s*tóm\s+tắt(?:\s+(?:giúp|cho)(?:\s+(?:tôi|mình|em))?)?\s*[.?!]*$", re.IGNORECASE),
    # Tổng quan / từ khoá tiếng Anh về tóm tắt tổng thể bài giảng.
    re.compile(r"\btổng\s+quan\b|\b(?:overview|summari[sz]e|summary)\b", re.IGNORECASE),
    # Ý chính, nội dung chính, khái niệm quan trọng nhất, chương/phần chính.
    re.compile(
        r"\b(?:ý|nội\s+dung|chủ\s+đề|điểm|khái\s+niệm|kiến\s+thức|mục)\s+"
        r"(?:chính|trọng\s+tâm|cốt\s+lõi|chủ\s+yếu|tổng\s+quát|quan\s+trọng(?:\s+nhất)?)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(?:khái\s+niệm|kiến\s+thức|phần|chủ\s+đề|điều)\s+quan\s+trọng\s+nhất\b", re.IGNORECASE),
    re.compile(r"\b(?:các\s+|những\s+)?(?:chương|phần|mục)\s+(?:chính|lớn)\b", re.IGNORECASE),
    re.compile(
        r"\b(?:bố\s+cục|cấu\s+trúc|dàn\s+ý)\s+(?:của\s+)?(?:bài(?:\s*(?:giảng|học|này))?|video(?:\s+này)?)\b",
        re.IGNORECASE,
    ),
    # Bài giảng / video nói về gì, gồm những phần nào, học được gì.
    re.compile(
        r"\b(?:bài(?:\s*(?:giảng|học|này))|video(?:\s+này)?|buổi\s+học)\s+"
        r"(?:nói|giảng|dạy|trình\s+bày|đề\s+cập|xoay\s+quanh|hướng\s+dẫn|bàn|giới\s+thiệu)\s+"
        r"(?:về\s+)?(?:gì|những\s+gì|cái\s+gì|nội\s+dung\s+gì)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:bài(?:\s*(?:giảng|học|này))|video(?:\s+này)?)\s+(?:có|gồm)\s+"
        r"(?:những\s+)?(?:nội\s+dung|phần|chương|mục|ý)\s+(?:nào|gì)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:học|rút\s+ra|nắm)\s+được\s+(?:gì|những\s+gì)\s+(?:từ|qua|trong)\s+"
        r"(?:bài(?:\s*(?:giảng|học|này))?|video(?:\s+này)?)\b",
        re.IGNORECASE,
    ),
    # Câu hỏi tổng quan tiếng Anh.
    re.compile(
        r"\bwhat\s+(?:is|does)\s+(?:this\s+)?(?:lecture|video|lesson|talk)\s+(?:about|cover)\b"
        r"|\b(?:main|key)\s+(?:topics?|points?|ideas?|concepts?|takeaways?)\b",
        re.IGNORECASE,
    ),
)


def is_overview_query(question):
    """``True`` nếu ``question`` là câu hỏi tổng quan toàn bài giảng (tiếng Việt/Anh) và không có mốc thời gian.

    Không nhận nhầm các câu hỏi định nghĩa hoặc thao tác cụ thể như "Hàm sigmoid là gì?", "psql là gì?",
    "cách tạo tablespace".
    """
    if not isinstance(question, str):
        return False
    normalized = " ".join(question.split())
    if not normalized or parse_time_query(normalized) is not None:
        return False
    return any(pattern.search(normalized) for pattern in _OVERVIEW_PATTERNS)
