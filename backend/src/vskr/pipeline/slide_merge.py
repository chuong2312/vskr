"""Gộp các trạng thái slide là bản dựng dần của cùng một slide, dựa trên chữ OCR. Hàm thuần, có test.

Theo Yang và Meinel, "Automated Extraction of Lecture Outlines from Lecture Videos" (CSEDU 2012): khung
sau vẫn là cùng slide nếu **dòng chữ đầu và dòng chữ cuối** của khung trước vẫn tìm thấy ở khung sau; khi
các dòng đó không còn (hoặc tiêu đề, thường là dòng đầu, đổi) thì là slide mới. Bước dò điểm ảnh
(``slide_change``) bắt mọi lần thêm nội dung; bước này nối các lần đó thành một nhóm.

Phần tự chọn, không có trong bài (cần đo bằng nhãn):
- So dòng sau khi chuẩn hoá (NFC, chữ thường, gộp khoảng trắng): khớp khi dòng sau bắt đầu bằng dòng
  trước (dòng code đang gõ dở; chỉ khi dòng trước dài ≥ 8 ký tự) hoặc ``difflib`` ratio ≥ ``line_match`` (chịu lỗi OCR; psc2code cũng sửa
  lỗi OCR bằng edit distance nhưng không nêu ngưỡng). Giới hạn: hai dòng chỉ khác vài ký tự ("Ví dụ 1",
  "Ví dụ 2") bị coi là một, nên hai slide chỉ khác số thứ tự có thể bị gộp.
- Bỏ dòng "khung cố định" trước khi chọn dòng đầu/cuối: dòng có mặt ở ≥ ``chrome_ratio`` số trạng thái
  có chữ (thanh tiêu đề trình duyệt, logo, đồng hồ), chỉ xét khi video có ít nhất 10 trạng thái có chữ
  (ít hơn thì một slide dựng qua vài bước cũng chiếm quá nửa); và dòng ngắn hơn 3 ký tự.
- Bài không nói giữ khung nào; ở đây ảnh đại diện của nhóm là trạng thái **cuối** (đầy đủ nhất), và
  nhóm vẫn ghi lại mọi bước (``state_ids``) để không mất thông tin "thêm nội dung".

Trạng thái trống hoặc không đọc được chữ thì không so được, nên luôn đứng thành nhóm riêng.
"""
import re
import unicodedata
from difflib import SequenceMatcher

MERGE_KEYS = ("line_match", "chrome_ratio")
_MIN_LINE_CHARS = 3
_MIN_STATES_FOR_CHROME = 10
# Chỉ cho khớp kiểu "dòng sau bắt đầu bằng dòng trước" khi dòng trước đủ dài; nếu không, tiêu đề ngắn như
# "Bài" hay "SQL" sẽ khớp với mọi dòng bắt đầu như vậy ở slide khác.
_MIN_PREFIX_CHARS = 8


def normalize(text):
    """Chuẩn hoá một dòng chữ để so: NFC, chữ thường, gộp khoảng trắng."""
    text = unicodedata.normalize("NFC", str(text)).casefold()
    return re.sub(r"\s+", " ", text).strip()


def line_found(line, lines, threshold):
    """``line`` có xuất hiện trong ``lines`` không: trùng đầu dòng (đang gõ dở) hoặc giống ít nhất ``threshold``."""
    for other in lines:
        if len(line) >= _MIN_PREFIX_CHARS and other.startswith(line):
            return True
        if SequenceMatcher(None, line, other).ratio() >= threshold:
            return True
    return False


def chrome_lines(texts, ratio):
    """Các dòng có mặt ở ≥ ``ratio`` số trạng thái có chữ (khung cố định); cần ít nhất 10 trạng thái để xét."""
    with_text = [set(lines) for lines in texts if lines]
    if len(with_text) < _MIN_STATES_FOR_CHROME:
        return set()
    counts = {}
    for lines in with_text:
        for line in lines:
            counts[line] = counts.get(line, 0) + 1
    return {line for line, n in counts.items() if n >= ratio * len(with_text)}


def content_lines(raw_lines, chrome):
    """Dòng nội dung theo thứ tự trên xuống: đã chuẩn hoá, bỏ dòng khung cố định và dòng quá ngắn."""
    out = []
    for line in raw_lines:
        text = normalize(line.get("text", "") if isinstance(line, dict) else line)
        if len(text) >= _MIN_LINE_CHARS and text not in chrome:
            out.append(text)
    return out


def is_build(prev, nxt, params):
    """``nxt`` có phải bản dựng tiếp của ``prev`` không (cả hai là danh sách dòng nội dung).

    Đúng khi dòng đầu và dòng cuối của ``prev`` đều còn trong ``nxt`` (quy tắc của Yang và Meinel). Không
    đòi phải có dòng mới: gõ nốt một dòng code, hay con trỏ/tô sáng trên cùng slide, vẫn là cùng slide.
    """
    if not prev or not nxt:
        return False
    threshold = float(params["line_match"])
    return all(line_found(anchor, nxt, threshold) for anchor in {prev[0], prev[-1]})


def group_states(states, texts, params):
    """Nối các trạng thái liên tiếp là bản dựng dần của nhau thành nhóm.

    ``states`` là danh sách trạng thái trong ``slide_states.<method>.json`` (theo thời gian); ``texts`` là
    ``{id trạng thái: [dòng OCR]}`` từ ``slide_text.<method>.json`` (trạng thái không có mục nào là chưa
    đọc). Mỗi nhóm có ``start``/``end`` của cả nhóm, ``state_ids`` theo thứ tự, và ``rep_id``/``frame_t``
    của trạng thái cuối (ảnh đầy đủ nhất).
    """
    chrome = chrome_lines([[normalize(l.get("text", "")) for l in texts.get(s["id"], [])] for s in states],
                          float(params["chrome_ratio"]))
    groups = []
    prev_lines = None
    for state in states:
        lines = None if state.get("blank") else content_lines(texts.get(state["id"], []), chrome)
        if groups and prev_lines and lines and is_build(prev_lines, lines, params):
            group = groups[-1]
            group["state_ids"].append(state["id"])
            group["end"] = state["end"]
            group["rep_id"] = state["id"]
            group["frame_t"] = state["frame_t"]
        else:
            groups.append({
                "id": len(groups), "start": state["start"], "end": state["end"],
                "state_ids": [state["id"]], "rep_id": state["id"], "frame_t": state["frame_t"],
                "first_kind": state.get("kind"), "blank": bool(state.get("blank")),
                "has_text": bool(lines),
            })
        prev_lines = lines
    return groups


def merge_payload(states_payload, text_payload, params):
    """Kết quả để ghi ``slide_groups.<method>.json`` từ kết quả dò và kết quả OCR."""
    texts = {row["id"]: row.get("lines", []) for row in text_payload.get("states", [])}
    groups = group_states(states_payload.get("states", []), texts, params)
    return {
        "video_id": states_payload.get("video_id"),
        "method": text_payload.get("method"),
        "merge_params": {key: params[key] for key in MERGE_KEYS},
        "state_count": len(states_payload.get("states", [])),
        "group_count": len(groups),
        "merged_states": sum(len(g["state_ids"]) - 1 for g in groups),
        "groups": groups,
    }
