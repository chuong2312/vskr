"""Xếp hạng lại kết quả tìm kiếm bằng cross-encoder (mặc định BAAI/bge-reranker-v2-m3).

Model chỉ được nạp ở lần dùng đầu tiên (hoặc nạp sẵn nền lúc ``vskr serve`` khởi động, xem
``start_warmup``), từ đúng revision đã ghim và chỉ từ đĩa (``local_files_only``). Nếu nạp hoặc chấm
điểm lỗi thì trả về ``None`` để người gọi giữ nguyên thứ tự cũ; câu trả lời không bị hỏng. Nạp lỗi
thì ghi nhớ thời điểm và thông báo lỗi; trong ``retry_after_s`` giây không thử lại, hết thời gian đó
thì lần gọi kế tiếp thử nạp lại (``status`` cho trang admin xem trạng thái, không nạp model). ``shared_reranker`` giữ chung một bản model đã nạp cho mỗi
tổ hợp ``(model, revision, device, max_length, quantize_int8)``, nên đổi ``batch_size``/``snippet_tokens``
hay dựng lại ``Retriever`` mới đều không nạp lại trọng số model từ đĩa.

Các tuỳ chọn tăng tốc trên CPU (mặc định tắt để giữ nguyên hành vi cũ):
- ``quantize_int8``: lượng tử hoá động các lớp ``Linear`` của model sang ``qint8`` trên CPU
  (lưu ý ``torch.ao.quantization.quantize_dynamic`` đã có thông báo sẽ bỏ sau PyTorch 2.15; nếu
  bản PyTorch mới bỏ API này thì hệ thống ghi cảnh báo vào log và chạy tiếp ở FP32);
- ``snippet_tokens``: rút gọn đoạn dài sao cho cặp ``(câu hỏi, đoạn)`` không vượt quá ngân sách
  token (kẹp ``<= max_length``) tính bằng tokenizer của model, vẫn giữ mở đầu đoạn, các cửa sổ
  ~30 từ khớp từ khoá câu hỏi và đại diện phần chữ/mã trên màn hình ở cuối đoạn theo thứ tự gốc
  (vẫn chấp nhận ``snippet_chars`` làm bí danh tương thích ngược và tự kẹp theo ngân sách token);
- ``batch_size``: sắp tạm các đoạn theo độ dài rồi chấm theo từng lô nhỏ để giảm đệm token thừa.
"""
from collections import Counter
import logging
import math
import re
import threading
import time

from .bm25 import tokenize

log = logging.getLogger(__name__)

_WINDOW_WORDS = 30
_NEIGHBOR_BONUS = 0.5
_GAP = "…"
_HEADER = re.compile(r"\[[^\]\n]{1,40}\] ?")
_APPROX_PIECE = re.compile(r"[A-Za-zÀ-ỹ0-9]+|[^\s]")
_APPROX_SPECIAL_TOKENS = 4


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


def _approx_text_tokens(text):
    """Ước lượng cận trên bảo thủ số subword XLM-RoBERTa cho tiếng Việt + mã nguồn khi không có tokenizer."""
    if not text:
        return 0
    total = 0
    for piece in _APPROX_PIECE.findall(text):
        # Subword XLM-R tách dày hơn trên từ tiếng Việt dài và định danh kỹ thuật ASCII.
        if piece.isalnum():
            total += max(1, (len(piece) + 2) // 3)
        else:
            total += 1
    return total


def _pair_token_count(query, text, tokenizer):
    """Số token thực tế của cặp ``(query, text)`` theo ``tokenizer`` (hoặc ước lượng bảo thủ khi mock)."""
    if tokenizer is not None:
        return len(tokenizer(query, text, truncation=False)["input_ids"])
    return _APPROX_SPECIAL_TOKENS + _approx_text_tokens(query) + _approx_text_tokens(text)


def _single_token_count(text, tokenizer):
    if not text:
        return 0
    if tokenizer is not None:
        return len(tokenizer.encode(text, add_special_tokens=False))
    return _approx_text_tokens(text)


def _truncate_to_token_budget(query, text, max_pair_tokens, max_chars, tokenizer):
    """Cắt cứng chuỗi dự phòng khi ngay cả một cửa sổ 30 từ vẫn vượt ngân sách rất nhỏ."""
    candidate = text[:max_chars] if max_chars > 0 else text
    if tokenizer is not None:
        special = (
            tokenizer.num_special_tokens_to_add(pair=True)
            if hasattr(tokenizer, "num_special_tokens_to_add")
            else _APPROX_SPECIAL_TOKENS
        )
        q_len = len(tokenizer.encode(query, add_special_tokens=False))
        doc_budget = max(1, max_pair_tokens - q_len - special)
        ids = tokenizer.encode(candidate, add_special_tokens=False)[:doc_budget]
        decoded = tokenizer.decode(ids, skip_special_tokens=True)
        while decoded and len(tokenizer(query, decoded, truncation=False)["input_ids"]) > max_pair_tokens:
            ids = ids[:-1]
            decoded = tokenizer.decode(ids, skip_special_tokens=True) if ids else ""
        return decoded
    words = candidate.split()
    lo, hi = 0, len(words)
    best = ""
    while lo <= hi:
        mid = (lo + hi) // 2
        piece = " ".join(words[:mid])
        if _pair_token_count(query, piece, None) <= max_pair_tokens:
            best = piece
            lo = mid + 1
        else:
            hi = mid - 1
    return best


def _build_snippet(query, text, query_terms, weights, max_pair_tokens, *, tokenizer=None, max_chars=0):
    """Rút gọn ``text`` để cặp ``(query, snippet)`` không vượt ``max_pair_tokens`` token (và ``max_chars`` nếu đặt).

    Ưu tiên cửa sổ mở đầu đoạn, cửa sổ khớp câu hỏi mạnh nhất, đại diện tốt nhất của từng mục có
    nhãn ``[Trên màn hình]``/``[Mã trên màn hình]`` (để mô hình đa ngữ Việt–Anh luôn nhìn thấy phần
    chữ/mã màn hình ngay cả khi từ khoá câu hỏi là tiếng Việt), rồi tới các cửa sổ khớp còn lại và
    phần dư theo thứ tự xuất hiện. Tất cả cửa sổ được ghép lại đúng thứ tự gốc.
    """
    within_tokens = max_pair_tokens <= 0 or _pair_token_count(query, text, tokenizer) <= max_pair_tokens
    within_chars = max_chars <= 0 or len(text) <= max_chars
    if within_tokens and within_chars:
        return text

    sections = _split_sections(text)
    keys = [(s, i) for s, (_header, _sep, pieces) in enumerate(sections) for i in range(len(pieces))]
    if not keys:
        if max_pair_tokens > 0:
            return _truncate_to_token_budget(query, text, max_pair_tokens, max_chars, tokenizer)
        return text[:max_chars] if max_chars > 0 else text

    raw = {
        (s, i): sum(weights.get(term, 1.0) for term in query_terms & set(tokenize(sections[s][2][i])))
        for s, i in keys
    }

    def score(key):
        s, i = key
        return raw[key] + _NEIGHBOR_BONUS * max(raw.get((s, i - 1), 0.0), raw.get((s, i + 1), 0.0))

    first_key = keys[0]
    tagged_reps = []
    for s, (header, _sep, pieces) in enumerate(sections):
        if header:
            best_i = max(range(len(pieces)), key=lambda i: (score((s, i)), -i))
            if (s, best_i) != first_key:
                tagged_reps.append((s, best_i))

    matching = sorted(
        (k for k in keys if k != first_key and k not in tagged_reps and score(k) > 0),
        key=lambda k: (-score(k), 0 if sections[k[0]][0] else 1, k),
    )
    ordered_candidates = [first_key]
    if matching:
        ordered_candidates.append(matching[0])
    ordered_candidates.extend(tagged_reps)
    ordered_candidates.extend(matching[1:])
    ordered_candidates.extend(k for k in keys if k not in ordered_candidates)

    piece_lens = {}
    header_lens = {}
    doc_budget = None
    if max_pair_tokens > 0:
        special = (
            tokenizer.num_special_tokens_to_add(pair=True)
            if tokenizer is not None and hasattr(tokenizer, "num_special_tokens_to_add")
            else _APPROX_SPECIAL_TOKENS
        )
        doc_budget = max(1, max_pair_tokens - _single_token_count(query, tokenizer) - special)
        piece_lens = {k: _single_token_count(sections[k[0]][2][k[1]], tokenizer) for k in keys}
        header_lens = {
            s: _single_token_count(header, tokenizer)
            for s, (header, _sep, _pieces) in enumerate(sections)
        }

    keep = set()
    seen_sections = set()
    est_doc_tokens = 0
    for key in ordered_candidates:
        if doc_budget is not None:
            est_add = piece_lens[key] + (header_lens[key[0]] if key[0] not in seen_sections else 0) + 1
            if est_doc_tokens + est_add > doc_budget + 8:
                continue
        trial = keep | {key}
        rendered = _render_sections(sections, trial)
        if max_chars > 0 and len(rendered) > max_chars:
            continue
        if max_pair_tokens > 0 and _pair_token_count(query, rendered, tokenizer) > max_pair_tokens:
            continue
        keep = trial
        seen_sections.add(key[0])
        if doc_budget is not None:
            est_doc_tokens = _single_token_count(rendered, tokenizer)

    if keep:
        return _render_sections(sections, keep)
    if max_pair_tokens > 0:
        return _truncate_to_token_budget(query, text, max_pair_tokens, max_chars, tokenizer)
    return text[:max_chars] if max_chars > 0 else text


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


class _ModelBackend:
    """Giữ chung một thực thể ``CrossEncoder`` và khoá suy luận cho các ``Reranker`` cùng trọng số."""

    def __init__(self):
        self.model = None
        self.failed = False
        self.failed_at = None  # time.monotonic() của lần nạp lỗi gần nhất
        self.last_error = ""
        self.loading = False
        self.tokenizer = None
        self.tokenizer_failed = False
        self.tokenizer_failed_at = None
        self.lock = threading.Lock()
        # Tokenizer nhanh của Hugging Face báo lỗi "Already borrowed" khi bị gọi song song, và
        # nhiều lượt chấm cùng lúc chỉ tranh nhau CPU, nên mỗi lúc chỉ chấm một câu hỏi.
        self.predict_lock = threading.Lock()


class Reranker:
    """Bọc ``sentence_transformers.CrossEncoder``, nạp lười và an toàn khi đa luồng."""

    def __init__(self, rcfg, *, _backend=None):
        self.cfg = rcfg
        self._backend = _backend if _backend is not None else _ModelBackend()

    @property
    def _model(self):
        return self._backend.model

    @_model.setter
    def _model(self, value):
        self._backend.model = value

    @property
    def _failed(self):
        return self._backend.failed

    @_failed.setter
    def _failed(self, value):
        self._backend.failed = value

    @property
    def _lock(self):
        return self._backend.lock

    @property
    def _predict_lock(self):
        return self._backend.predict_lock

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

                # Lưu ý: torch.ao.quantization.quantize_dynamic đã có thông báo sẽ bỏ sau PyTorch 2.15;
                # inplace=True tránh nhân đôi RAM đỉnh lúc nạp. Nếu API bị gỡ ở bản mới thì quay về FP32.
                quantized = torch.ao.quantization.quantize_dynamic(
                    ce.model, {torch.nn.Linear}, dtype=torch.qint8, inplace=True
                )
                _assign_quantized_model(ce, quantized)
            except Exception:
                log.warning("Không lượng tử hoá int8 được model xếp hạng lại; dùng bản FP32 gốc", exc_info=True)
        return ce

    def _retry_due(self, failed_at):
        """Đã qua ``retry_after_s`` giây kể từ lần lỗi ``failed_at`` (đo bằng ``time.monotonic``) chưa.

        Không rõ lúc lỗi (``failed_at`` là None, ví dụ cờ lỗi được đặt tay) thì coi như đã tới hạn."""
        if failed_at is None:
            return True
        return time.monotonic() - failed_at >= float(self.cfg["retry_after_s"])

    def _get_model(self):
        with self._lock:
            backend = self._backend
            if self._model is None and backend.failed and self._retry_due(backend.failed_at):
                backend.failed = False  # hết thời gian chờ: cho thử nạp lại một lần
            if self._model is None and not backend.failed:
                backend.loading = True
                try:
                    self._model = self._load()
                    backend.last_error = ""
                except Exception as exc:
                    backend.failed = True  # trong thời gian chờ không thử lại mỗi câu hỏi
                    backend.failed_at = time.monotonic()
                    backend.last_error = f"{type(exc).__name__}: {exc}"
                    # Không đọc cấu hình trong khối này: thiếu khoá sẽ làm lỗi nạp thành lỗi của cả câu hỏi.
                    log.exception("Không nạp được model xếp hạng lại; giữ thứ tự cũ, thử lại sau retry_after_s giây")
                finally:
                    backend.loading = False
            return self._model

    def status(self):
        """Trạng thái nạp model cho trang admin, không nạp model và không lấy khoá.

        ``state``: ``ready`` (đã nạp), ``loading`` (đang nạp), ``failed`` (lần nạp gần nhất lỗi) hoặc
        ``idle`` (chưa ai cần). ``retry_in_s`` là số giây còn lại trước khi thử nạp lại (0 nếu đã tới hạn).
        """
        backend = self._backend
        if backend.model is not None:
            return {"state": "ready", "error": "", "retry_in_s": None}
        if backend.loading:
            return {"state": "loading", "error": "", "retry_in_s": None}
        if backend.failed and backend.failed_at is None:
            return {"state": "failed", "error": backend.last_error, "retry_in_s": 0}
        if backend.failed:
            left = float(self.cfg["retry_after_s"]) - (time.monotonic() - backend.failed_at)
            return {"state": "failed", "error": backend.last_error, "retry_in_s": max(0, round(left))}
        return {"state": "idle", "error": "", "retry_in_s": None}

    def _resolve_tokenizer(self, tokenizer=None):
        """Lấy tokenizer sẵn có của model (hoặc nạp nhẹ từ đĩa khi gọi ``_prepare_texts`` độc lập)."""
        if tokenizer is not None:
            return tokenizer
        if self._model is not None:
            return getattr(self._model, "tokenizer", None)
        with self._lock:
            backend = self._backend
            if (backend.tokenizer is None and backend.tokenizer_failed
                    and self._retry_due(backend.tokenizer_failed_at)):
                backend.tokenizer_failed = False
            if backend.tokenizer is None and not backend.tokenizer_failed:
                try:
                    from transformers import AutoTokenizer

                    self._backend.tokenizer = AutoTokenizer.from_pretrained(
                        self.cfg["model"],
                        revision=self.cfg.get("revision"),
                        local_files_only=True,
                    )
                except Exception:
                    backend.tokenizer_failed = True
                    backend.tokenizer_failed_at = time.monotonic()
            return self._backend.tokenizer

    def _snippet_budgets(self):
        """Trả về ``(max_pair_tokens, max_chars)`` theo ``snippet_tokens`` (ưu tiên) và ``snippet_chars``."""
        max_length = int(self.cfg.get("max_length", 512) or 512)
        snippet_tokens = int(self.cfg.get("snippet_tokens", 0) or 0)
        snippet_chars = int(self.cfg.get("snippet_chars", 0) or 0)
        if snippet_tokens > 0:
            return min(snippet_tokens, max_length), max(0, snippet_chars)
        if snippet_chars > 0:
            # Bí danh tương thích ngược: vẫn kẹp chặt theo cửa sổ token max_length của model.
            return max_length, snippet_chars
        return 0, 0

    def _prepare_texts(self, query, texts, *, tokenizer=None):
        max_pair_tokens, max_chars = self._snippet_budgets()
        if max_pair_tokens <= 0 and max_chars <= 0:
            return list(texts)
        tok = self._resolve_tokenizer(tokenizer)
        needs_trim = any(
            (max_pair_tokens > 0 and _pair_token_count(query, t, tok) > max_pair_tokens)
            or (max_chars > 0 and len(t) > max_chars)
            for t in texts
        )
        if not needs_trim:
            return list(texts)
        query_terms = set(tokenize(query))
        weights = _term_weights(texts)
        return [
            _build_snippet(query, t, query_terms, weights, max_pair_tokens, tokenizer=tok, max_chars=max_chars)
            for t in texts
        ]

    def score(self, query, texts):
        """Điểm liên quan của từng đoạn với câu hỏi (cùng thứ tự ``texts``), hoặc ``None`` nếu lỗi."""
        if not texts:
            return []
        model = self._get_model()
        if model is None:
            return None
        batch_size = int(self.cfg.get("batch_size", 0) or 0)
        try:
            with self._predict_lock:
                # Đặt cả bước gọi tokenizer rút gọn đoạn dưới cùng _predict_lock để tránh lỗi
                # "Already borrowed" của Rust fast tokenizer khi nhiều luồng hỏi đồng thời.
                prepared = self._prepare_texts(query, texts, tokenizer=getattr(model, "tokenizer", None))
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
_shared_backend = {}
_shared_lock = threading.Lock()


def _model_key(rcfg):
    return (
        rcfg["model"],
        rcfg["revision"],
        rcfg.get("device", "cpu"),
        int(rcfg["max_length"]),
        bool(rcfg.get("quantize_int8", False)),
    )


def _shared_key(rcfg):
    return (
        *_model_key(rcfg),
        int(rcfg.get("batch_size", 0) or 0),
        int(rcfg.get("snippet_tokens", 0) or 0),
        int(rcfg.get("snippet_chars", 0) or 0),
    )


def shared_reranker(rcfg):
    """Bản ``Reranker`` dùng chung cho cấu hình ``rcfg``.

    Trọng số model được giữ chung theo ``(model, revision, device, max_length, quantize_int8)``:
    đổi ``batch_size`` hay ``snippet_tokens`` sẽ tạo vỏ ``Reranker`` mới nhưng tái sử dụng nguyên
    model đã nạp, không đọc lại từ đĩa; đổi khoá trọng số mới bỏ model cũ để RAM không giữ hai bản.
    """
    mkey = _model_key(rcfg)
    skey = _shared_key(rcfg)
    with _shared_lock:
        if mkey not in _shared_backend:
            _shared_backend.clear()
            _shared.clear()
            _shared_backend[mkey] = _ModelBackend()
        if skey not in _shared:
            _shared[skey] = Reranker(rcfg, _backend=_shared_backend[mkey])
        return _shared[skey]


def reranker_status(rcfg):
    """Trạng thái nạp của bản dùng chung theo cấu hình ``rcfg`` (không nạp model)."""
    return shared_reranker(rcfg).status()


def _warmup(rcfg):
    """Nạp model qua bản dùng chung rồi chấm thử một cặp ngắn; lỗi chỉ ghi log."""
    try:
        shared_reranker(rcfg).score("khởi động", ["khởi động"])
    except Exception:
        log.exception("Nạp sẵn model xếp hạng lại lỗi")


def start_warmup(cfg):
    """Khởi luồng nền (daemon) nạp sẵn model để người hỏi đầu tiên không phải chờ.

    Chỉ chạy khi ``retrieval.rerank.enabled`` và ``retrieval.rerank.warmup`` cùng bật. Trả về luồng
    đã khởi, hoặc ``None`` nếu không chạy. Không chặn việc server nhận request.
    """
    rcfg = cfg["retrieval"]["rerank"]
    if not (rcfg["enabled"] and rcfg["warmup"]):
        return None
    thread = threading.Thread(target=_warmup, args=(rcfg,), name="rerank-warmup", daemon=True)
    thread.start()
    return thread
