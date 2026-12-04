"""Dò trạng thái nội dung trên màn hình của video bài giảng (slide, sơ đồ vẽ dần, code).

Có hai cách dò, chọn bằng ``slide_change.method`` (hoặc ``vskr slides --method``):

- ``diff`` (bản 1): một trạng thái mới bắt đầu khi đủ nhiều điểm ảnh đổi so với **trạng thái đã giữ gần
  nhất** và màn hình đứng yên lại trong vài mẫu liên tiếp. Vì so với trạng thái đã giữ chứ không so với mẫu
  liền trước, việc giảng viên thêm từng node hay từng dòng lên cùng một slide vẫn được cộng dồn và bắt được.
  Đốm nhỏ cỡ con trỏ chuột bị bỏ qua; animation và chớp sáng bị bỏ vì chưa đứng yên.
- ``knn`` (bản 2, theo cách phổ biến trong cộng đồng: bài "Video to slides converter" của LearnOpenCV và
  video2pdfslides): khử nền bằng ``cv2.createBackgroundSubtractorKNN``. Khi tỉ lệ tiền cảnh vượt
  ``knn_motion_ratio`` là có chuyển động; khi nó tụt dưới ``knn_still_ratio`` thì màn hình đã yên và chụp
  một trạng thái (ngưỡng trễ hai mức như video2pdfslides). Ở 1 mẫu/giây mô hình nền cần vài mẫu mới "nuốt"
  nội dung mới, nên trạng thái bắt đầu ở mẫu đầu tiên có chuyển động, còn ảnh đại diện là mẫu đã yên. Thay
  đổi nhỏ (thêm một node) nằm giữa hai ngưỡng nên cách này thường bỏ qua; đó là đặc điểm của cách gốc.
  Mô hình nền cũng còn nhớ slide vừa rời đi một lúc (thử trên ảnh giả: khoảng 30–40 giây với tham số mặc
  định), nên quay lại slide đó ngay sau khi rời không thành chuyển động và không được chụp.

Ở cả hai cách, điểm ảnh đổi liên tục suốt video (webcam, khung chat, đồng hồ) bị bỏ khỏi phép so. Sau khi
dò, mỗi trạng thái được so với **mọi** trạng thái đã giữ trước nó để nhận ra lúc giảng viên quay lại một
slide cũ (``duplicate_of``); xem ``mark_duplicates``.

Mỗi trạng thái có ``kind``: ``start`` (trạng thái đầu video), ``slide`` (vùng đổi trải khắp màn hình,
thường là slide mới) hoặc ``partial`` (đổi một chỗ: thêm hay sửa nội dung trên slide đang có). Slide mới
cùng mẫu nền chỉ đổi phần chữ nên phân loại theo độ trải rộng của vùng đổi, không theo số điểm ảnh đổi.
``bbox`` là khung bao vùng vừa đổi, theo tỉ lệ 0–1 của khung hình, để sau này cắt gửi đúng phần chênh.

Bản thử nghiệm: ingest tự chạy bước này khi ``code_text.ingest: true`` (``handlers.jobs._run_slide_steps``), hoặc chạy tay bằng ``vskr slides --video <id>``; ``vskr index`` chỉ đọc
kết quả khi ``chunk.mode: slide``. Kết quả nằm trong ``slide_states.<method>.json``, kèm các lần đổi bị loại
và lý do để truy vết. Bước kiểm bằng chữ OCR và gộp bước dựng dần nằm ở ``vskr slide_ocr``.
"""
import subprocess
import tempfile
import time

import cv2
import numpy as np

from ..config import video_dir
from ..util import read_json, write_json
from .frames import hamming
from .ingest import resolve_source

# Đổi khi thay thuật toán, để kết quả cũ không bị dùng lại nhầm.
ALGORITHM_VERSION = 2
METHODS = ("diff", "knn")
PARAM_KEYS = (
    "method", "sample_fps", "work_width", "pixel_threshold", "min_blob_area", "min_change_area",
    "stable_frames", "stable_area", "busy_ratio", "slide_area", "ignore_top", "ignore_bottom",
    "knn_history", "knn_dist2_threshold", "knn_warmup", "knn_still_ratio", "knn_motion_ratio",
    "dedup_hash_dist", "dedup_ssim",
)
# Nới vùng đổi theo chiều ngang nhiều hơn chiều dọc để các chữ cái cạnh nhau gộp thành một đốm: một dòng
# chữ mới không bị coi là nhiều đốm nhỏ như con trỏ chuột. Kích thước (rộng, cao) tính cho ảnh rộng ~256 px.
_MERGE_KERNEL = (5, 3)
# Sau khi bỏ vùng đổi liên tục mà phần còn lại để so ít hơn tỉ lệ này thì coi là video không có slide
# (ví dụ chỉ quay camera) và không chia trạng thái.
_MIN_COMPARED_RATIO = 0.2
_BLANK_STD = 4.0          # độ lệch chuẩn độ sáng dưới mức này: màn hình trống (đen, trắng, chuyển cảnh)
_MAX_REJECTED = 500       # chỉ ghi chi tiết chừng này lần bị loại; tổng số vẫn được đếm
# Hằng số của SSIM theo bài gốc (Wang và cộng sự, 2004): cửa sổ Gauss 11×11, sigma 1,5; K1 = 0,01, K2 = 0,03.
_SSIM_C1 = (0.01 * 255) ** 2
_SSIM_C2 = (0.03 * 255) ** 2


# ---------- logic thuần (có test) ----------
def ignore_mask(frames, pixel_threshold, busy_ratio, ignore_top=0.0, ignore_bottom=0.0):
    """Mặt nạ các điểm ảnh bỏ khỏi phép so (True = bỏ qua).

    Gồm điểm ảnh đổi ở ít nhất ``busy_ratio`` số cặp mẫu liền nhau (webcam, khung chat, đồng hồ), nới
    thêm 1 điểm ảnh quanh vùng đó, và hai dải trên/dưới theo tỉ lệ chiều cao.
    """
    height, width = frames[0].shape
    mask = np.zeros((height, width), dtype=bool)
    if len(frames) >= 3:
        counts = np.zeros((height, width), dtype=np.uint32)
        for prev, cur in zip(frames, frames[1:]):
            counts += cv2.absdiff(prev, cur) > pixel_threshold
        busy = counts >= busy_ratio * (len(frames) - 1)
        if busy.any():
            busy = cv2.dilate(busy.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
        mask |= busy
    top = int(round(height * float(ignore_top)))
    bottom = int(round(height * float(ignore_bottom)))
    if top:
        mask[:top] = True
    if bottom:
        mask[height - bottom:] = True
    return mask


def change_area(a, b, ignore, pixel_threshold, min_blob_area):
    """Tỉ lệ vùng so sánh bị đổi giữa hai ảnh xám, sau khi bỏ đốm nhỏ; kèm khung bao vùng đổi.

    Điểm ảnh lệch hơn ``pixel_threshold`` được nới ra (gộp chữ cái thành dòng), rồi đốm nào nhỏ hơn
    ``min_blob_area`` (tỉ lệ khung hình) bị bỏ. Tỉ lệ tính trên phần đã nới. Trả về
    ``(tỉ lệ, [x0, y0, x1, y1])`` với toạ độ theo tỉ lệ 0–1, hoặc ``(0.0, None)`` nếu không có gì đổi.
    """
    diff = (cv2.absdiff(a, b) > pixel_threshold) & ~ignore
    if not diff.any():
        return 0.0, None
    kernel = np.ones((_MERGE_KERNEL[1], _MERGE_KERNEL[0]), np.uint8)
    merged = cv2.dilate(diff.astype(np.uint8), kernel)
    merged[ignore] = 0
    count, _labels, stats, _centroids = cv2.connectedComponentsWithStats(merged, connectivity=8)
    height, width = a.shape
    min_pixels = float(min_blob_area) * height * width
    kept = [i for i in range(1, count) if stats[i, cv2.CC_STAT_AREA] >= min_pixels]
    if not kept:
        return 0.0, None
    compared = int((~ignore).sum())
    area = sum(int(stats[i, cv2.CC_STAT_AREA]) for i in kept) / compared
    x0 = min(int(stats[i, cv2.CC_STAT_LEFT]) for i in kept)
    y0 = min(int(stats[i, cv2.CC_STAT_TOP]) for i in kept)
    x1 = max(int(stats[i, cv2.CC_STAT_LEFT] + stats[i, cv2.CC_STAT_WIDTH]) for i in kept)
    y1 = max(int(stats[i, cv2.CC_STAT_TOP] + stats[i, cv2.CC_STAT_HEIGHT]) for i in kept)
    return area, [round(x0 / width, 3), round(y0 / height, 3), round(x1 / width, 3), round(y1 / height, 3)]


def gray_dhash(image, ignore=None):
    """Mã dHash 64 bit của một ảnh xám numpy (cùng cách với ``frames.dhash``, nhưng không cần file ảnh).

    Điểm ảnh trong vùng bỏ qua được tô 0 trước khi băm, để webcam hay khung chat không làm lệch mã.
    """
    img = image
    if ignore is not None and ignore.any():
        img = image.copy()
        img[ignore] = 0
    small = cv2.resize(img, (9, 8), interpolation=cv2.INTER_AREA).astype(np.int16)
    bits = 0
    for bit in (small[:, :-1] > small[:, 1:]).ravel():
        bits = (bits << 1) | int(bit)
    return bits


def ssim(a, b, ignore=None):
    """Chỉ số SSIM trung bình giữa hai ảnh xám cùng cỡ (1 = giống hệt), chỉ tính trên vùng không bị bỏ qua.

    Viết theo công thức gốc của Wang và cộng sự (2004) bằng OpenCV, không cần thêm thư viện.
    """
    a = a.astype(np.float64)
    b = b.astype(np.float64)

    def blur(x):
        return cv2.GaussianBlur(x, (11, 11), 1.5)

    mu_a, mu_b = blur(a), blur(b)
    var_a = blur(a * a) - mu_a * mu_a
    var_b = blur(b * b) - mu_b * mu_b
    cov = blur(a * b) - mu_a * mu_b
    index = ((2 * mu_a * mu_b + _SSIM_C1) * (2 * cov + _SSIM_C2)) / (
        (mu_a * mu_a + mu_b * mu_b + _SSIM_C1) * (var_a + var_b + _SSIM_C2))
    if ignore is not None and (~ignore).any():
        return float(index[~ignore].mean())
    return float(index.mean())


def _state(index, start, frame_t, kind, change, bbox, frame, ignore):
    """Một bản ghi trạng thái; ``end`` được điền khi biết trạng thái kế tiếp."""
    return {
        "id": index,
        "start": round(float(start), 2),
        "end": round(float(start), 2),
        "frame_t": round(float(frame_t), 2),
        "kind": kind,
        "change_area": None if change is None else round(float(change), 4),
        "bbox": bbox,
        "blank": bool(float(frame[~ignore].std()) < _BLANK_STD),
    }


class _Rejections:
    """Sổ ghi các lần đổi bị loại: đếm hết, nhưng chỉ ghi chi tiết ``_MAX_REJECTED`` lần đầu."""

    def __init__(self):
        self.count = 0
        self.items = []

    def add(self, start, end, reason):
        self.count += 1
        if len(self.items) < _MAX_REJECTED:
            self.items.append({"start": round(float(start), 2), "end": round(float(end), 2), "reason": reason})


def _classify(ref, frame, ignore, p):
    """Vùng đổi, khung bao và loại (``slide`` hay ``partial``) của ``frame`` so với trạng thái ``ref``."""
    change, bbox = change_area(ref, frame, ignore, p["pixel_threshold"], p["min_blob_area"])
    spread = (bbox[2] - bbox[0]) * (bbox[3] - bbox[1]) if bbox else 0.0
    return change, bbox, ("slide" if spread >= p["slide_area"] else "partial")


def _detect_diff(frames, times, p, ignore, log):
    """Cách ``diff``: so với trạng thái đã giữ, chốt khi đứng yên. Trả về (trạng thái, chỉ số ảnh đại diện).

    Trạng thái mới được chốt khi mẫu khác trạng thái đã giữ ít nhất ``min_change_area`` và đứng yên
    ``stable_frames`` mẫu liên tiếp (hai mẫu liền nhau lệch dưới ``stable_area``); trạng thái bắt đầu ở mẫu
    đầu tiên của đoạn đứng yên đó.
    """
    def area(a, b):
        return change_area(a, b, ignore, p["pixel_threshold"], p["min_blob_area"])[0]

    ref = frames[0]
    states = [_state(0, times[0], times[0], "start", None, None, ref, ignore)]
    picks = [0]
    episode = None    # mẫu đầu tiên khác trạng thái đã giữ (để ghi lý do nếu lần đổi này bị loại)
    run_start = None  # mẫu đầu của đoạn đứng yên đang xét
    for i in range(1, len(frames)):
        if area(ref, frames[i]) < p["min_change_area"]:
            if episode is not None:
                log.add(times[episode], times[i], "thoáng qua rồi trở lại như cũ")
            episode = run_start = None
            continue
        if episode is None:
            episode = i
        moving = area(frames[i - 1], frames[i]) >= p["stable_area"]
        if run_start is None or moving:
            run_start = i
        if i - run_start + 1 >= int(p["stable_frames"]):
            change, bbox, kind = _classify(ref, frames[i], ignore, p)
            states.append(_state(len(states), times[run_start], times[i], kind, change, bbox, frames[i], ignore))
            picks.append(i)
            ref = frames[i]
            episode = run_start = None
    if episode is not None:
        log.add(times[episode], times[-1], "chưa đứng yên tới hết video")
    return states, picks


def _detect_knn(frames, times, p, ignore, log):
    """Cách ``knn``: khử nền KNN với ngưỡng trễ hai mức. Trả về (trạng thái, chỉ số ảnh đại diện).

    Tỉ lệ tiền cảnh tính trên vùng được so (đã bỏ webcam, khung chat). Vượt ``knn_motion_ratio`` thì "có
    chuyển động"; sau đó tụt dưới ``knn_still_ratio`` thì chụp mẫu đó làm ảnh đại diện, còn trạng thái bắt
    đầu ở mẫu đầu tiên có chuyển động. ``knn_warmup`` mẫu đầu chỉ để mô hình nền học, không xét.
    """
    subtractor = cv2.createBackgroundSubtractorKNN(
        history=int(p["knn_history"]), dist2Threshold=float(p["knn_dist2_threshold"]), detectShadows=False)
    compared = ~ignore
    compared_count = max(1, int(compared.sum()))
    states = [_state(0, times[0], times[0], "start", None, None, frames[0], ignore)]
    picks = [0]
    motion_start = None
    for i, frame in enumerate(frames):
        foreground = subtractor.apply(frame)
        if i < int(p["knn_warmup"]):
            continue
        ratio = int(np.count_nonzero(foreground[compared])) / compared_count
        if motion_start is None:
            if ratio >= p["knn_motion_ratio"]:
                motion_start = i
        elif ratio < p["knn_still_ratio"]:
            change, bbox, kind = _classify(frames[picks[-1]], frame, ignore, p)
            states.append(_state(len(states), times[motion_start], times[i], kind, change, bbox, frame, ignore))
            picks.append(i)
            motion_start = None
    if motion_start is not None:
        log.add(times[motion_start], times[-1], "chưa đứng yên tới hết video")
    return states, picks


def mark_duplicates(states, picks, frames, ignore, params, log):
    """So mỗi trạng thái với **mọi** trạng thái đã giữ trước nó; gắn ``duplicate_of`` khi quay lại slide cũ.

    Hai ảnh coi là cùng nội dung khi qua đủ ba lớp kiểm, từ rẻ đến đắt:
    1. dHash lệch không quá ``dedup_hash_dist`` bit (lọc nhanh, như bước hậu xử lý của LearnOpenCV);
    2. SSIM ít nhất ``dedup_ssim``;
    3. vùng đổi giữa hai ảnh dưới ``min_change_area``. SSIM của cả khung gần như không đổi khi chỉ thêm một
       node (docs/DECISIONS.md, 2026-11-28), nên thiếu lớp này thì mọi lần "thêm nội dung" đều bị coi là trùng.

    Trạng thái trùng với trạng thái liền trước không phải trạng thái mới (ví dụ con trỏ quét qua rồi màn hình
    trở lại như cũ): bị bỏ và ghi lý do. Trạng thái trùng với một trạng thái cũ hơn vẫn giữ trên dòng thời
    gian (thời gian giảng viên quay lại slide đó là có thật), chỉ thêm ``duplicate_of`` = id của trạng thái gốc.
    Trả về (trạng thái, chỉ số ảnh) sau khi lọc, đã đánh số lại ``id`` và tính lại ``end``.
    """
    p = params
    kept, kept_picks, hashes = [], [], []
    for state, pick in zip(states, picks):
        frame = frames[pick]
        code = gray_dhash(frame, ignore)
        original = None
        for k in range(len(kept) - 1, -1, -1):
            other = frames[kept_picks[k]]
            if hamming(code, hashes[k]) > int(p["dedup_hash_dist"]):
                continue
            if ssim(frame, other, ignore) < float(p["dedup_ssim"]):
                continue
            if change_area(other, frame, ignore, p["pixel_threshold"], p["min_blob_area"])[0] >= p["min_change_area"]:
                continue
            original = k
            break
        if original is not None and original == len(kept) - 1:
            log.add(state["start"], state["frame_t"], "giống trạng thái liền trước")
            continue
        state = dict(state, id=len(kept))
        if original is not None:
            source = kept[original]
            state["duplicate_of"] = source["duplicate_of"] if source["duplicate_of"] is not None else source["id"]
        else:
            state["duplicate_of"] = None
        kept.append(state)
        kept_picks.append(pick)
        hashes.append(code)
    for current, following in zip(kept, kept[1:]):
        current["end"] = following["start"]
    return kept, kept_picks


def detect_states(frames, times, params):
    """Chia dãy ảnh xám đã thu nhỏ (cùng cỡ) thành các trạng thái nội dung. Hàm thuần, không đọc file.

    ``times[i]`` là giây của ``frames[i]``; ``params["method"]`` chọn cách dò (``diff`` hoặc ``knn``).
    """
    p = params
    method = p.get("method", "diff")
    if method not in METHODS:
        raise ValueError(f"cách dò không hợp lệ: {method!r} (chọn một trong {', '.join(METHODS)})")
    if not frames:
        return {"status": "empty", "method": method, "ignored_ratio": 0.0, "state_count": 0, "unique_count": 0,
                "states": [], "rejected_count": 0, "rejected": []}
    ignore = ignore_mask(frames, p["pixel_threshold"], p["busy_ratio"], p["ignore_top"], p["ignore_bottom"])
    ignored_ratio = round(float(ignore.mean()), 3)
    if 1.0 - ignored_ratio < _MIN_COMPARED_RATIO:
        return {"status": "too_dynamic", "method": method, "ignored_ratio": ignored_ratio, "state_count": 0,
                "unique_count": 0, "states": [], "rejected_count": 0, "rejected": []}

    log = _Rejections()
    detector = _detect_knn if method == "knn" else _detect_diff
    states, picks = detector(frames, times, p, ignore, log)
    states, _picks = mark_duplicates(states, picks, frames, ignore, p, log)
    states[-1]["end"] = round(float(times[-1]), 2)
    log.items.sort(key=lambda item: item["start"])
    return {"status": "complete", "method": method, "ignored_ratio": ignored_ratio, "state_count": len(states),
            "unique_count": sum(1 for s in states if s["duplicate_of"] is None), "states": states,
            "rejected_count": log.count, "rejected": log.items}


def work_size(src_width, src_height, width):
    """Cỡ ảnh (rộng, cao) để so: thu về chiều rộng ``width`` (không phóng to), giữ tỉ lệ, cạnh chẵn."""
    w = min(int(width), int(src_width))
    w -= w % 2
    h = max(2, int(round(src_height * w / src_width / 2)) * 2)
    return w, h


def params_from(cfg, method=None):
    """Tham số dò trạng thái lấy từ mục ``slide_change`` trong models.yaml; ``method`` (nếu có) thay cách dò."""
    section = cfg["slide_change"]
    params = {key: section[key] for key in PARAM_KEYS}
    if method is not None:
        params["method"] = method
    if params["method"] not in METHODS:
        raise ValueError(f"slide_change.method không hợp lệ: {params['method']!r} (chọn một trong {', '.join(METHODS)})")
    return params


def states_path(vdir, method):
    """File kết quả của một cách dò: ``slide_states.<method>.json``, để hai cách nằm cạnh nhau mà so."""
    return vdir / f"slide_states.{method}.json"


# ---------- phần chạy thật (cần ffmpeg, ffprobe) ----------
def probe_size(video_path):
    """Chiều rộng, chiều cao của luồng hình đầu tiên, đọc bằng ffprobe."""
    out = subprocess.run(
        [
            "ffprobe", "-v", "error", "-protocol_whitelist", "file,pipe", "-select_streams", "v:0",
            "-show_entries", "stream=width,height", "-of", "csv=p=0", str(video_path),
        ],
        capture_output=True, text=True, check=True, timeout=120,
    )
    width, height = (int(x) for x in out.stdout.strip().splitlines()[0].split(",")[:2])
    return width, height


def read_gray_frames(video_path, fps, size):
    """Giải mã video một lần: ``fps`` ảnh xám mỗi giây, cỡ ``size`` (rộng, cao), làm mờ nhẹ để bớt nhiễu nén.

    Ảnh đọc thẳng từ pipe của ffmpeg, không ghi ra đĩa. Toàn bộ ảnh được giữ trong RAM vì bước tìm vùng
    đổi liên tục cần cả video: ảnh 256×144 ở 1 mẫu/giây tốn khoảng 133 MB cho mỗi giờ video.
    """
    width, height = size
    cmd = [
        "ffmpeg", "-nostdin", "-loglevel", "error", "-protocol_whitelist", "file,pipe",
        "-i", str(video_path), "-an", "-sn",
        "-vf", f"fps={fps},scale={width}:{height}:flags=area,format=gray",
        "-f", "rawvideo", "-pix_fmt", "gray", "pipe:1",
    ]
    frame_bytes = width * height
    frames = []
    with tempfile.TemporaryFile() as errors:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=errors)
        try:
            while True:
                buf = proc.stdout.read(frame_bytes)
                if len(buf) < frame_bytes:
                    break
                image = np.frombuffer(buf, dtype=np.uint8).reshape(height, width)
                frames.append(cv2.GaussianBlur(image, (3, 3), 0))
        finally:
            proc.stdout.close()
            code = proc.wait()
        if code != 0:
            errors.seek(0)
            detail = errors.read().decode("utf-8", "replace").strip()[-500:]
            raise RuntimeError(f"ffmpeg giải mã lỗi (mã {code}): {detail}")
    return frames


def run(cfg, video_id, force=False, method=None):
    """Dò trạng thái cho một video và ghi ``slide_states.<method>.json``.

    ``method`` thay ``slide_change.method`` cho lần chạy này. Đã có file với cùng tham số và cùng phiên bản
    thuật toán thì dùng lại, trừ khi ``force``.
    """
    params = params_from(cfg, method)
    vdir = video_dir(cfg, video_id)
    meta = read_json(vdir / "meta.json")
    vpath = resolve_source(vdir, meta)
    if not meta.get("has_video_file") or vpath is None:
        raise RuntimeError(f"{video_id}: chưa có file video nên không dò được trạng thái slide.")
    out = states_path(vdir, params["method"])
    if out.is_file() and not force:
        cached = read_json(out)
        if cached.get("params") == params and cached.get("algorithm_version") == ALGORITHM_VERSION:
            print(f"[slides] bỏ qua {video_id} (đã có {out.name} cùng tham số, dùng --force để chạy lại)")
            return cached

    t0 = time.time()
    size = work_size(*probe_size(vpath), params["work_width"])
    frames = read_gray_frames(vpath, params["sample_fps"], size)
    t_decode = time.time() - t0
    times = [i / float(params["sample_fps"]) for i in range(len(frames))]
    result = detect_states(frames, times, params)
    duration = meta.get("duration")
    if result["states"] and duration:
        result["states"][-1]["end"] = round(float(duration), 2)
    payload = {
        "video_id": video_id,
        "algorithm_version": ALGORITHM_VERSION,
        "params": params,
        "frame_size": list(size),
        "sample_count": len(frames),
        **result,
        "decode_seconds": round(t_decode, 1),
        "total_seconds": round(time.time() - t0, 1),
    }
    write_json(out, payload)
    kinds = {}
    for state in result["states"]:
        kinds[state["kind"]] = kinds.get(state["kind"], 0) + 1
    print(
        f"[slides] {video_id} ({params['method']}): {len(frames)} mẫu, {result['state_count']} trạng thái "
        f"{kinds}, {result['state_count'] - result['unique_count']} lần quay lại slide cũ, "
        f"{result['rejected_count']} lần đổi bị loại, bỏ {result['ignored_ratio']:.0%} màn hình "
        f"({payload['total_seconds']:.0f}s, trạng thái: {result['status']})"
    )
    return payload
