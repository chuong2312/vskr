"""Contextual Retrieval (Anthropic, 2024): thêm câu ngữ cảnh ngắn vào trước mỗi đoạn khi nhúng vector và lập BM25.

Mỗi đoạn được Ollama viết 1-2 câu nói đoạn nằm ở đâu và nói về gì trong bài (dựa trên tiêu đề video, đoạn
liền trước, đoạn liền sau và chính đoạn đó). Câu này lưu ở ``chunk["context"]``; ``chunk["text"]`` (chữ hiển
thị và gửi LLM trả lời) giữ nguyên. Kết quả được cache trong ``chunk_context.json`` của thư mục chỉ mục, khoá
bằng hash của (model, lời nhắc), nên dựng lại không gọi lại Ollama. Đoạn tài liệu (documents) không được xử
lý: tài liệu đã chia theo mục có tiêu đề riêng.

Chữ transcript/OCR và tiêu đề do người dùng tải lên đi thẳng vào lời nhắc (không thoát ký tự), nên một video cố tình
viết có thể làm lệch câu ngữ cảnh của chính các đoạn trong video đó; câu này chỉ dùng để tìm kiếm, không vào câu trả lời.
"""
import hashlib
import logging
import re

from ..util import read_json, write_json

log = logging.getLogger(__name__)

# Đổi lời nhắc thì tăng số này để cache cũ không bị dùng lại.
PROMPT_VERSION = 1
CACHE_FILE = "chunk_context.json"
# Sau chừng này lần lỗi liên tiếp thì bỏ qua Ollama cho phần còn lại của lượt dựng (Ollama tắt thì khỏi chờ từng đoạn).
MAX_CONSECUTIVE_FAILURES = 3
MAX_CONTEXT_WORDS = 80
# Ghi cache giữa chừng sau mỗi chừng này câu mới sinh, để Ctrl-C hay lỗi không làm mất phần đã sinh.
SAVE_EVERY = 20


def retrieval_text(chunk):
    """Chữ dùng để nhúng vector và BM25: câu ngữ cảnh (nếu có) ghép vào trước ``text``."""
    context = chunk.get("context")
    return f"{context}\n{chunk['text']}" if context else chunk["text"]


def _clip(text, limit):
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def build_prompt(title, previous, current, following, neighbor_chars, current_chars):
    """Lời nhắc tiếng Việt, theo tinh thần lời nhắc của Anthropic, cho một đoạn bài giảng video."""
    return (
        "Dưới đây là một đoạn trích từ bài giảng video, kèm tiêu đề bài và đoạn liền trước, liền sau.\n"
        f"<tieu_de>{title or '(không có tiêu đề)'}</tieu_de>\n"
        f"<doan_truoc>{_clip(previous, neighbor_chars) if previous else '(không có)'}</doan_truoc>\n"
        f"<doan_can_dat_ngu_canh>{_clip(current, current_chars)}</doan_can_dat_ngu_canh>\n"
        f"<doan_sau>{_clip(following, neighbor_chars) if following else '(không có)'}</doan_sau>\n"
        "Hãy viết một đến hai câu tiếng Việt ngắn gọn (không quá 60 từ) đặt đoạn cần đặt ngữ cảnh vào đúng chỗ của nó "
        "trong cả bài, nói rõ đoạn đó nằm ở phần nào và nói về nội dung gì, để cải thiện việc tìm kiếm đoạn đó. "
        "Chỉ dùng thông tin có trong văn bản ở trên, không thêm kiến thức bên ngoài và không bịa. "
        "Chỉ trả về các câu ngữ cảnh, không giải thích thêm."
    )


def _clean(reply):
    text = re.sub(r"\s+", " ", str(reply or "")).strip()
    words = text.split()
    if len(words) > MAX_CONTEXT_WORDS:
        text = " ".join(words[:MAX_CONTEXT_WORDS])
    return text


class ContextGenerator:
    """Sinh và cache câu ngữ cảnh cho các đoạn video; lỗi một đoạn chỉ làm đoạn đó không có ngữ cảnh."""

    def __init__(self, cfg, cache_path, seed_path=None):
        from ..qa import call_ollama

        ch = cfg["chunk"]
        self._call = call_ollama
        self.model = ch["contextual_model"]
        self.neighbor_chars = int(ch["contextual_neighbor_chars"])
        self.current_chars = int(ch["contextual_chunk_chars"])
        self.max_tokens = int(ch["contextual_max_tokens"])
        self.lcfg = {**cfg["llm"], "model": self.model, "num_predict": self.max_tokens}
        self.cache_path = cache_path
        self.cache = {}
        # seed_path: cache của chỉ mục đang chạy, để dựng vào thư mục tạm (rebuild từ admin) vẫn dùng lại ngữ cảnh đã sinh.
        for path in (seed_path, cache_path):
            if path is not None and path.is_file():
                try:
                    data = read_json(path)
                    if isinstance(data, dict):
                        self.cache.update(data.get("contexts", {}))
                except (OSError, ValueError, AttributeError, TypeError):
                    log.warning("Bỏ qua cache ngữ cảnh hỏng: %s", path)
        self.used = set()
        self.stats = {"with_context": 0, "without_context": 0, "from_cache": 0, "generated": 0}
        self._failures = 0
        self._disabled = False
        self._unsaved = 0

    def _key(self, prompt):
        return hashlib.sha256(f"{PROMPT_VERSION}\0{self.model}\0{self.max_tokens}\0{prompt}".encode("utf-8")).hexdigest()

    def apply(self, chunks, title):
        """Gắn ``chunk["context"]`` cho các đoạn của một video (đã sắp theo thời gian)."""
        try:
            self._apply(chunks, title)
        finally:
            if self._unsaved:
                self.save(prune=False)

    def _apply(self, chunks, title):
        for i, chunk in enumerate(chunks):
            previous = chunks[i - 1]["text"] if i > 0 else ""
            following = chunks[i + 1]["text"] if i + 1 < len(chunks) else ""
            prompt = build_prompt(title, previous, chunk["text"], following, self.neighbor_chars, self.current_chars)
            key = self._key(prompt)
            context = self.cache.get(key)
            if context:
                self.stats["from_cache"] += 1
            elif not self._disabled:
                try:
                    context = _clean(self._call(self.lcfg, [{"role": "user", "content": prompt}]))
                except Exception as exc:
                    context = ""
                    self._failures += 1
                    print(f"[contextual] không sinh được ngữ cảnh cho đoạn {chunk.get('chunk_id')}: {exc}")
                    if self._failures >= MAX_CONSECUTIVE_FAILURES:
                        self._disabled = True
                        print(f"[contextual] lỗi {self._failures} lần liên tiếp; bỏ qua Ollama cho các đoạn còn lại")
                else:
                    self._failures = 0
                    if context:
                        self.cache[key] = context
                        self.stats["generated"] += 1
                        self._unsaved += 1
                        if self._unsaved >= SAVE_EVERY:
                            self.save(prune=False)
            if context:
                chunk["context"] = context
                self.used.add(key)
                self.stats["with_context"] += 1
            else:
                self.stats["without_context"] += 1

    def save(self, prune=True):
        """Ghi cache (nguyên tử, qua ``write_json``). ``prune=True`` (lần cuối) chỉ giữ các khoá của lượt dựng này để cache
        không phình ra mãi; ghi giữa chừng (``prune=False``) giữ mọi khoá."""
        keep = self.cache if not prune else {key: self.cache[key] for key in self.used if key in self.cache}
        write_json(self.cache_path, {"version": PROMPT_VERSION, "model": self.model, "contexts": keep})
        self._unsaved = 0
