"""Nghe so sánh mù hai bản chép lời của cùng một video (A/B) rồi chấm điểm, ví dụ bản ASR thường và bản có hotwords.

``page``: so khớp hai bản theo từ (``difflib``, chữ thường, bỏ dấu câu), lấy những chỗ khác nhau, chọn ``--n-terms`` chỗ
có thuật ngữ chữ Latin (để thấy cả chỗ sửa đúng lẫn chỗ chèn từ không được nói) và ``--n-other`` chỗ khác (để thấy bản
mới có làm hỏng lời tiếng Việt không), rải đều theo thời gian. Mỗi chỗ có một đoạn âm thanh ngắn cắt từ ``audio.wav``
và hai bản chữ xáo ngẫu nhiên thành A/B; trang không ghi tên file, dấu câu hay chữ hoa để không đoán được bản nào là bản
nào. Thứ A/B của từng chỗ ghi ra ``key.json`` riêng (người nghe không mở file này trước khi chấm xong).

``score``: đọc file nhãn tải từ trang và ``key.json``, đếm mỗi bản đúng hơn bao nhiêu chỗ, theo từng nhóm.

    python scripts/eval/compare_transcripts.py page --video <id> --base transcript.json \\
        --other transcript.hotwords.json --out data/eval/drafts/<thư-mục-mới> [--n-terms 20 --n-other 10 --seed 0]
    python scripts/eval/compare_transcripts.py score --key <thư-mục>/key.json --labels <file nhãn tải về>

Không ghi đè: ``--out`` phải là thư mục chưa có. Chỉ đọc dữ liệu của video.
"""
import argparse
import difflib
import html
import json
import random
import re
import subprocess
import sys
from pathlib import Path

from vskr.config import load_config, video_dir
from vskr.pipeline.screen_terms import is_term

_STRIP = ".,;:!?\"'“”‘’()[]{}<>…-–—"
_CONTEXT = 8          # số từ giống nhau hiện thêm ở mỗi bên chỗ khác
_MERGE_GAP = 4        # hai chỗ khác cách nhau ít hơn chừng này từ giống nhau thì gộp làm một
_PAD_S = 1.5          # cắt âm thanh rộng thêm mỗi bên
_MAX_CLIP_S = 40.0


def words(transcript):
    """Các từ đã chuẩn hoá (chữ thường, bỏ dấu câu hai đầu) kèm thời điểm ước lượng (chia đều trong đoạn)."""
    out = []
    for seg in transcript["segments"]:
        tokens = [t.strip(_STRIP).lower() for t in str(seg["text"]).split()]
        tokens = [t for t in tokens if t]
        span = float(seg["end"]) - float(seg["start"])
        for i, token in enumerate(tokens):
            out.append((token, float(seg["start"]) + span * (i + 0.5) / len(tokens)))
    return out


def diff_blocks(base, other):
    """Các chỗ khác nhau ``(i1, i2, j1, j2)`` giữa hai dãy từ, gộp chỗ sát nhau (cách < ``_MERGE_GAP`` từ giống)."""
    matcher = difflib.SequenceMatcher(None, [w for w, _ in base], [w for w, _ in other])
    blocks = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if blocks and i1 - blocks[-1][1] < _MERGE_GAP and j1 - blocks[-1][3] < _MERGE_GAP:
            blocks[-1] = (blocks[-1][0], i2, blocks[-1][2], j2)
        else:
            blocks.append((i1, i2, j1, j2))
    return blocks


def has_term(tokens):
    """``True`` nếu trong các từ có thuật ngữ chữ Latin (cùng quy tắc với hotwords của ASR)."""
    return any(is_term(t) for t in tokens)


def block_time(base, i1, i2):
    """Khoảng thời gian của chỗ khác, lấy theo mốc của bản gốc. Chỗ chỉ bản kia có chữ (``i1 == i2``) thì lấy hai từ
    gốc liền trước và liền sau."""
    if i1 < i2:
        return base[i1][1], base[i2 - 1][1]
    return base[max(i1 - 1, 0)][1], base[min(i1, len(base) - 1)][1]


def pick_evenly(items, n, rng):
    """Chọn ``n`` phần tử rải đều theo thứ tự (mỗi khúc bằng nhau lấy ngẫu nhiên một phần tử)."""
    if len(items) <= n:
        return list(items)
    edges = [round(k * len(items) / n) for k in range(n + 1)]
    return [items[rng.randrange(edges[k], edges[k + 1])] for k in range(n)]


def render(tokens, offset, spans):
    """Chữ hiện trên trang. ``tokens`` là các từ bắt đầu từ chỉ số ``offset`` của cả bản; ``spans`` là các chỗ khác
    ``(đầu, cuối, chính)`` theo chỉ số của cả bản. Chỗ chính tô vàng đậm, chỗ khác nhỏ trong ngữ cảnh tô nhạt (để
    người nghe không tính nhầm vào bản nào); chỗ bản này không có chữ hiện ∅."""
    end = offset + len(tokens)
    parts, pos = [], offset
    for lo, hi, main in sorted(spans):
        visible = offset <= lo <= end if lo == hi else lo < end and hi > offset
        if not visible:
            continue
        lo, hi = max(lo, offset), min(hi, end)
        if lo < pos:
            continue
        parts.extend(html.escape(w) for w in tokens[pos - offset:lo - offset])
        classes = ([] if main else ["minor"]) + ([] if hi > lo else ["gap"])
        inner = html.escape(" ".join(tokens[lo - offset:hi - offset])) if hi > lo else "∅"
        parts.append(f"<mark class='{' '.join(classes)}'>{inner}</mark>" if classes else f"<mark>{inner}</mark>")
        pos = max(hi, lo)
    parts.extend(html.escape(w) for w in tokens[pos - offset:])
    return " ".join(parts)


def build_spots(base_doc, other_doc, n_terms, n_other, seed):
    """Chọn các chỗ để nghe; trả về danh sách chỗ (đã xáo A/B) và khoá."""
    base, other = words(base_doc), words(other_doc)
    rng = random.Random(seed)
    terms, rest = [], []
    blocks = diff_blocks(base, other)
    for i1, i2, j1, j2 in blocks:
        changed = [w for w, _ in base[i1:i2]] + [w for w, _ in other[j1:j2]]
        start, end = block_time(base, i1, i2)
        if end - start > _MAX_CLIP_S - 2 * _PAD_S:
            continue  # chỗ khác quá dài, nghe không nổi
        (terms if has_term(changed) else rest).append((i1, i2, j1, j2, start, end))
    chosen = [("term", b) for b in pick_evenly(terms, n_terms, rng)] + [("other", b) for b in pick_evenly(rest, n_other, rng)]
    chosen.sort(key=lambda item: item[1][4])
    spots, key = [], {}
    for n, (category, (i1, i2, j1, j2, start, end)) in enumerate(chosen, start=1):
        spot_id = f"s{n:02d}"
        clip_start = max(0.0, base[max(0, i1 - _CONTEXT)][1] - _PAD_S)
        clip_end = min(base[min(len(base) - 1, i2 + _CONTEXT - 1)][1] + _PAD_S, clip_start + _MAX_CLIP_S)
        b0, o0 = max(0, i1 - _CONTEXT), max(0, j1 - _CONTEXT)
        texts = {"base": render([w for w, _ in base[b0:i2 + _CONTEXT]], b0,
                                [(a1, a2, (a1, a2) == (i1, i2)) for a1, a2, _, _ in blocks]),
                 "other": render([w for w, _ in other[o0:j2 + _CONTEXT]], o0,
                                 [(c1, c2, (c1, c2) == (j1, j2)) for _, _, c1, c2 in blocks])}
        order = ["base", "other"]
        rng.shuffle(order)
        spots.append({"id": spot_id, "start": round(clip_start, 2), "end": round(clip_end, 2),
                      "A": texts[order[0]], "B": texts[order[1]]})
        key[spot_id] = {"A": order[0], "B": order[1], "category": category, "start": round(start, 2),
                        "end": round(end, 2)}
    return spots, key


def _fmt(seconds):
    s = int(seconds)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


PAGE = """<!doctype html>
<html lang="vi"><head><meta charset="utf-8"><title>Nghe so sánh bản chép lời</title>
<style>
body {{ font-family: system-ui, sans-serif; max-width: 920px; margin: 24px auto; padding: 0 12px; line-height: 1.5; }}
.spot {{ border: 1px solid #ccc; border-radius: 8px; padding: 12px; margin: 14px 0; }}
.spot.done {{ border-color: #2a7; }}
.text {{ margin: 6px 0; }} .text b {{ display: inline-block; width: 22px; }}
mark {{ background: #ffd23f; font-weight: 600; }} mark.minor {{ background: #f1f1f1; font-weight: normal; }}
mark.gap {{ color: #777; }}
label {{ margin-right: 14px; white-space: nowrap; }} textarea {{ width: 100%; }}
#bar {{ position: sticky; top: 0; background: #fff; padding: 8px 0; border-bottom: 1px solid #ddd; }}
</style></head><body>
<h1>Nghe so sánh hai bản chép lời</h1>
<p>Mỗi ô là một chỗ hai bản chép lời khác nhau. <b>Chỉ chấm phần tô vàng đậm</b>; phần tô xám nhạt là chỗ khác nhỏ ở
bên cạnh, không tính. ∅ là bản đó không có chữ ở chỗ này. Bấm phát, nghe kỹ thầy nói gì ở phần tô vàng rồi chọn; nếu
đoạn âm thanh không có chỗ đó hoặc nghe không rõ thì chọn "Không nghe rõ". Chữ đã bỏ dấu câu và chữ hoa ở cả hai bản. Đánh dấu "có từ thầy không nói" nếu bản
đó có từ (thường là thuật ngữ tiếng Anh) mà thầy không hề nói. Nhãn tự lưu trong trình duyệt; xong thì bấm
"Tải file nhãn" và gửi file đó.</p>
<div id="bar"><button id="save">Tải file nhãn</button> <span id="count"></span></div>
{spots}
<script>
const PAGE_ID = {page_id};
const SPOTS = {spot_ids};
const STORE = "asr-ab-" + PAGE_ID;
const labels = JSON.parse(localStorage.getItem(STORE) || "{{}}");
function refresh() {{
  let done = 0;
  for (const id of SPOTS) {{
    const box = document.getElementById(id), lab = labels[id] || {{}};
    box.classList.toggle("done", Boolean(lab.choice));
    if (lab.choice) done += 1;
    for (const input of box.querySelectorAll("input[type=radio]")) input.checked = input.value === lab.choice;
    box.querySelector(".insA").checked = Boolean(lab.inserted_A);
    box.querySelector(".insB").checked = Boolean(lab.inserted_B);
    box.querySelector("textarea").value = lab.note || "";
  }}
  document.getElementById("count").textContent = `Đã chọn ${{done}}/${{SPOTS.length}} chỗ`;
}}
function update(id) {{
  const box = document.getElementById(id), checked = box.querySelector("input[type=radio]:checked");
  labels[id] = {{choice: checked ? checked.value : "", inserted_A: box.querySelector(".insA").checked,
                inserted_B: box.querySelector(".insB").checked, note: box.querySelector("textarea").value}};
  localStorage.setItem(STORE, JSON.stringify(labels));
  refresh();
}}
for (const id of SPOTS) {{
  const box = document.getElementById(id);
  box.addEventListener("change", () => update(id));
  box.querySelector("textarea").addEventListener("input", () => update(id));
  const audio = box.querySelector("audio");
  box.querySelector(".replay").addEventListener("click", () => {{ audio.currentTime = 0; audio.play(); }});
}}
document.getElementById("save").addEventListener("click", () => {{
  const blob = new Blob([JSON.stringify({{page_id: PAGE_ID, labels}}, null, 2)], {{type: "application/json"}});
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = PAGE_ID + ".labels.json";
  link.click();
}});
refresh();
</script></body></html>
"""

SPOT = """<div class="spot" id="{id}">
<div><b>Chỗ {n}</b> · {start}–{end} <audio controls preload="none" src="clips/{id}.m4a"></audio>
<button type="button" class="replay">Nghe lại từ đầu</button></div>
<div class="text"><b>A</b> {A}</div>
<div class="text"><b>B</b> {B}</div>
<div><label><input type="radio" name="{id}" value="A"> A đúng hơn</label>
<label><input type="radio" name="{id}" value="B"> B đúng hơn</label>
<label><input type="radio" name="{id}" value="same"> Ngang nhau</label>
<label><input type="radio" name="{id}" value="both_wrong"> Cả hai sai như nhau</label>
<label><input type="radio" name="{id}" value="unclear"> Không nghe rõ</label></div>
<div><label><input type="checkbox" class="insA"> A có từ thầy không nói</label>
<label><input type="checkbox" class="insB"> B có từ thầy không nói</label></div>
<textarea rows="1" placeholder="Ghi chú (không bắt buộc), ví dụ thầy thực sự nói gì"></textarea>
</div>"""


def page_html(page_id, spots):
    """Trang nghe so sánh: mỗi chỗ một khối, nhãn lưu trong localStorage và tải về thành JSON."""
    body = "\n".join(SPOT.format(n=n, id=s["id"], start=_fmt(s["start"]), end=_fmt(s["end"]), A=s["A"], B=s["B"])
                     for n, s in enumerate(spots, 1))
    return PAGE.format(spots=body, page_id=json.dumps(page_id), spot_ids=json.dumps([s["id"] for s in spots]))


def cut_clip(audio, start, end, out):
    """Cắt ``[start, end]`` giây của ``audio`` thành AAC (``.m4a``) bằng ffmpeg."""
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-n", "-protocol_whitelist", "file,pipe", "-ss", f"{start:.2f}",
         "-i", str(audio), "-t", f"{end - start:.2f}", "-vn", "-ac", "1", "-c:a", "aac", "-b:a", "64k", str(out)],
        capture_output=True, text=True, timeout=300)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg không cắt được {out.name}: {proc.stderr[-400:]}")


def make_page(cfg, video_id, base_name, other_name, out_dir, n_terms, n_other, seed, cut=cut_clip):
    """Ghi ``index.html``, ``clips/`` và ``key.json`` vào ``out_dir`` (thư mục mới); trả về số chỗ theo nhóm."""
    vdir = video_dir(cfg, video_id)
    docs = [json.loads((vdir / name).read_text(encoding="utf-8")) for name in (base_name, other_name)]
    spots, key = build_spots(docs[0], docs[1], n_terms, n_other, seed)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=False)
    (out_dir / "clips").mkdir()
    for spot in spots:
        cut(vdir / "audio.wav", spot["start"], spot["end"], out_dir / "clips" / f"{spot['id']}.m4a")
    page_id = f"{video_id}-{out_dir.name}"
    text = page_html(page_id, spots)
    for leak in (base_name, other_name, "hotword"):
        if leak.lower() in text.lower():
            raise RuntimeError(f"trang lộ thông tin bản chép lời ({leak!r}), không ghi")
    (out_dir / "index.html").write_text(text, encoding="utf-8")
    (out_dir / "key.json").write_text(json.dumps({"video_id": video_id, "page_id": page_id, "base": base_name,
                                                   "other": other_name, "seed": seed, "spots": key},
                                                  ensure_ascii=False, indent=1), encoding="utf-8")
    counts = {"term": 0, "other": 0}
    for item in key.values():
        counts[item["category"]] += 1
    return counts


def score(key, labels):
    """Đếm theo nhóm: chỗ bản gốc / bản kia đúng hơn, ngang, cả hai sai, không nghe rõ, chưa chọn; số chỗ mỗi bản có từ
    không được nói."""
    if labels.get("page_id") != key["page_id"]:
        raise ValueError(f"file nhãn của trang {labels.get('page_id')!r}, khoá của trang {key['page_id']!r}")
    result = {}
    for spot_id, item in key["spots"].items():
        lab = labels["labels"].get(spot_id, {})
        row = result.setdefault(item["category"], {"base": 0, "other": 0, "same": 0, "both_wrong": 0, "unclear": 0,
                                                   "unlabelled": 0, "inserted_base": 0, "inserted_other": 0})
        choice = lab.get("choice") or ""
        if choice in ("A", "B"):
            row[item[choice]] += 1
        elif choice in ("same", "both_wrong", "unclear"):
            row[choice] += 1
        else:
            row["unlabelled"] += 1
        for side in ("A", "B"):
            if lab.get(f"inserted_{side}"):
                row[f"inserted_{item[side]}"] += 1
    return result


def main(argv=None):
    """Dòng lệnh: ``page`` dựng trang nghe, ``score`` chấm sau khi nghe."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("page", help="dựng trang nghe so sánh")
    p.add_argument("--video", required=True)
    p.add_argument("--base", default="transcript.json", help="bản chép lời gốc (mốc thời gian lấy theo bản này)")
    p.add_argument("--other", required=True, help="bản chép lời cần so")
    p.add_argument("--out", required=True, help="thư mục MỚI để ghi trang, đoạn âm thanh và khoá")
    p.add_argument("--n-terms", type=int, default=20)
    p.add_argument("--n-other", type=int, default=10)
    p.add_argument("--seed", type=int, default=0)
    p = sub.add_parser("score", help="chấm sau khi nghe")
    p.add_argument("--key", required=True)
    p.add_argument("--labels", required=True)
    args = ap.parse_args(argv)
    if args.cmd == "page":
        if Path(args.out).exists():
            ap.error(f"{args.out} đã có, chọn thư mục mới (không ghi đè)")
        counts = make_page(load_config(), args.video, args.base, args.other, args.out, args.n_terms, args.n_other,
                           args.seed)
        print(f"Đã ghi {Path(args.out) / 'index.html'}: {counts['term']} chỗ có thuật ngữ, {counts['other']} chỗ khác")
        return 0
    key = json.loads(Path(args.key).read_text(encoding="utf-8"))
    labels = json.loads(Path(args.labels).read_text(encoding="utf-8"))
    names = {"base": key["base"], "other": key["other"]}
    for category, row in score(key, labels).items():
        print(f"[{category}] {names['other']} đúng hơn {row['other']} · {names['base']} đúng hơn {row['base']} · ngang "
              f"{row['same']} · cả hai sai {row['both_wrong']} · không nghe rõ {row['unclear']} · chưa chọn {row['unlabelled']} | "
              f"có từ không được nói: "
              f"{names['other']} {row['inserted_other']}, {names['base']} {row['inserted_base']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
