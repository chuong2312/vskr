"""Đọc chữ (EasyOCR) trên ảnh đại diện của từng trạng thái slide, để bước gộp và phân loại dùng.

Đầu vào là ``slide_states.<method>.json`` do ``vskr slides`` ghi (cách dò lấy từ ``slide_change.method``).
Với mỗi trạng thái không trống, bước này cắt một ảnh cỡ đầy đủ tại ``frame_t`` (ảnh màn hình đã đứng
yên), đọc chữ bằng engine của mục ``ocr`` trong models.yaml, rồi ghi ``slide_text.<method>.json``. Ảnh
nằm trong ``slide_frames/<method>/`` để truy vết. Sau đó gộp các bản dựng dần của cùng một slide
(:mod:`vskr.pipeline.slide_merge`) và ghi ``slide_groups.<method>.json``; bước gộp chạy lại mỗi lần (rất
nhanh), nên đổi ``slide_ocr.line_match`` hay ``chrome_ratio`` không phải đọc chữ lại.

Bước chạy trong venv của mục ``slide_ocr`` (mặc định ``.venv-vlm``, cùng chỗ với OCR) qua
``pipeline.steps.run_step``, vì EasyOCR cần torch bản CUDA. Thử nghiệm: ingest tự chạy khi
``code_text.ingest: true``, hoặc chạy tay bằng ``vskr slide_ocr --video <id> [--method diff --method knn]``; ``vskr index`` chỉ đọc
``slide_groups`` khi ``chunk.mode: slide``.
"""
import copy
import os
import time
from contextlib import contextmanager

from ..config import video_dir
from ..util import read_json, write_json

# Biến môi trường ghi đè ``slide_change.method`` (cách ghi đè ``VSKR__<MỤC>__<KHOÁ>`` của config).
METHOD_ENV = "VSKR__SLIDE_CHANGE__METHOD"
# Khoá của mục ``ocr`` ảnh hưởng tới kết quả; đổi một khoá thì phải đọc lại.
OCR_KEYS = ("engine", "lang", "score_threshold")


def text_path(vdir, method):
    """File kết quả OCR của một cách dò: ``slide_text.<method>.json``."""
    return vdir / f"slide_text.{method}.json"


def groups_path(vdir, method):
    """File nhóm slide sau khi gộp bản dựng dần: ``slide_groups.<method>.json``."""
    return vdir / f"slide_groups.{method}.json"


def merge_params(cfg):
    """Tham số gộp lấy từ mục ``slide_ocr`` trong models.yaml."""
    from .slide_merge import MERGE_KEYS

    section = cfg["slide_ocr"]
    return {key: section[key] for key in MERGE_KEYS}


def write_groups(vdir, method, states_payload, text_payload, params):
    """Gộp bản dựng dần và ghi ``slide_groups.<method>.json``; trả về nội dung đã ghi."""
    from .slide_merge import merge_payload

    payload = merge_payload(states_payload, text_payload, params)
    write_json(groups_path(vdir, method), payload)
    print(f"[slide_ocr] {states_payload.get('video_id')}: {payload['state_count']} trạng thái → "
          f"{payload['group_count']} slide (gộp {payload['merged_states']} bước dựng dần)")
    return payload


def source_signature(states_payload, ocfg, max_width):
    """Dấu nhận biết đầu vào: tham số dò, phiên bản thuật toán, các mốc ảnh và cấu hình OCR.

    Kết quả cũ chỉ được dùng lại khi dấu này trùng, nên chạy lại ``vskr slides`` hay đổi OCR sẽ đọc lại.
    """
    return {
        "algorithm_version": states_payload.get("algorithm_version"),
        "params": states_payload.get("params"),
        "frame_times": [s.get("frame_t") for s in states_payload.get("states", [])],
        "ocr": {key: ocfg.get(key) for key in OCR_KEYS},
        "max_width": max_width,
    }


def states_to_read(states_payload):
    """Các trạng thái cần đọc chữ: bỏ màn hình trống (đen, trắng, chuyển cảnh)."""
    return [s for s in states_payload.get("states", []) if not s.get("blank")]


def run(cfg, video_ids=None, force=False):
    """Đọc chữ cho các trạng thái slide của từng video; ghi ``slide_text.<method>.json``.

    Video chưa có ``slide_states.<method>.json`` bị bỏ qua kèm lời nhắc chạy ``vskr slides`` trước.
    Engine OCR chỉ được nạp khi có video cần đọc (sau khi bảo Ollama nhả VRAM).
    """
    from .frames import grab_frame
    from .ingest import resolve_source
    from .ocr import _engine
    from .slide_change import params_from, states_path

    method = params_from(cfg)["method"]
    grouping = merge_params(cfg)
    ocfg = cfg.get("ocr", {})
    max_width = int(cfg.get("frames", {}).get("max_width", 1280))
    engine = None
    results = []
    for video_id in video_ids or []:
        vdir = video_dir(cfg, video_id)
        sfile = states_path(vdir, method)
        if not sfile.is_file():
            print(f"[slide_ocr] bỏ qua {video_id}: chưa có {sfile.name}; chạy trước: "
                  f"vskr slides --video {video_id} --method {method}")
            continue
        states_payload = read_json(sfile)
        signature = source_signature(states_payload, ocfg, max_width)
        out = text_path(vdir, method)
        if out.is_file() and not force:
            cached = read_json(out)
            if cached.get("source") == signature:
                print(f"[slide_ocr] dùng lại {out.name} của {video_id} (cùng kết quả dò; --force để đọc lại)")
                write_groups(vdir, method, states_payload, cached, grouping)
                continue
        meta = read_json(vdir / "meta.json")
        vpath = resolve_source(vdir, meta)
        if not meta.get("has_video_file") or vpath is None:
            print(f"[slide_ocr] bỏ qua {video_id}: chưa có file video")
            continue
        if engine is None:
            if ocfg.get("unload_ollama_first", True):
                from ..qa import unload_ollama

                unload_ollama(cfg.get("llm", {}))
            loading = time.time()
            engine = _engine(ocfg)
            print(f"[slide_ocr] đã nạp {ocfg.get('engine', 'easyocr')} ({time.time() - loading:.0f}s)")
        frame_dir = vdir / "slide_frames" / method
        frame_dir.mkdir(parents=True, exist_ok=True)
        started = time.time()
        rows = []
        targets = states_to_read(states_payload)
        for n, state in enumerate(targets, start=1):
            image = frame_dir / f"s_{int(state['id']):04d}.jpg"
            row = {"id": state["id"], "frame_t": state["frame_t"], "path": f"slide_frames/{method}/{image.name}"}
            try:
                grab_frame(vpath, float(state["frame_t"]), image, max_width)
                row["lines"] = engine(image)
            except Exception as exc:  # một ảnh lỗi không được làm mất cả video đã đọc
                row["lines"] = []
                row["error"] = f"{type(exc).__name__}: {exc}"[:300]
                print(f"[slide_ocr] {video_id}: lỗi ở trạng thái {state['id']} ({row['error']}); bỏ qua", flush=True)
            rows.append(row)
            if n % 25 == 0 or n == len(targets):
                elapsed = time.time() - started
                print(f"[slide_ocr] {video_id}: {n}/{len(targets)} trạng thái ({elapsed:.0f}s)", flush=True)
        payload = {"video_id": video_id, "method": method, "source": signature,
                   "seconds": round(time.time() - started, 1),
                   "error_count": sum(1 for r in rows if r.get("error")), "states": rows}
        write_json(out, payload)
        print(f"[slide_ocr] {video_id}: đọc {len(rows)} trạng thái, "
              f"{sum(len(r['lines']) for r in rows)} dòng chữ ({payload['seconds']}s)")
        write_groups(vdir, method, states_payload, payload, grouping)
        results.append(payload)
    return results


def run_methods(cfg, video_ids, methods, force=False, step="slide_ocr"):
    """Chạy ``step`` (qua ``run_step``) cho từng cách dò trong ``methods``; ``None`` là cách trong models.yaml.

    Dùng cho mọi bước đọc kết quả theo cách dò (``slide_ocr``, ``slide_classify``, ``code_text``).

    Tiến trình con trong ``.venv-vlm`` tự đọc lại models.yaml, nên cách dò được truyền cho nó bằng biến môi
    trường ``VSKR__SLIDE_CHANGE__METHOD`` (cách ghi đè cấu hình có sẵn), còn khi chạy ngay trong tiến trình
    này thì bằng bản sao cấu hình. Khi job ingest gọi hàm này trong ``vskr serve``, biến được đặt cho cả tiến
    trình server trong lúc bước chạy: luồng khác gọi ``load_config()`` lúc đó thấy ``slide_change.method``
    đổi, nhưng ngoài các bước slide không code nào của server đọc khoá này (chỉ mục dùng ``chunk.slide_method``).
    """
    from .steps import run_step

    for method in methods or [None]:
        if method is None:
            run_step(cfg, step, video_ids, force=force)
            continue
        run_cfg = copy.deepcopy(cfg)
        run_cfg["slide_change"]["method"] = method
        with _env(METHOD_ENV, method):
            run_step(run_cfg, step, video_ids, force=force)


@contextmanager
def _env(name, value):
    """Đặt tạm một biến môi trường, trả lại giá trị cũ khi xong."""
    old = os.environ.get(name)
    os.environ[name] = value
    try:
        yield
    finally:
        if old is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = old
