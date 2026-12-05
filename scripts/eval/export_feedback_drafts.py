"""Xuất các lượt người học bấm 👎 thành câu hỏi nháp để chủ dự án duyệt và bổ sung đáp án.

    python scripts/eval/export_feedback_drafts.py [--date YYYY-MM-DD]

Ghi ``data/eval/drafts/feedback-YYYY-MM-DD.jsonl`` (đã có tệp đó thì ghi ``feedback-YYYY-MM-DD-2.jsonl``, ``-3``…,
không ghi đè bản nháp chủ dự án có thể đã sửa tay), mỗi dòng ``{id, question, status: "draft", source:
"feedback", retrieved}``. Không có trường nhận dạng (user_id, conversation_id, turn_id), vì admin cũng
không được biết ai đã bấm. Câu hỏi trùng nhau chỉ giữ một dòng. Script KHÔNG BAO GIỜ ghi
``data/eval/questions.jsonl``: nháp chưa có mục ``relevant`` và phải được duyệt tay trước khi đưa vào bộ
câu hỏi đánh giá. Đọc cơ sở dữ liệu qua ``data_dir(cfg)``, nên đổi thư mục dữ liệu bằng cấu hình.
"""
import argparse
import hashlib
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend" / "src"))

from vskr.access import accounts  # noqa: E402
from vskr.config import data_dir, load_config  # noqa: E402


def build_drafts() -> list[dict]:
    """Các câu hỏi nháp từ mọi lượt bị 👎, bỏ câu trùng; chưa có DB thì trả danh sách rỗng."""
    if not accounts._database_path().is_file():
        return []
    drafts, seen = [], set()
    for item in accounts.list_feedback(-1, limit=None)["items"]:
        question = " ".join(item["question"].split())
        if not question or question in seen:
            continue
        seen.add(question)
        drafts.append({
            "id": "fb-" + hashlib.sha1(question.encode("utf-8")).hexdigest()[:10],
            "question": question,
            "status": "draft",
            "source": "feedback",
            "retrieved": [{key: source[key] for key in ("title", "label") if key in source}
                          for source in item["sources"]],
        })
    return drafts


def write_drafts(day: str | None = None) -> Path | None:
    """Ghi tệp nháp của ngày ``day`` (mặc định hôm nay); không có lượt 👎 nào thì không tạo tệp và trả None."""
    drafts = build_drafts()
    if not drafts:
        return None
    folder = data_dir(load_config()) / "eval" / "drafts"
    folder.mkdir(parents=True, exist_ok=True)
    day = day or date.today().isoformat()
    path, n = folder / f"feedback-{day}.jsonl", 2
    while path.exists():  # không ghi đè bản nháp đã có
        path, n = folder / f"feedback-{day}-{n}.jsonl", n + 1
    path.write_text("".join(json.dumps(draft, ensure_ascii=False) + "\n" for draft in drafts), encoding="utf-8")
    return path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Xuất các lượt 👎 thành câu hỏi nháp.")
    parser.add_argument("--date", help="Ngày ghi trong tên tệp (YYYY-MM-DD), mặc định hôm nay.")
    args = parser.parse_args(argv)
    if args.date:
        date.fromisoformat(args.date)
    path = write_drafts(args.date)
    print(f"Đã ghi {path}" if path else "Chưa có lượt 👎 nào để xuất.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
