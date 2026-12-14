"""Nhận diện ý định câu hỏi: câu hỏi tổng quan ("tóm tắt video này", "ý chính của bài giảng là gì").

Câu tổng quan không có từ khoá riêng để tìm: tìm kiếm thường chỉ đưa 5 đoạn đầu bảng cho LLM nên mô hình hay từ chối.
Theo cách của RouterQueryEngine (LlamaIndex), câu tổng quan được định tuyến sang đường tóm tắt, câu cụ thể vẫn
tìm kiếm vector (``Service.ask``, cờ ``retrieval.overview_route``). Bộ nhận diện này chỉ dùng quy tắc, không gọi mô hình.
"""
import re
import unicodedata

import numpy as np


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


# Câu mẫu cho bộ định tuyến ngữ nghĩa (kiểu aurelio-labs/semantic-router): câu hỏi giống nhiều câu mẫu tổng quan hơn
# câu mẫu cụ thể thì là câu tổng quan. Viết chung chung, sau khi đã đọc bộ câu đo (nên số đo trên bộ đó là số đã
# chỉnh, không phải số độc lập). Mỗi câu mẫu được nhúng thêm bản không dấu (``fold``) vì người học hay gõ không dấu.
OVERVIEW_EXAMPLES = [
    "Tóm tắt video này",
    "Hãy tóm tắt toàn bộ bài giảng giúp mình",
    "Cho mình bản tóm tắt để ôn thi",
    "Tóm lược nội dung chính của video",
    "Bài giảng này nói về những gì?",
    "Video này nói về chủ đề gì vậy?",
    "Nội dung chính của buổi học là gì?",
    "Các ý chính của bài giảng là gì?",
    "Liệt kê những điểm quan trọng trong video",
    "Cho mình dàn ý của cả bài học",
    "Bài này gồm những phần nào, mỗi phần nói gì?",
    "Liệt kê các phần chính theo thứ tự",
    "Học xong bài này mình biết được những gì?",
    "Mình sẽ học được gì trong video này?",
    "Cho mình cái nhìn tổng quan về bài giảng",
    "Thầy trình bày những nội dung gì trong buổi này?",
    "Video này hướng dẫn điều gì?",
    "Điểm cốt lõi của toàn bộ bài là gì?",
    "Tóm tắt ngắn gọn những gì được nói trong clip",
    "Tổng hợp nội dung tất cả các video trong thư viện",
    "Thư viện có những chủ đề gì, cho mình tổng quan",
    "Tóm tắt các bài giảng đang có",
]
# Câu mẫu cụ thể (hỏi một khái niệm, một thao tác, một chi tiết): kéo điểm câu cụ thể có chữ "tóm tắt" ra khỏi vùng tổng quan.
SPECIFIC_EXAMPLES = [
    "Tóm tắt lệnh DELETE và lưu ý khi dùng",
    "Giải thích khái niệm khoá ngoại là gì",
    "Cách tạo bảng trong cơ sở dữ liệu như thế nào?",
    "Thuật toán sắp xếp nổi bọt hoạt động ra sao?",
    "Hai loại bộ nhớ chính của máy tính là gì và dùng để làm gì?",
    "Ở cuối video thầy nhắn nhủ gì với người xem?",
    "Tóm tắt phần nói về chỉ mục",
    "Ý chính của khái niệm tiến trình là gì?",
    "Thầy nói gì về điều kiện WHERE?",
    "So sánh hai cách cài đặt này khác nhau chỗ nào?",
    "Tại sao phải dùng giao dịch trong cơ sở dữ liệu?",
    "Ví dụ về vòng lặp được thầy minh hoạ như thế nào?",
    "Đoạn mã trên màn hình làm gì?",
    "Các thành phần của hệ điều hành gồm những gì?",
    "Số lượng yêu cầu gộp trong dự án là bao nhiêu?",
    "Tóm tắt cách cài đặt phần mềm",
]


class OverviewRouter:
    """Bộ định tuyến ngữ nghĩa cho câu tổng quan: so cosine của câu hỏi với các câu mẫu (đã nhúng một lần).

    ``embedder`` cần ``encode_query``; các câu mẫu cũng được nhúng bằng ``encode_query`` (tiền tố truy vấn).
    Câu hỏi là tổng quan khi điểm cao nhất với câu mẫu tổng quan đạt ``threshold`` và hơn điểm cao nhất với câu mẫu cụ thể
    ít nhất ``margin``.
    """

    def __init__(self, embedder, threshold, margin):
        self.embedder = embedder
        self.threshold = float(threshold)
        self.margin = float(margin)
        self.overview = self._encode(OVERVIEW_EXAMPLES)
        self.specific = self._encode(SPECIFIC_EXAMPLES)

    def _encode(self, texts):
        both = list(dict.fromkeys([*texts, *(fold(t) for t in texts)]))
        return np.stack([self.embedder.encode_query(t) for t in both])

    def scores(self, question):
        """``(điểm tổng quan cao nhất, điểm cụ thể cao nhất)``."""
        vec = self.embedder.encode_query(question)
        return float((self.overview @ vec).max()), float((self.specific @ vec).max())

    def is_overview(self, question):
        high, specific = self.scores(question)
        return high >= self.threshold and high - specific >= self.margin
