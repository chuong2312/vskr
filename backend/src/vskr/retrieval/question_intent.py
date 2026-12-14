"""Nhận diện ý định câu hỏi: câu hỏi tổng quan ("tóm tắt video này", "ý chính của bài giảng là gì").

Câu tổng quan không có từ khoá riêng để tìm: tìm kiếm thường chỉ đưa 5 đoạn đầu bảng cho LLM nên mô hình hay từ chối.
Theo cách của RouterQueryEngine (LlamaIndex), câu tổng quan được định tuyến sang đường tóm tắt, câu cụ thể vẫn
tìm kiếm vector (``Service.ask``, cờ ``retrieval.overview_route``). Bộ nhận diện này chỉ dùng quy tắc, không gọi mô hình.
"""
import re
import unicodedata


def fold(text: str) -> str:
    """Chữ thường, bỏ dấu tiếng Việt (đ thành d), bỏ dấu câu: "Tóm tắt" và "tom tat" cho cùng kết quả."""
    text = unicodedata.normalize("NFD", text.casefold().replace("đ", "d"))
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    return " ".join(re.sub(r"[^\w\s-]", " ", text).split())


# Cụm báo hiệu câu tổng quan (đã bỏ dấu). Không đứng một mình "chinh"/"phan": phải đi cùng cụm cố định.
_OVERVIEW_PHRASES = re.compile(
    r"\b(?:"
    r"tom tat|tom luoc|tong quan|tong ket|y chinh|noi dung chinh|diem chinh|chu de chinh|chu de gi|"
    r"nhung gi da hoc|dieu quan trong nhat|"
    r"(?:bai giang|video|bai hoc|buoi hoc|bai) (?:nay )?(?:noi|hoc|day|trinh bay) (?:ve )?(?:nhung )?(?:gi|nao)|"
    r"theo tung phan|cac phan chinh|khai niem quan trong nhat"
    r")\b"
)

# Từ đệm thường đi kèm câu tổng quan. Còn từ nào ngoài danh sách này (sau khi bỏ cụm tổng quan) nghĩa là người hỏi
# nêu chủ đề cụ thể ("phần nói về B-tree", "thuật toán Dijkstra") nên không phải câu tổng quan.
_FILLER_PHRASES = re.compile(
    r"\b(?:la gi|nhu the nao|the nao|tai lieu|bai giang|bai hoc|buoi hoc|noi dung|toan bo|tat ca|vui long|ngan gon|"
    r"giai thich|cho (?:minh|toi|em)|giup (?:minh|toi|em)|hay)\b"
)
_FILLER_WORDS = {
    "la", "gi", "cua", "nay", "video", "bai", "trong", "cho", "minh", "toi", "em", "ban", "giup", "hay", "xin",
    "ngan", "gon", "chi", "tiet", "nhanh", "mot", "nhung", "nao", "vay", "a", "nhe", "di", "duoc", "khong", "co",
    "va", "ve", "voi", "toan", "bo", "cac", "tung", "phan",
}
# "ve"/"phan"/"cac"/"tung" chỉ được bỏ khi đứng cạnh nhau như "về các phần": xem ``_has_specific_topic``.
_GENERIC_ADJACENT = re.compile(r"\b(?:ve (?:cac )?(?:phan|noi dung|video|tai lieu|bai giang|bai hoc|buoi hoc|bai)|phan nay)\b")


def _has_specific_topic(folded: str) -> bool:
    """Còn từ chủ đề cụ thể sau khi bỏ cụm tổng quan và từ đệm?"""
    rest = _OVERVIEW_PHRASES.sub(" ", folded)
    rest = _GENERIC_ADJACENT.sub(" ", rest)
    rest = _FILLER_PHRASES.sub(" ", rest)
    words = [w for w in rest.split() if w not in _FILLER_WORDS]
    return bool(words)


def is_overview_question(question: str) -> bool:
    """``True`` nếu là câu hỏi tổng quan về cả video và không nêu chủ đề cụ thể nào."""
    if not question:
        return False
    folded = fold(question)
    if not _OVERVIEW_PHRASES.search(folded):
        return False
    return not _has_specific_topic(folded)
