"""HyDE (Gao et al. 2022, "Precise Zero-Shot Dense Retrieval without Relevance Labels").

Nhờ Ollama viết một đoạn trả lời giả định ngắn cho câu hỏi; ``Retriever.search`` tìm bằng cả câu hỏi gốc lẫn đoạn
này (nhúng như passage). Đoạn giả định chỉ dùng để tìm kiếm: không đưa vào câu trả lời và không trả về client.
"""
import logging
import re
import time

log = logging.getLogger(__name__)

MAX_PASSAGE_WORDS = 120


def build_prompt(question):
    """Lời nhắc tiếng Việt: viết đoạn trả lời ngắn như lời giảng, chỉ để làm mồi tìm kiếm."""
    return (
        "Hãy viết một đoạn ngắn (không quá 80 từ) bằng tiếng Việt, theo giọng giảng bài, trả lời câu hỏi sau như thể "
        "trích từ một bài giảng video. Đoạn này chỉ dùng để tìm kiếm nên chỉ cần dùng đúng các thuật ngữ và cách diễn đạt "
        "mà bài giảng có thể dùng; không cần chắc chắn đúng. Chỉ trả về đoạn văn, không giải thích thêm.\n\n"
        f"Câu hỏi: {question}"
    )


def generate_passage(cfg, question):
    """Trả về ``(đoạn giả định hoặc None, số giây)``; Ollama lỗi hoặc trả rỗng thì đoạn là ``None``."""
    from ..qa import call_ollama

    rcfg = cfg["retrieval"]
    lcfg = {**cfg["llm"], "model": rcfg["hyde_model"], "num_predict": int(rcfg["hyde_max_tokens"])}
    t0 = time.time()
    try:
        reply = call_ollama(lcfg, [{"role": "user", "content": build_prompt(question)}])
    except Exception as exc:
        log.warning("HyDE không sinh được đoạn giả định, tìm bằng câu hỏi gốc: %s", exc)
        return None, round(time.time() - t0, 3)
    words = re.sub(r"\s+", " ", str(reply or "")).strip().split()
    passage = " ".join(words[:MAX_PASSAGE_WORDS])
    return (passage or None), round(time.time() - t0, 3)
