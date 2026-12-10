"""Xếp hạng lại kết quả tìm kiếm bằng cross-encoder (mặc định BAAI/bge-reranker-v2-m3).

Model chỉ được nạp ở lần dùng đầu tiên, từ đúng revision đã ghim và chỉ từ đĩa
(``local_files_only``). Nếu nạp hoặc chấm điểm lỗi thì trả về ``None`` để người gọi giữ nguyên
thứ tự cũ; câu trả lời không bị hỏng. ``shared_reranker`` giữ một bản cho mỗi cấu hình, nên
``Retriever`` mới tạo sau mỗi lần dựng lại chỉ mục không nạp lại model.

Các tuỳ chọn tăng tốc trên CPU (mặc định tắt để giữ nguyên hành vi cũ):
- ``quantize_int8``: lượng tử hoá động các lớp ``Linear`` của model sang ``qint8`` trên CPU;
- ``snippet_chars``: rút gọn đoạn dài về tối đa chừng này ký tự nhưng vẫn giữ đầu đoạn, các cửa sổ
  ~30 từ chứa từ khoá của câu hỏi và phần chữ/mã trên màn hình ở cuối đoạn theo đúng thứ tự gốc;
- ``batch_size``: sắp tạm các đoạn theo độ dài rồi chấm theo từng lô nhỏ để giảm đệm token thừa.
"""
from collections import Counter
import logging
import math
import re
import threading

from .bm25 import tokenize

log = logging.getLogger(__name__)

_WINDOW_WORDS = 30
_NEIGHBOR_BONUS = 0.5
_GAP = "…"
_HEADER = re.compile(r"\[[^\]\n]{1,40}\] ?")


def _split_sections(text):
    """Tách đoạn thành danh sách ``(tiêu_đề, dấu_nối, [cửa_sổ, ...])`` theo từng dòng.

    Dòng có nhãn dạng ``[Trên màn hình]`` hoặc ``[Mã trên màn hình]`` giữ riêng nhãn đầu dòng.
    Dòng chứa `` | `` (nhiều dòng OCR ghép lại) được gom theo cụm khoảng 30 từ; lời giảng thông
    thường được cắt thành các cửa sổ 30 từ liên tiếp.
    """
    sections = []
    for line in text.split("\n"):
        header = ""
        match = _HEADER.match(line)
        if match:
            header, line = match.group(0), line[match.end():]
        if " | " in line:
            sep, pieces, group, words = " | ", [], [], 0
            for item in (item.strip() for item in line.split(" | ") if item.strip()):
                item_words = len(item.split())
                if group and words + item_words > _WINDOW_WORDS:
                    pieces.append(sep.join(group))
                    group, words = [], 0
                if item_words > _WINDOW_WORDS:
                    split_words = item.split()
                    for start in range(0, len(split_words), _WINDOW_WORDS):
                        pieces.append(" ".join(split_words[start:start + _WINDOW_WORDS]))
                else:
                    group.append(item)
                    words += item_words
            if group:
                pieces.append(sep.join(group))
        else:
            words = line.split()
            sep = " "
            pieces = [" ".join(words[i:i + _WINDOW_WORDS]) for i in range(0, len(words), _WINDOW_WORDS)]
        if pieces:
            sections.append((header, sep, pieces))
    return sections


def _render_sections(sections, keep):
    """Ghép các cửa sổ được chọn theo đúng thứ tự gốc, chèn ``…`` ở chỗ bị lược."""
    lines = []
    for s, (header, sep, pieces) in enumerate(sections):
        kept = [i for i in range(len(pieces)) if (s, i) in keep]
        if not kept:
            continue
        parts = [] if kept[0] == 0 else [_GAP]
        for j, i in enumerate(kept):
            if j and i != kept[j - 1] + 1:
                parts.append(_GAP)
            parts.append(pieces[i])
        if kept[-1] != len(pieces) - 1:
            parts.append(_GAP)
        lines.append(header + sep.join(parts))
    return "\n".join(lines)


def _term_weights(texts):
    """Trọng số kiểu IDF cục bộ trên tập ứng viên để ưu tiên từ khoá hiếm của câu hỏi."""
    df, total = Counter(), 0
    for text in texts:
        for _header, _sep, pieces in _split_sections(text):
            for piece in pieces:
                total += 1
                df.update(set(tokenize(piece)))
    return {term: math.log(1 + total / count) for term, count in df.items()}


def _build_snippet(text, query_terms, weights, max_chars):
    """Rút gọn ``text`` còn ``<= max_chars`` ký tự, ưu tiên đầu đoạn và cửa sổ khớp câu hỏi.

    Cửa sổ đầu tiên của đoạn được chọn trước nếu vừa ngân sách, sau đó đến các cửa sổ chứa từ khoá
    của câu hỏi (cộng nửa điểm cho cửa sổ liền kề và ưu tiên nhẹ dòng có nhãn màn hình khi đồng điểm),
    cuối cùng lấp phần ngân sách còn dư theo thứ tự xuất hiện. Mọi cửa sổ giữ lại đều theo thứ tự gốc.
    """
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    sections = _split_sections(text)
    keys = [(s, i) for s, (_header, _sep, pieces) in enumerate(sections) for i in range(len(pieces))]
    if not keys:
        return text[:max_chars]
    raw = {
        (s, i): sum(weights.get(term, 1.0) for term in query_terms & set(tokenize(sections[s][2][i])))
        for s, i in keys
    }

    def score(key):
        s, i = key
        return raw[key] + _NEIGHBOR_BONUS * max(raw.get((s, i - 1), 0.0), raw.get((s, i + 1), 0.0))

    # Ưu tiên cửa sổ mở đầu đoạn, tiếp theo là các cửa sổ có điểm khớp từ khoá cao (dòng có nhãn
    # [Trên màn hình]/[Mã trên màn hình] ở cuối đoạn được xếp trước các mẩu lời giảng không khớp),
    # rồi lấp phần còn lại theo thứ tự gốc.
    first_key = keys[0]
    matching = sorted(
        (k for k in keys if k != first_key and score(k) > 0),
        key=lambda k: (-score(k), 0 if sections[k[0]][0] else 1, k),
    )
    Tagged = [k for k in keys if k != first_key and score(k) == 0 and sections[k[0]][0] and k[1] == 0]
    rest = [k for k in keys if k != first_key and score(k) == 0 and k not in Tagged]
    ordered_candidates = [first_key] + matching + Tagged + rest

    keep = set()
    for key in ordered_candidates:
        trial = keep | {key}
        if len(_render_sections(sections, trial)) <= max_chars:
            keep = trial
    if not keep:
        return text[:max_chars]
    return _render_sections(sections, keep)


def _assign_quantized_model(ce, quantized):
    """Gán lại model đã lượng tử hoá vào ``CrossEncoder`` (tương thích cả property ở bản mới và thuộc tính thường)."""
    first = ce._first_module() if hasattr(ce, "_first_module") else None
    if first is not None and hasattr(first, "model"):
        first.model = quantized
        return
    for sub in ce.modules() if hasattr(ce, "modules") else ():
        if sub is not ce and hasattr(sub, "model"):
            sub.model = quantized
            return
    ce.model = quantized


class Reranker:
    """Bọc ``sentence_transformers.CrossEncoder``, nạp lười và an toàn khi đa luồng."""

    def __init__(self, rcfg):
        self.cfg = rcfg
        self._model = None
        self._failed = False
        self._lock = threading.Lock()
        # Tokenizer nhanh của Hugging Face báo lỗi "Already borrowed" khi bị gọi song song, và
        # nhiều lượt chấm cùng lúc chỉ tranh nhau CPU, nên mỗi lúc chỉ chấm một câu hỏi.
        self._predict_lock = threading.Lock()

    def _load(self):
        from sentence_transformers import CrossEncoder

        device = self.cfg.get("device", "cpu")
        ce = CrossEncoder(
            self.cfg["model"],
            revision=self.cfg["revision"],
            max_length=int(self.cfg["max_length"]),
            device=device,
            local_files_only=True,
        )
        if self.cfg.get("quantize_int8", False) and str(device).startswith("cpu"):
            try:
                import torch

                quantized = torch.ao.quantization.quantize_dynamic(
                    ce.model, {torch.nn.Linear}, dtype=torch.qint8
                )
                _assign_quantized_model(ce, quantized)
            except Exception:
                log.exception("Không lượng tử hoá int8 được model xếp hạng lại; dùng bản gốc")
        return ce

    def _get_model(self):
        with self._lock:
            if self._model is None and not self._failed:
                try:
                    self._model = self._load()
                except Exception:
                    self._failed = True  # không thử lại mỗi câu hỏi
                    log.exception("Không nạp được model xếp hạng lại; giữ thứ tự cũ")
            return self._model

    def _prepare_texts(self, query, texts):
        snippet_chars = int(self.cfg.get("snippet_chars", 0) or 0)
        if snippet_chars <= 0 or not any(len(t) > snippet_chars for t in texts):
            return list(texts)
        query_terms = set(tokenize(query))
        weights = _term_weights(texts)
        return [_build_snippet(t, query_terms, weights, snippet_chars) for t in texts]

    def score(self, query, texts):
        """Điểm liên quan của từng đoạn với câu hỏi (cùng thứ tự ``texts``), hoặc ``None`` nếu lỗi."""
        if not texts:
            return []
        model = self._get_model()
        if model is None:
            return None
        prepared = self._prepare_texts(query, texts)
        batch_size = int(self.cfg.get("batch_size", 0) or 0)
        try:
            with self._predict_lock:
                if batch_size > 0 and len(prepared) > batch_size:
                    order = sorted(range(len(prepared)), key=lambda i: len(prepared[i]))
                    scores = [0.0] * len(prepared)
                    for start in range(0, len(order), batch_size):
                        batch_idx = order[start:start + batch_size]
                        batch_pairs = [(query, prepared[i]) for i in batch_idx]
                        batch_scores = model.predict(batch_pairs, show_progress_bar=False)
                        for idx, val in zip(batch_idx, batch_scores):
                            scores[idx] = float(val)
                    return scores
                raw_scores = model.predict([(query, t) for t in prepared], show_progress_bar=False)
            return [float(s) for s in raw_scores]
        except Exception:
            log.exception("Xếp hạng lại lỗi; giữ thứ tự cũ")
            return None


_shared = {}
_shared_lock = threading.Lock()


def _shared_key(rcfg):
    return (
        rcfg["model"],
        rcfg["revision"],
        rcfg.get("device", "cpu"),
        int(rcfg["max_length"]),
        bool(rcfg.get("quantize_int8", False)),
        int(rcfg.get("batch_size", 0) or 0),
        int(rcfg.get("snippet_chars", 0) or 0),
    )


def shared_reranker(rcfg):
    """Bản ``Reranker`` dùng chung cho cấu hình ``rcfg``.

    Khoá nhận diện gồm ``(model, revision, device, max_length, quantize_int8, batch_size, snippet_chars)``.
    Chỉ giữ bản của cấu hình mới nhất: đổi cấu hình thì bỏ bản cũ để RAM không giữ hai model.
    """
    key = _shared_key(rcfg)
    with _shared_lock:
        if key not in _shared:
            _shared.clear()
            _shared[key] = Reranker(rcfg)
        return _shared[key]
