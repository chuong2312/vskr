"""Kiểm tra môi trường (giai đoạn 0). Không sửa gì, chỉ báo cáo.

    vskr doctor              # kiểm tra nhanh
    vskr doctor --gpu-test   # thêm: chạy thử faster-whisper thật trên GPU (tải model 'tiny' ~75MB)
    vskr doctor --egress     # chỉ kiểm tường lửa egress: thử UDP/TCP tới đích nội bộ, không gửi dữ liệu; thoát mã 1 nếu chưa chắc bị chặn
"""
import errno
import os
import platform
import shutil
import socket
import subprocess
import sys

from . import backup
from .config import data_dir
from .qa import ollama_models, ollama_url


def _run(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=20).stdout.strip()
    except Exception as e:
        return f"LỖI: {e}"


def _cpu_name():
    try:  # Linux/WSL: platform.processor() chỉ trả 'x86_64', tên thật nằm ở /proc/cpuinfo
        with open("/proc/cpuinfo", encoding="utf-8") as f:
            for line in f:
                if line.lower().startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "không rõ"


def _gpu_test(cfg):
    """cuBLAS/cuDNN thường chỉ bị nạp khi chạy suy luận thật, nên phải chạy thử một đoạn âm thanh."""
    import numpy as np
    from faster_whisper import WhisperModel

    a = cfg["asr"]
    try:
        m = WhisperModel("tiny", device=a.get("device", "cuda"), compute_type=a.get("compute_type", "float16"))
        segs, _ = m.transcribe(np.zeros(16000 * 3, dtype=np.float32), vad_filter=False)
        list(segs)
        print(f"gpu-test    : OK (faster-whisper chạy được trên {a.get('device', 'cuda')}, {a.get('compute_type')})")
    except Exception as e:
        print(f"gpu-test    : LỖI {type(e).__name__}: {e}")
        print("              Thường là thiếu/lệch thư viện cuBLAS/cuDNN cho CUDA 12; xem phần cài đặt venv trong README.")


def ollama_report(cfg, names):
    """Dòng báo Ollama của ``vskr doctor``: mỗi model cấu hình dùng (``qa.ollama_models``) đã pull hay chưa.

    ``names`` là tên model Ollama đang có (``/api/tags``); tên cấu hình không ghi tag thì khớp mọi tag.
    """
    parts = []
    for model in ollama_models(cfg):
        has = any(n == model or n.split(":")[0] == model for n in names)
        parts.append(f"'{model}' {'đã có' if has else 'CHƯA pull'}")
    return f"Ollama      : chạy tại {cfg['llm']['base_url']}, {len(names)} model; " + ", ".join(parts)


EGRESS_TIMEOUT = 2.0
EGRESS_UDP_WAIT = 0.3
# (địa chỉ, cổng, có được tường lửa bảo vệ không). Localhost không được bảo vệ vì luật `lo accept` đứng trước.
EGRESS_TARGETS = (("169.254.169.254", 80, True), ("10.0.0.1", 80, True), ("192.168.0.1", 80, True))
_BLOCKED_ERRNOS = {errno.EPERM, errno.EACCES, errno.EHOSTUNREACH}


def gemini_report(cfg):
    """Dòng báo Gemini của ``vskr doctor``: bật/tắt, có khoá chưa, số lượt hôm nay. Không gọi Google, không in khoá."""
    from .llm import gemini

    gcfg = cfg.get("gemini") or {}
    if not gcfg:
        return "Gemini      : không có mục gemini trong models.yaml"
    key = "có khoá" if gemini.api_key() else f"CHƯA có {gemini.API_KEY_ENV} trong .env"
    state = "bật" if gcfg.get("enabled") else "tắt"
    usage = gemini.usage_today(cfg)
    return (f"Gemini      : {state}, {gcfg.get('model')}, {key}, hôm nay đã gọi {usage['used']}/{usage['budget']} lượt"
            f" (ngày {usage['date']} giờ Thái Bình Dương)")


def fallback_report(cfg):
    """Dòng báo chuỗi LLM phụ của ``vskr doctor``: cờ chung và từng bên bật/tắt, có/không có khoá. Không gọi mạng, không in khoá."""
    import os

    section = cfg.get("llm_fallback") or {}
    if not section:
        return "LLM phụ     : không có mục llm_fallback trong models.yaml"
    parts = []
    for provider in section.get("providers") or []:
        env = provider.get("api_key_env", "?")
        key = "có khoá" if os.environ.get(env, "").strip() else f"CHƯA có {env} trong .env"
        parts.append(f"{provider.get('name', '?')} ({'bật' if provider.get('enabled') else 'tắt'}, {key})")
    state = "bật" if section.get("enabled") else "tắt"
    return f"LLM phụ     : {state}; " + (", ".join(parts) or "chưa có nhà cung cấp nào")


def default_gateway(route_file="/proc/net/route"):
    """IPv4 của gateway mặc định đọc từ /proc/net/route, hoặc None nếu không có."""
    try:
        with open(route_file, encoding="utf-8") as f:
            next(f, None)
            for line in f:
                cols = line.split()
                if len(cols) >= 4 and cols[1] == "00000000" and int(cols[3], 16) & 2:
                    return socket.inet_ntoa(int(cols[2], 16).to_bytes(4, "little"))
    except (OSError, ValueError, IndexError):
        pass
    return None


def _classify_error(e):
    """EPERM/EACCES/EHOSTUNREACH (admin-prohibited) là bị chặn; máy đích từ chối kết nối là gói đã ra được."""
    if isinstance(e, ConnectionRefusedError) or e.errno == errno.ECONNREFUSED:
        return "reachable"
    if e.errno in _BLOCKED_ERRNOS:
        return "blocked"
    return "unknown"


def udp_probe(host, port, sock_factory=socket.socket, wait=EGRESS_UDP_WAIT):
    """Tín hiệu chính: UDP connect() rồi gửi datagram rỗng (không có dữ liệu), sau đó đọc lỗi ICMP nếu có.

    Luật DROP ở chuỗi output làm send() báo EPERM ngay; luật REJECT làm lỗi EHOSTUNREACH (admin-prohibited)
    đến ở lần đọc kế. Gửi được mà không lỗi nghĩa là gói đã ra khỏi máy: ``reachable``.
    """
    try:
        s = sock_factory(socket.AF_INET, socket.SOCK_DGRAM)
    except OSError:
        return "unknown"
    try:
        s.settimeout(wait)
        s.connect((host, port))
        s.send(b"")
        s.recv(1)
        return "reachable"
    except (socket.timeout, TimeoutError):
        return "reachable"
    except OSError as e:
        return _classify_error(e)
    finally:
        try:
            s.close()
        except OSError:
            pass


def tcp_probe(host, port, connect=socket.create_connection, timeout=EGRESS_TIMEOUT):
    """Tín hiệu phụ: mở TCP rồi đóng ngay. Luật DROP chỉ làm hết giờ (``unknown``); REJECT làm lỗi ngay (``blocked``)."""
    try:
        conn = connect((host, port), timeout=timeout)
    except OSError as e:
        if isinstance(e, (socket.timeout, TimeoutError)):
            return "unknown"
        return _classify_error(e)
    try:
        conn.close()
    except OSError:
        pass
    return "reachable"


def egress_probe(host, port, connect=socket.create_connection, sock_factory=socket.socket):
    """Trả ``blocked`` / ``reachable`` / ``unknown``: UDP là chính, TCP chỉ dùng khi UDP không kết luận được."""
    r = udp_probe(host, port, sock_factory=sock_factory)
    if r == "unknown":
        r = tcp_probe(host, port, connect=connect)
    return r


def egress_report(connect=socket.create_connection, sock_factory=socket.socket, gateway=None, out=print):
    """In kết quả kiểm tường lửa egress; trả về True chỉ khi MỌI đích nội bộ cần bảo vệ đều bị chặn."""
    targets = list(EGRESS_TARGETS)
    gw = gateway if gateway is not None else default_gateway()
    if gw:
        targets.append((gw, 80, True))
    targets.append(("127.0.0.1", 80, False))
    labels = {"blocked": "BỊ CHẶN", "reachable": "RA ĐƯỢC (không bị chặn)", "unknown": "chưa rõ (hết giờ/không có đường)"}
    results = []
    for host, port, protected in targets:
        r = egress_probe(host, port, connect=connect, sock_factory=sock_factory)
        note = "" if protected else "  [localhost không được tường lửa bảo vệ, kết quả này là dự kiến]"
        out(f"egress      : {host}:{port} -> {labels[r]}{note}")
        if protected:
            results.append(r)
    ok = bool(results) and all(r == "blocked" for r in results)
    if ok:
        out("egress      : OK, mọi đích nội bộ được kiểm đều bị chặn (localhost không nằm trong phạm vi). "
            "Chủ dự án tự quyết định việc đặt VSKR_EGRESS_FIREWALL_CONFIRMED.")
    elif "reachable" in results:
        out("egress      : CHƯA CHẶN. Chạy: sudo bash scripts/ops/egress-firewall.sh apply (xem README).")
    else:
        out("egress      : chưa kết luận được. Xem luật bằng 'sudo bash scripts/ops/egress-firewall.sh status'; "
            "chưa đủ căn cứ để xác nhận có tường lửa.")
    return ok


def main(cfg, gpu_test=False, egress=False):
    """In báo cáo môi trường: Python, CPU, ổ đĩa, ffmpeg, thư viện, GPU/CUDA và Ollama.

    ``gpu_test=True`` thì chạy thử faster-whisper thật trên GPU để kiểm tra cuBLAS/cuDNN.
    ``egress=True`` thì chỉ kiểm tường lửa egress rồi dừng (``egress_report``).
    """
    if egress:
        sys.exit(0 if egress_report() else 1)
    print(f"Python      : {sys.version.split()[0]} ({platform.platform()})")
    print(f"CPU         : {_cpu_name()} | số luồng: {os.cpu_count()}")
    d = data_dir(cfg)
    d.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(d).free / 1e9
    print(f"Ổ đĩa trống : {free:.0f} GB tại {d}" + ("  (nên >= 30 GB)" if free < 30 else ""))
    print(backup.last_backup_line(d))
    print(f"ffmpeg      : {'OK' if shutil.which('ffmpeg') else 'THIẾU (cần cài và thêm vào PATH)'}")
    js = [r for r in ("deno", "node", "bun") if shutil.which(r)]
    print(f"JS runtime  : {', '.join(js) if js else 'THIẾU'}  (một số nền tảng yt-dlp cần deno hoặc node; kiểm tra tài liệu yt-dlp)")
    for mod in ("yt_dlp", "faster_whisper", "ctranslate2", "sentence_transformers", "fastapi", "httpx", "numpy", "scenedetect", "cv2", "PIL"):
        try:
            __import__(mod)
            print(f"{mod:<22}: OK")
        except Exception:
            print(f"{mod:<22}: THIẾU")
    try:
        import ctranslate2

        n = ctranslate2.get_cuda_device_count()
        print(f"ctranslate2 : thấy {n} GPU CUDA (đây là thứ faster-whisper dùng; chưa chứng minh cuBLAS/cuDNN đủ, dùng --gpu-test)")
    except Exception:
        pass
    try:
        import torch

        ok = torch.cuda.is_available()
        print(f"torch       : {torch.__version__}, CUDA={'có' if ok else 'KHÔNG (bình thường nếu embedding.device=cpu)'}")
        if ok:
            free_b, total_b = torch.cuda.mem_get_info()
            print(f"GPU         : {torch.cuda.get_device_name(0)} | VRAM trống {free_b/1e9:.1f}/{total_b/1e9:.1f} GB")
    except Exception:
        print("torch       : chưa cài hoặc lỗi")
    if shutil.which("nvidia-smi"):
        print("nvidia-smi  :", _run(["nvidia-smi", "--query-gpu=name,memory.used,memory.total,temperature.gpu", "--format=csv,noheader"]))
    try:
        import httpx

        lc = cfg["llm"]
        r = httpx.get(ollama_url(lc, "/api/tags"), timeout=5)
        print(ollama_report(cfg, [m["name"] for m in r.json().get("models", [])]))
    except Exception:
        print(f"Ollama      : không kết nối được tại {cfg['llm'].get('base_url')} (chưa chạy hoặc chưa cài)")
    print(gemini_report(cfg))
    print(fallback_report(cfg))
    if gpu_test:
        _gpu_test(cfg)
