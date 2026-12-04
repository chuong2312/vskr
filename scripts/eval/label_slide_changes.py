"""Tạo trang gán nhãn thời điểm nội dung trên màn hình đổi, để đo bộ dò trạng thái slide.

Script cắt ảnh nhỏ cứ ``--every`` giây một ảnh trong đoạn [``--start``, ``--end``] của video (mặc định
10 phút đầu), rồi ghi một trang HTML mở trên máy: không cần mạng, không gửi gì ra ngoài. Trên trang, bấm
vào ảnh ĐẦU TIÊN có nội dung mới; bấm lần nữa để đổi loại: lần 1 là "slide mới" (cả màn hình đổi), lần 2 là
"thêm nội dung" (thêm node, mũi tên, dòng chữ, dòng code lên slide đang có), lần 3 bỏ chọn. Không bấm khi
chỉ con trỏ chuột, webcam hay khung chat đổi. Lựa chọn được lưu trong trình duyệt nên tải lại trang không
mất. Bấm "Tải file nhãn", rồi chép file tải về vào ``data/eval/slides/<video_id>.json``.

Nếu đã có file nhãn cho cùng đoạn thời gian (mặc định ``data/eval/slides/<video_id>.json``, hoặc
``--labels``), trang nạp sẵn các nhãn đó; nhãn chưa có loại hiện khung xám gạch đứt để đánh dấu lại.
Lựa chọn đã lưu trong trình duyệt được ưu tiên; nút "Nạp lại từ file nhãn" bỏ chúng và nạp lại file. File
nhãn giữ danh sách ``changes`` như cũ và thêm ``kinds`` (giây → ``slide`` hoặc ``partial``).

    python scripts/eval/label_slide_changes.py --video user-4a6f11cb6615
    python scripts/eval/label_slide_changes.py --video <id> --start 600 --end 1200 --every 2

Ảnh và trang nằm trong ``data/eval/slides/<video_id>/`` (git bỏ qua). Chạy lại sẽ xoá ảnh ``t_*.jpg``
cũ trong thư mục đó rồi cắt lại.
"""
import argparse
import html
import json
import subprocess
from pathlib import Path

from vskr.config import data_dir, load_config, video_dir
from vskr.pipeline.ingest import resolve_source
from vskr.util import fmt_time, read_json


def thumbnail_cmd(video_path, start, end, every, width, pattern):
    """Lệnh ffmpeg cắt ảnh nhỏ cứ ``every`` giây một ảnh trong đoạn [start, end]."""
    return [
        "ffmpeg", "-y", "-nostdin", "-loglevel", "error", "-protocol_whitelist", "file,pipe",
        "-ss", f"{float(start):.2f}", "-t", f"{float(end) - float(start):.2f}", "-i", str(video_path),
        "-an", "-sn", "-vf", f"fps=1/{float(every)},scale={int(width)}:-2", "-q:v", "4", str(pattern),
    ]


def thumb_times(count, start, every):
    """Giây ứng với từng ảnh: ảnh thứ k (đếm từ 0) ở ``start + k * every``."""
    return [round(float(start) + k * float(every), 2) for k in range(count)]


KINDS = ("slide", "partial")


def initial_labels(labels_payload, start, end):
    """Nhãn nạp sẵn từ một file nhãn cũ: danh sách ``[giây, loại hoặc None]``.

    Chỉ dùng khi file nhãn có cùng đoạn [start, end]; loại lạ hoặc thiếu thành ``None`` (chưa chọn loại).
    """
    if not labels_payload:
        return []
    if float(labels_payload.get("start", 0.0)) != float(start) or float(labels_payload.get("end", -1)) != float(end):
        return []
    kinds = {float(t): kind for t, kind in (labels_payload.get("kinds") or {}).items()}
    out = []
    for t in sorted({float(t) for t in labels_payload.get("changes", [])}):
        kind = kinds.get(t)
        out.append([t, kind if kind in KINDS else None])
    return out


def build_label_page(video_id, title, items, start, end, every, initial=None):
    """Trang HTML gán nhãn. ``items`` là danh sách (giây, đường dẫn ảnh tương đối); ``initial`` là nhãn nạp sẵn."""
    figures = "\n".join(
        f'<figure data-t="{t}"><img src="{html.escape(src)}" loading="lazy" alt="">'
        f"<figcaption>{fmt_time(t)}</figcaption></figure>"
        for t, src in items
    )
    settings = json.dumps({"video_id": video_id, "start": start, "end": end, "every": every},
                          ensure_ascii=False).replace("</", "<\\/")
    preset = json.dumps(initial or []).replace("</", "<\\/")
    return f"""<!doctype html>
<html lang="vi">
<head>
<meta charset="utf-8">
<title>Gán nhãn đổi nội dung – {html.escape(title)}</title>
<style>
body {{ font-family: system-ui, sans-serif; margin: 16px; background: #f6f6f6; color: #222; }}
header {{ position: sticky; top: 0; background: #f6f6f6; padding: 8px 0; z-index: 1; }}
.grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(240px, 1fr)); gap: 8px; }}
figure {{ margin: 0; background: #fff; border: 3px solid transparent; cursor: pointer; }}
figure.slide {{ border-color: #d22; }}
figure.partial {{ border-color: #1565c0; }}
figure.unknown {{ border: 3px dashed #888; }}
figure img {{ width: 100%; display: block; }}
figcaption {{ font-size: 13px; padding: 2px 6px; }}
figure.slide figcaption::after {{ content: " · slide mới"; color: #d22; font-weight: 600; }}
figure.partial figcaption::after {{ content: " · thêm nội dung"; color: #1565c0; font-weight: 600; }}
figure.unknown figcaption::after {{ content: " · chưa chọn loại"; color: #666; font-weight: 600; }}
button {{ font-size: 15px; padding: 6px 14px; }}
</style>
</head>
<body>
<header>
<h1>Gán nhãn đổi nội dung: {html.escape(title)}</h1>
<p>Bấm vào <b>ảnh đầu tiên</b> có nội dung mới. Bấm lần 1: <b style="color:#d22">slide mới</b> (cả màn hình đổi);
lần 2: <b style="color:#1565c0">thêm nội dung</b> (thêm node, mũi tên, dòng chữ, dòng code lên slide đang có);
lần 3: bỏ chọn. Không bấm khi chỉ con trỏ chuột, webcam hay khung chat đổi.
Ảnh cứ {every:g} giây một ảnh, từ {fmt_time(start)} đến {fmt_time(end)}.</p>
<p><button id="save">Tải file nhãn</button> <button id="reload">Nạp lại từ file nhãn</button> Đã chọn: <b id="count">0</b>
(slide mới <b id="count-slide">0</b> · thêm nội dung <b id="count-partial">0</b> ·
chưa chọn loại <b id="count-unknown">0</b>).
Chép file tải về vào <code>data/eval/slides/{html.escape(video_id)}.json</code>.</p>
</header>
<div class="grid">
{figures}
</div>
<script>
const SETTINGS = {settings};
const PRESET = {preset};
const KEY = "vskr-slide-labels-" + SETTINGS.video_id + "-" + SETTINGS.start + "-" + SETTINGS.end;
// Lưu dạng [[giây, loại]]; bản cũ của trang lưu mảng giây, đọc vào thành "chưa chọn loại".
function loadSaved() {{
  const raw = JSON.parse(localStorage.getItem(KEY) || "null");
  if (!Array.isArray(raw)) return new Map(PRESET);
  return new Map(raw.map((item) => Array.isArray(item) ? item : [item, null]));
}}
let chosen = loadSaved();
const NEXT = {{slide: "partial", partial: undefined}};
function refresh() {{
  for (const fig of document.querySelectorAll("figure")) {{
    const t = Number(fig.dataset.t);
    const kind = chosen.has(t) ? (chosen.get(t) || "unknown") : "";
    for (const name of ["slide", "partial", "unknown"]) fig.classList.toggle(name, name === kind);
  }}
  const kinds = [...chosen.values()];
  document.getElementById("count").textContent = chosen.size;
  document.getElementById("count-slide").textContent = kinds.filter((k) => k === "slide").length;
  document.getElementById("count-partial").textContent = kinds.filter((k) => k === "partial").length;
  document.getElementById("count-unknown").textContent = kinds.filter((k) => !k).length;
  localStorage.setItem(KEY, JSON.stringify([...chosen]));
}}
document.querySelector(".grid").addEventListener("click", (event) => {{
  const fig = event.target.closest("figure");
  if (!fig) return;
  const t = Number(fig.dataset.t);
  // Chưa chọn hoặc chưa có loại → slide mới → thêm nội dung → bỏ chọn.
  const current = chosen.has(t) ? chosen.get(t) : undefined;
  const next = current ? NEXT[current] : "slide";
  if (next) chosen.set(t, next); else chosen.delete(t);
  refresh();
}});
// Trình duyệt giữ lựa chọn cũ và ưu tiên nó hơn file nhãn; nút này bỏ lựa chọn trong trình duyệt và nạp lại file.
const reload = document.getElementById("reload");
reload.disabled = PRESET.length === 0;
reload.addEventListener("click", () => {{
  if (!confirm("Bỏ các lựa chọn đang có trên trang và nạp lại từ file nhãn?")) return;
  chosen = new Map(PRESET);
  refresh();
}});
document.getElementById("save").addEventListener("click", () => {{
  const changes = [...chosen.keys()].sort((a, b) => a - b);
  const kinds = {{}};
  for (const t of changes) if (chosen.get(t)) kinds[String(t)] = chosen.get(t);
  const labels = {{...SETTINGS, changes, kinds, labeled_at: new Date().toISOString()}};
  const blob = new Blob([JSON.stringify(labels, null, 2)], {{type: "application/json"}});
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = SETTINGS.video_id + ".json";
  link.click();
  URL.revokeObjectURL(link.href);
}});
refresh();
</script>
</body>
</html>
"""


def main():
    """Cắt ảnh nhỏ và ghi trang gán nhãn cho một video."""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--video", required=True, help="video_id")
    ap.add_argument("--start", type=float, default=0.0, help="giây bắt đầu (mặc định 0)")
    ap.add_argument("--end", type=float, default=600.0, help="giây kết thúc (mặc định 600 = 10 phút)")
    ap.add_argument("--every", type=float, default=2.0, help="khoảng cách giữa hai ảnh, giây (mặc định 2)")
    ap.add_argument("--width", type=int, default=320, help="chiều rộng ảnh nhỏ, px (mặc định 320)")
    ap.add_argument("--labels", help="file nhãn để nạp sẵn (mặc định data/eval/slides/<video_id>.json nếu có)")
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
    labels_file = Path(args.labels) if args.labels else slides_dir / f"{args.video}.json"
    preset = initial_labels(read_json(labels_file), args.start, end) if labels_file.is_file() else []
    out_dir = slides_dir / args.video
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
        build_label_page(args.video, meta.get("title") or args.video, items, args.start, end, args.every, preset),
        encoding="utf-8",
    )
    print(f"[nhãn] {len(items)} ảnh, nạp sẵn {len(preset)} nhãn, trang: {page}")
    # Dùng đường dẫn đầy đủ: WSL không phải lúc nào cũng có thư mục của Windows trong PATH.
    print(f'Mở trên Windows: /mnt/c/Windows/explorer.exe "$(wslpath -w {Path(page).resolve()})"')


if __name__ == "__main__":
    main()
