"""Tạo trang gán nhãn loại màn hình (slide, code, terminal, khác) theo đoạn thời gian, để đo ``vskr slide_classify``.

Script cắt ảnh nhỏ cứ ``--every`` giây một ảnh trong đoạn [``--start``, ``--end``] của video (mặc định
10 phút đầu, cùng đoạn với trang gán nhãn đổi slide), rồi ghi một trang HTML mở trên máy: không cần mạng,
không gửi gì ra ngoài. Trên trang, bấm vào ảnh ĐẦU TIÊN của mỗi đoạn có loại màn hình mới; mỗi lần bấm đổi
loại: slide → code → terminal → khác → bỏ mốc. Các ảnh sau mang loại của mốc gần nhất phía trước (hiện viền
mờ), nên chỉ cần bấm ở chỗ loại màn hình đổi, và ảnh đầu tiên phải có mốc. Nhãn theo thời gian nên dùng được
cho mọi cách dò (diff, knn). Lựa chọn được lưu trong trình duyệt; bấm "Tải file nhãn", rồi chép file tải về
vào ``data/eval/slides/<video_id>.screen.json``.

Cách phân loại (giống câu hỏi gửi model): slide là slide trình chiếu (tiêu đề, gạch đầu dòng, hình, bảng);
code là trình soạn code hoặc IDE đang hiện mã nguồn; terminal là cửa sổ dòng lệnh cùng kết quả lệnh; khác là
mọi thứ còn lại (người hoặc webcam chiếm màn hình, trang web, màn hình desktop, màn hình trống).

    python scripts/eval/label_screen_kinds.py --video user-4a6f11cb6615
    python scripts/eval/label_screen_kinds.py --video <id> --start 600 --end 1200 --every 5

Nếu đã có file nhãn cho cùng đoạn thời gian (mặc định ``data/eval/slides/<video_id>.screen.json``, hoặc
``--labels``), trang nạp sẵn các mốc đó. Ảnh và trang nằm trong ``data/eval/slides/<video_id>/screen/``
(git bỏ qua); chạy lại sẽ xoá ảnh ``t_*.jpg`` cũ trong thư mục đó rồi cắt lại.
"""
import argparse
import html
import json
import subprocess
from pathlib import Path

from vskr.config import data_dir, load_config, video_dir
from vskr.pipeline.ingest import resolve_source
from vskr.pipeline.slide_classify import LABELS
from vskr.util import fmt_time, read_json

try:  # chạy trong bộ test (scripts là gói)
    from scripts.eval.label_slide_changes import thumb_times, thumbnail_cmd
except ModuleNotFoundError:  # chạy trực tiếp bằng python scripts/eval/label_screen_kinds.py
    from label_slide_changes import thumb_times, thumbnail_cmd

LABEL_NAMES = {"slide": "slide", "code": "code", "terminal": "terminal", "other": "khác"}
# Mã màu đủ 6 chữ số vì viền mờ ghép thêm 2 chữ số độ trong suốt.
COLORS = {"slide": "#dd2222", "code": "#1565c0", "terminal": "#2e7d32", "other": "#777777"}


def initial_segments(labels_payload, start, end):
    """Mốc nạp sẵn từ file nhãn cũ: danh sách ``[giây, loại]`` theo thời gian.

    Chỉ dùng khi file nhãn có cùng đoạn [start, end]; mốc có loại lạ bị bỏ.
    """
    if not labels_payload:
        return []
    if float(labels_payload.get("start", 0.0)) != float(start) or float(labels_payload.get("end", -1)) != float(end):
        return []
    return sorted([float(t), kind] for t, kind in labels_payload.get("segments", []) if kind in LABELS)


def build_screen_page(video_id, title, items, start, end, every, initial=None):
    """Trang HTML gán nhãn loại màn hình. ``items`` là danh sách (giây, ảnh tương đối); ``initial`` là mốc nạp sẵn."""
    figures = "\n".join(
        f'<figure data-t="{t}"><img src="{html.escape(src)}" loading="lazy" alt="">'
        f"<figcaption>{fmt_time(t)}<span></span></figcaption></figure>"
        for t, src in items
    )
    settings = json.dumps({"video_id": video_id, "start": start, "end": end, "every": every},
                          ensure_ascii=False).replace("</", "<\\/")
    preset = json.dumps(initial or []).replace("</", "<\\/")
    names = json.dumps(LABEL_NAMES, ensure_ascii=False)
    order = json.dumps(list(LABELS))
    styles = "\n".join(
        f"figure.mark-{k} {{ border-color: {c}; }}\nfigure.in-{k} {{ border-color: {c}55; }}\n"
        f"figure.mark-{k} span, figure.in-{k} span {{ color: {c}; }}"
        for k, c in COLORS.items()
    )
    legend = " → ".join(f'<b style="color:{COLORS[k]}">{LABEL_NAMES[k]}</b>' for k in LABELS)
    counts = " · ".join(f'{LABEL_NAMES[k]} <b id="count-{k}">0</b>' for k in LABELS)
    return f"""<!doctype html>
<html lang="vi">
<head>
<meta charset="utf-8">
<title>Gán nhãn loại màn hình – {html.escape(title)}</title>
<style>
body {{ font-family: system-ui, sans-serif; margin: 16px; background: #f6f6f6; color: #222; }}
header {{ position: sticky; top: 0; background: #f6f6f6; padding: 8px 0; z-index: 1; }}
.grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 8px; }}
figure {{ margin: 0; background: #fff; border: 4px solid transparent; cursor: pointer; }}
figure img {{ width: 100%; display: block; }}
figcaption {{ font-size: 13px; padding: 2px 6px; }}
figcaption span {{ font-weight: 600; margin-left: 6px; }}
figure[class^="mark-"] figcaption span::before {{ content: "▶ "; }}
{styles}
#warn {{ color: #b00; font-weight: 600; }}
button {{ font-size: 15px; padding: 6px 14px; }}
</style>
</head>
<body>
<header>
<h1>Gán nhãn loại màn hình: {html.escape(title)}</h1>
<p>Bấm vào <b>ảnh đầu tiên</b> của mỗi đoạn có loại màn hình mới. Mỗi lần bấm đổi loại: {legend} → bỏ mốc.
Ảnh sau mốc mang loại của mốc (viền mờ). <b>slide</b>: slide trình chiếu; <b>code</b>: trình soạn code/IDE;
<b>terminal</b>: dòng lệnh và kết quả lệnh; <b>khác</b>: webcam, trang web, desktop, màn hình trống.
Ảnh cứ {every:g} giây một ảnh, từ {fmt_time(start)} đến {fmt_time(end)}.</p>
<p><button id="save">Tải file nhãn</button> <button id="reload">Nạp lại từ file nhãn</button>
Mốc: <b id="count">0</b> · Số ảnh theo loại: {counts} <span id="warn"></span>
Chép file tải về vào <code>data/eval/slides/{html.escape(video_id)}.screen.json</code>.</p>
</header>
<div class="grid">
{figures}
</div>
<script>
const SETTINGS = {settings};
const PRESET = {preset};
const NAMES = {names};
const ORDER = {order};
// Khoá gồm cả bước ảnh: đổi --every thì mốc cũ không còn ảnh tương ứng.
const KEY = ["vskr-screen-labels", SETTINGS.video_id, SETTINGS.start, SETTINGS.end, SETTINGS.every].join("-");
function loadSaved() {{
  const raw = JSON.parse(localStorage.getItem(KEY) || "null");
  return new Map(Array.isArray(raw) ? raw : PRESET);
}}
let marks = loadSaved();
function refresh() {{
  const figs = [...document.querySelectorAll("figure")];
  const count = Object.fromEntries(ORDER.map((k) => [k, 0]));
  let current = null;
  for (const fig of figs) {{
    const t = Number(fig.dataset.t);
    const marked = marks.has(t);
    if (marked) current = marks.get(t);
    fig.className = current ? (marked ? "mark-" : "in-") + current : "";
    fig.querySelector("span").textContent = current ? NAMES[current] : "";
    if (current) count[current] += 1;
  }}
  document.getElementById("count").textContent = marks.size;
  for (const k of ORDER) document.getElementById("count-" + k).textContent = count[k];
  const first = figs.length ? Number(figs[0].dataset.t) : null;
  document.getElementById("warn").textContent =
    first !== null && !marks.has(first) ? "Ảnh đầu tiên chưa có mốc: các ảnh trước mốc đầu sẽ không được chấm." : "";
  localStorage.setItem(KEY, JSON.stringify([...marks]));
}}
document.querySelector(".grid").addEventListener("click", (event) => {{
  const fig = event.target.closest("figure");
  if (!fig) return;
  const t = Number(fig.dataset.t);
  // Chưa có mốc → slide → code → terminal → khác → bỏ mốc.
  const next = marks.has(t) ? ORDER[ORDER.indexOf(marks.get(t)) + 1] : ORDER[0];
  if (next) marks.set(t, next); else marks.delete(t);
  refresh();
}});
const reload = document.getElementById("reload");
reload.disabled = PRESET.length === 0;
reload.addEventListener("click", () => {{
  if (!confirm("Bỏ các mốc đang có trên trang và nạp lại từ file nhãn?")) return;
  marks = new Map(PRESET);
  refresh();
}});
document.getElementById("save").addEventListener("click", () => {{
  const segments = [...marks].sort((a, b) => a[0] - b[0]);
  const labels = {{...SETTINGS, segments, labeled_at: new Date().toISOString()}};
  const blob = new Blob([JSON.stringify(labels, null, 2)], {{type: "application/json"}});
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = SETTINGS.video_id + ".screen.json";
  link.click();
  URL.revokeObjectURL(link.href);
}});
refresh();
</script>
</body>
</html>
"""


def main():
    """Cắt ảnh nhỏ và ghi trang gán nhãn loại màn hình cho một video."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--video", required=True, help="video_id")
    ap.add_argument("--start", type=float, default=0.0, help="giây bắt đầu (mặc định 0)")
    ap.add_argument("--end", type=float, default=600.0, help="giây kết thúc (mặc định 600 = 10 phút)")
    ap.add_argument("--every", type=float, default=5.0, help="khoảng cách giữa hai ảnh, giây (mặc định 5)")
    ap.add_argument("--width", type=int, default=320, help="chiều rộng ảnh nhỏ, px (mặc định 320)")
    ap.add_argument("--labels", help="file nhãn để nạp sẵn (mặc định data/eval/slides/<video_id>.screen.json nếu có)")
    args = ap.parse_args()

    cfg = load_config()
    vdir = video_dir(cfg, args.video)
    meta = read_json(vdir / "meta.json")
    vpath = resolve_source(vdir, meta)
    if not meta.get("has_video_file") or vpath is None:
        ap.error(f"{args.video}: chưa có file video.")
    end = min(args.end, float(meta.get("duration") or args.end))
    if end <= args.start or args.every <= 0:
        ap.error("đoạn thời gian hoặc --every không hợp lệ.")

    slides_dir = data_dir(cfg) / "eval" / "slides"
    labels_file = Path(args.labels) if args.labels else slides_dir / f"{args.video}.screen.json"
    preset = initial_segments(read_json(labels_file), args.start, end) if labels_file.is_file() else []
    out_dir = slides_dir / args.video / "screen"
    thumbs = out_dir / "thumbs"
    thumbs.mkdir(parents=True, exist_ok=True)
    for old in thumbs.glob("t_*.jpg"):
        old.unlink()
    subprocess.run(
        thumbnail_cmd(vpath, args.start, end, args.every, args.width, thumbs / "t_%05d.jpg"),
        check=True, timeout=3600,
    )
    files = sorted(thumbs.glob("t_*.jpg"))
    items = [(t, f"thumbs/{p.name}") for t, p in zip(thumb_times(len(files), args.start, args.every), files)]
    page = out_dir / "label.html"
    page.write_text(
        build_screen_page(args.video, meta.get("title") or args.video, items, args.start, end, args.every, preset),
        encoding="utf-8",
    )
    print(f"[nhãn] {len(items)} ảnh, nạp sẵn {len(preset)} mốc, trang: {page}")
    # Dùng đường dẫn đầy đủ: WSL không phải lúc nào cũng có thư mục của Windows trong PATH.
    print(f'Mở trên Windows: /mnt/c/Windows/explorer.exe "$(wslpath -w {Path(page).resolve()})"')


if __name__ == "__main__":
    main()
