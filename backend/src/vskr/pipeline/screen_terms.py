"""Thuật ngữ trên màn hình của chính video, dùng làm ``hotwords`` cho ASR (thử nghiệm, bật bằng ``asr.screen_hotwords``).

Căn cứ: SlideSpeech (Wang và cộng sự, ICASSP 2024) lấy từ khoá từ chữ OCR của slide đang chiếu để ASR ưu tiên nhận
đúng chúng (danh sách 50 từ khoá; lỗi ở từ khoá trên tập test giảm 12,70% → 9,32%). Ở đây không huấn luyện lại model
mà dùng ``hotwords`` của faster-whisper: chuỗi này được đưa vào prompt của MỌI cửa sổ 30 giây (``initial_prompt`` chỉ
có tác dụng ở cửa sổ đầu) và bị cắt ở 223 token.

Khác SlideSpeech:
- chọn thuật ngữ theo số lần xuất hiện trên màn hình trong phần đang nhận dạng, không dùng KeyBERT (không thêm thư viện);
- chỉ lấy từ chữ Latin không dấu mà không phải âm tiết tiếng Việt. Whisper nhận tiếng Việt tốt hơn thuật ngữ tiếng
  Anh, và ưu tiên âm tiết tiếng Việt không dấu ("lieu", "Huy") có thể làm lời chép mất dấu;
- OCR đọc chữ tiếng Việt trên slide thành chuỗi lẫn ký tự hay nhầm ("trcng" là "trong", "durg" là "dung", "chva" là
  "chua"). Từ nào đổi MỘT ký tự hay nhầm (c↔o, r↔n, v↔u, l↔i…) mà thành âm tiết tiếng Việt thì coi là tiếng Việt bị
  đọc sai và bỏ; đổi một ký tự mà thành thuật ngữ đã có ("frcm" → "from", "SOL" → "SQL") thì gộp vào thuật ngữ đó.
  Từ gần giống nhau ("PostgreSOL" / "PostgreSQL") cũng gộp về dạng xuất hiện nhiều hơn. Cách này theo hướng psc2code
  (TOSEM 2020) sửa lỗi OCR bằng độ giống của chuỗi.

Các ngưỡng (độ dài 3–30 ký tự, tỉ lệ giống 0,85) và bảng ký tự hay nhầm là tự chọn, cần đo trước khi bật mặc định.
"""
import difflib
import re
from collections import Counter

from ..config import video_dir
from ..retrieval.screen_filter import load_screen_text
from ..util import read_json

# Ký tự tách từ: khoảng trắng, đường dẫn, dấu ngoặc, dấu câu (giữ "_", ".", "+", "#", "-" vì là một phần của tên).
_SEPARATORS = re.compile(r"[\s\\/<>=(),;:\"'`\[\]{}|*!?&@$%^~]+")
_TERM = re.compile(r"[A-Za-z][A-Za-z0-9_.+#-]*\Z")
# Âm tiết tiếng Việt viết không dấu (phụ âm đầu, cụm nguyên âm, phụ âm cuối): "anh", "nguoi", "khuyen", "lieu"…
_VN_SYLLABLE = re.compile(r"(?:ngh|ng|gh|gi|kh|nh|ph|th|tr|ch|qu|[bcdghklmnprstvx])?[aeiouy]{1,4}(?:ch|nh|ng|[cmnpt])?\Z")
_STOPWORDS = frozenset(
    "the and are was were has have had this that these those with your you our its not but can will all any use "
    "used using also more most than then there their they them what when which who how why here just only very "
    "about after before other some such each into over under".split())
# Cặp ký tự OCR hay đọc nhầm (chữ thường), mỗi ký tự ánh xạ tới các ký tự có thể là chữ thật.
_OCR_CONFUSIONS = {"c": "oe", "o": "c0q", "e": "c", "r": "n", "n": "r", "v": "u", "u": "v", "l": "i1", "i": "l1",
                   "1": "li", "0": "o", "q": "o", "5": "s", "s": "5"}
_MIN_LEN, _MAX_LEN = 3, 30
_SIMILAR = 0.85


def ocr_variants(word):
    """Các chuỗi khác ``word`` (chữ thường) đúng một ký tự theo bảng ký tự OCR hay nhầm."""
    lower = word.lower()
    for i, ch in enumerate(lower):
        for alt in _OCR_CONFUSIONS.get(ch, ""):
            yield lower[:i] + alt + lower[i + 1:]


def is_term(word):
    """``True`` nếu ``word`` là thuật ngữ chữ Latin đáng ưu tiên: không phải âm tiết tiếng Việt (kể cả âm tiết bị OCR
    đọc lệch một ký tự hay nhầm), không phải từ nối."""
    if not (_MIN_LEN <= len(word) <= _MAX_LEN) or not _TERM.match(word):
        return False
    lower = word.lower()
    if sum(ch.isalpha() for ch in word) < _MIN_LEN or lower in _STOPWORDS or _VN_SYLLABLE.match(lower):
        return False
    return not any(_VN_SYLLABLE.match(variant) for variant in ocr_variants(lower))


def terms_in(text):
    """Các thuật ngữ trong một dòng chữ, theo thứ tự xuất hiện (mỗi từ một lần)."""
    seen, out = set(), []
    for piece in _SEPARATORS.split(text or ""):
        word = piece.strip(".-")
        if is_term(word) and word.lower() not in seen:
            seen.add(word.lower())
            out.append(word)
    return out


def _similar(a, b):
    """``True`` nếu hai chuỗi giống nhau từ ``_SIMILAR`` trở lên (kiểm nhanh theo độ dài trước khi so đủ)."""
    if 2 * min(len(a), len(b)) / (len(a) + len(b)) < _SIMILAR:
        return False
    matcher = difflib.SequenceMatcher(None, a, b)
    return matcher.quick_ratio() >= _SIMILAR and matcher.ratio() >= _SIMILAR


def rank_terms(texts):
    """Xếp hạng thuật ngữ trong ``texts`` (mỗi phần tử là một lần chữ xuất hiện trên màn hình).

    Điểm của một thuật ngữ là số lần xuất hiện có chứa nó (không phân biệt hoa thường); dạng viết là dạng gặp nhiều
    nhất. Thuật ngữ khác một thuật ngữ điểm cao hơn đúng một ký tự hay nhầm, hoặc giống nó từ ``_SIMILAR`` trở lên,
    thì gộp vào đó (cộng điểm). Trả về
    ``[(thuật ngữ, điểm)]`` theo điểm giảm dần, bằng điểm thì theo lần xuất hiện đầu.
    """
    counts, forms, first = Counter(), {}, {}
    for text in texts:
        for word in terms_in(text):
            key = word.lower()
            counts[key] += 1
            forms.setdefault(key, Counter())[word] += 1
            first.setdefault(key, len(first))
    kept = []
    for key in sorted(counts, key=lambda k: (-counts[k], first[k])):
        variants = set(ocr_variants(key))
        twin = next((i for i, (other, _) in enumerate(kept) if other in variants or _similar(key, other)), None)
        if twin is None:
            kept.append((key, counts[key]))
        else:
            kept[twin] = (kept[twin][0], kept[twin][1] + counts[key])
    kept.sort(key=lambda item: -item[1])  # sắp xếp ổn định: bằng điểm thì giữ thứ tự cũ
    return [(forms[key].most_common(1)[0][0], score) for key, score in kept]


def fit_terms(ranked, max_terms, max_tokens, count_tokens):
    """Lấy thuật ngữ theo thứ tự xếp hạng tới khi đủ ``max_terms`` hoặc chuỗi ``", ".join(...)`` vượt ``max_tokens``.

    ``count_tokens(chuỗi)`` đếm token như faster-whisper đếm ``hotwords``. Thuật ngữ làm chuỗi vượt ngân sách bị bỏ qua,
    thuật ngữ ngắn hơn phía sau vẫn được xét.
    """
    chosen = []
    for term, _ in ranked:
        if len(chosen) >= max_terms:
            break
        if count_tokens(", ".join(chosen + [term])) <= max_tokens:
            chosen.append(term)
    return chosen


def load_sources(cfg, video_id):
    """Chữ trên màn hình của một video: ``[(start, end, text)]`` từ ``screen_text.json`` (đã lọc chữ rác như lúc lập
    chỉ mục) và từng dòng của ``code_text.<chunk.code_text_method>.json`` (chữ code do Qwen chép), nếu có."""
    vdir = video_dir(cfg, video_id)
    rows, _ = load_screen_text(vdir, cfg["chunk"].get("screen_text_filter") or {})
    sources = [(float(r["start"]), float(r["end"]), str(r["text"])) for r in rows]
    method = cfg["chunk"].get("code_text_method")
    code_file = vdir / f"code_text.{method}.json"
    if method and code_file.is_file():
        for row in read_json(code_file).get("rows", []):
            lines = row.get("lines") or str(row.get("text") or "").splitlines()
            sources.extend((float(row["start"]), float(row["end"]), str(line)) for line in lines)
    return sources


def part_terms(sources, start, end, max_terms, max_tokens, count_tokens):
    """Thuật ngữ cho phần âm thanh ``[start, end]`` giây: chỉ xét chữ có mặt trên màn hình trong phần đó."""
    texts = [text for s, e, text in sources if s <= end and e >= start]
    return fit_terms(rank_terms(texts), max_terms, max_tokens, count_tokens)


def approx_tokens(text):
    """Ước lượng số token khi không có tokenizer của Whisper (chỉ dùng để xem trước): đo trên danh sách thuật ngữ
    thật, khoảng 2,5 ký tự mỗi token ("PostgreSQL, DBeaver, pgAdmin, wecommit_dev, explain": 51 ký tự, 20 token)."""
    return len(text) * 2 // 5 + 1
