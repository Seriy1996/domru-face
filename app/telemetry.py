import asyncio
from collections import deque
from datetime import datetime
import io
import os
import socket
import threading
import time
import uuid
from aiohttp import web
from PIL import Image

STATE_LOCK = threading.Lock()
LATEST_CLEAN_IMG: Image.Image | None = None
LATEST_PREVIEW_JPEG: bytes | None = None
LAST_EVENT_TEXT: str = "Ожидание кадров..."
LAST_DETECTED_FACES: list[dict] = []
RESTART_NEEDED: bool = False

STATS_DATA: dict = {
    "stream_ms": 0.0,
    "det_ms": 0.0,
    "rec_ms": 0.0,
    "total_ms": 0.0,
    "budget_ms": 500.0,
    "fps": 0.0,
    "frames_total": 0,
    "stream_uptime": "0 мин",
    "faces_count": 0,
}

RECENT_FACES: deque[dict] = deque(maxlen=6)
DOOR_HISTORY: deque[dict] = deque(maxlen=5)

LAST_CAPTURE_TS: float = 0.0
LAST_FRAME_TS: float = 0.0
LAST_CPU_TICKS: tuple[int, int] | None = None
_CACHED_LOCAL_IP: str | None = None

WS_CLIENTS: set[web.WebSocketResponse] = set()


def register_ws_client(ws: web.WebSocketResponse) -> None:
    WS_CLIENTS.add(ws)


def unregister_ws_client(ws: web.WebSocketResponse) -> None:
    WS_CLIENTS.discard(ws)


def record_door_open(mode: str, door_name: str, ok: bool, who: str = "") -> None:
    ts_str = datetime.now().strftime("%H:%M:%S")
    with STATE_LOCK:
        DOOR_HISTORY.appendleft(
            {
                "time": ts_str,
                "mode": mode,
                "door": door_name,
                "who": who,
                "ok": ok,
            }
        )


def set_stream_status(text: str) -> None:
    global LAST_EVENT_TEXT
    with STATE_LOCK:
        LAST_EVENT_TEXT = text


async def _broadcast_frame_and_status(jpeg_bytes: bytes, snapshot: dict) -> None:
    if not WS_CLIENTS:
        return
    dead: list[web.WebSocketResponse] = []
    for ws in list(WS_CLIENTS):
        if ws.closed:
            dead.append(ws)
            continue
        try:
            await asyncio.wait_for(ws.send_bytes(jpeg_bytes), timeout=2.0)
            await asyncio.wait_for(ws.send_json(snapshot), timeout=2.0)
        except Exception:
            dead.append(ws)
    for ws in dead:
        WS_CLIENTS.discard(ws)


async def broadcast_json(payload: dict) -> None:
    if not WS_CLIENTS:
        return
    dead: list[web.WebSocketResponse] = []
    for ws in list(WS_CLIENTS):
        if ws.closed:
            dead.append(ws)
            continue
        try:
            await asyncio.wait_for(ws.send_json(payload), timeout=2.0)
        except Exception:
            dead.append(ws)
    for ws in dead:
        WS_CLIENTS.discard(ws)


def request_stream_restart() -> None:
    global RESTART_NEEDED
    with STATE_LOCK:
        RESTART_NEEDED = True


def consume_restart_flag() -> bool:
    global RESTART_NEEDED
    with STATE_LOCK:
        if RESTART_NEEDED:
            RESTART_NEEDED = False
            return True
        return False


def get_local_ip() -> str:
    global _CACHED_LOCAL_IP
    if _CACHED_LOCAL_IP:
        return _CACHED_LOCAL_IP
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        ip, _port = s.getsockname()
        _CACHED_LOCAL_IP = ip
        return ip
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


def get_cpu_percent() -> str:
    global LAST_CPU_TICKS
    try:
        with open("/proc/stat", "r", encoding="utf-8") as f:
            first_line = f.readline().strip()
        parts = first_line.split()
        _label, user_s, nice_s, sys_s, idle_s, iowait_s, irq_s, softirq_s, *_ = parts
        idle_ticks = int(idle_s) + int(iowait_s)
        total_ticks = (
            int(user_s)
            + int(nice_s)
            + int(sys_s)
            + idle_ticks
            + int(irq_s)
            + int(softirq_s)
        )

        if LAST_CPU_TICKS is None:
            LAST_CPU_TICKS = (total_ticks, idle_ticks)
            return "—"

        prev_total, prev_idle = LAST_CPU_TICKS
        LAST_CPU_TICKS = (total_ticks, idle_ticks)

        diff_total = total_ticks - prev_total
        diff_idle = idle_ticks - prev_idle
        if diff_total <= 0:
            return "0%"

        usage = 100.0 * (diff_total - diff_idle) / diff_total
        return f"{max(0.0, min(100.0, usage)):.0f}%"
    except Exception:
        return "—"


def get_system_health() -> dict:
    temp_c = "—"
    for path in (
        "/sys/class/thermal/thermal_zone0/temp",
        "/sys/class/thermal/thermal_zone1/temp",
    ):
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    val = int(f.read().strip())
                temp_c = f"{val / 1000:.1f}°C" if val > 1000 else f"{val}°C"
                break
            except Exception:
                pass

    ram_text = "—"
    try:
        meminfo: dict[str, int] = {}
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            for line in f:
                if ":" not in line:
                    continue
                key, val_part = line.split(":", 1)
                num_str = next(iter(val_part.strip().split()), "0")
                if num_str.isdigit():
                    meminfo[key.strip()] = int(num_str)
        total_mb = meminfo.get("MemTotal", 0) // 1024
        avail_mb = meminfo.get("MemAvailable", 0) // 1024
        if total_mb > 0:
            used_mb = max(0, total_mb - avail_mb)
            ram_text = f"{used_mb}/{total_mb} МБ"
    except Exception:
        pass

    return {
        "temp": temp_c,
        "load": get_cpu_percent(),
        "ram": ram_text,
        "ip": get_local_ip(),
    }


def make_face_thumbnail(
    clean_img: Image.Image, box: tuple[int, int, int, int] | list[int]
) -> bytes:
    w, h = clean_img.size
    x1, y1, x2, y2 = box
    bw = max(1, x2 - x1)
    bh = max(1, y2 - y1)
    pad_x, pad_y = int(bw * 0.25), int(bh * 0.25)

    cx1 = max(0, min(w - 1, x1 - pad_x))
    cy1 = max(0, min(h - 1, y1 - pad_y))
    cx2 = max(cx1 + 1, min(w, x2 + pad_x))
    cy2 = max(cy1 + 1, min(h, y2 + pad_y))

    thumb = clean_img.crop((cx1, cy1, cx2, cy2)).resize((240, 240), Image.BILINEAR)
    buf = io.BytesIO()
    thumb.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def update_state(
    clean_img: Image.Image,
    preview_jpeg: bytes,
    status_text: str,
    stream_ms: float = 0.0,
    det_ms: float = 0.0,
    rec_ms: float = 0.0,
    total_ms: float = 0.0,
    budget_ms: float = 500.0,
    stream_started: float = 0.0,
    detected_faces: list[dict] | None = None,
    overlay_faces: list[dict] | None = None,
    faces_count: int = 0,
) -> None:
    global \
        LATEST_CLEAN_IMG, \
        LATEST_PREVIEW_JPEG, \
        LAST_EVENT_TEXT, \
        LAST_DETECTED_FACES, \
        LAST_FRAME_TS, \
        LAST_CAPTURE_TS

    now = time.monotonic()
    fps = (
        (1.0 / (now - LAST_FRAME_TS))
        if LAST_FRAME_TS > 0 and (now - LAST_FRAME_TS) < 10
        else 0.0
    )
    LAST_FRAME_TS = now

    has_clients = bool(WS_CLIENTS)
    faces_copy = list(detected_faces) if detected_faces else []
    overlay_copy = (
        (list(overlay_faces) if overlay_faces is not None else faces_copy)
        if has_clients
        else []
    )

    new_entries: list[dict] = []
    if faces_copy and (now - LAST_CAPTURE_TS) >= 3.0:
        ts_str = datetime.now().strftime("%H:%M:%S")
        for face in faces_copy:
            try:
                thumb_bytes = make_face_thumbnail(clean_img, face["box"])
                new_entries.append(
                    {
                        "id": uuid.uuid4().hex[:8],
                        "time": ts_str,
                        "name": face["name"],
                        "score": round(face["score"], 2),
                        "thumb_jpeg": thumb_bytes,
                        "full_img": clean_img,
                    }
                )
            except Exception as e:
                print(f"[!] Ошибка создания миниатюры: {e}")
        if new_entries:
            LAST_CAPTURE_TS = now

    with STATE_LOCK:
        LATEST_CLEAN_IMG = clean_img
        if preview_jpeg:
            LATEST_PREVIEW_JPEG = preview_jpeg
        LAST_EVENT_TEXT = status_text
        LAST_DETECTED_FACES = overlay_copy

        if has_clients:
            uptime_sec = int(max(0, now - stream_started)) if stream_started else 0
            mins, secs = divmod(uptime_sec, 60)
            STATS_DATA["stream_ms"] = round(stream_ms, 1)
            STATS_DATA["det_ms"] = round(det_ms, 1)
            STATS_DATA["rec_ms"] = round(rec_ms, 1)
            STATS_DATA["total_ms"] = round(total_ms, 1)
            STATS_DATA["budget_ms"] = round(budget_ms, 1)
            STATS_DATA["fps"] = round(fps, 1)
            STATS_DATA["stream_uptime"] = f"{mins}м {secs}с"
            STATS_DATA["faces_count"] = faces_count

        STATS_DATA["frames_total"] += 1

        for entry in reversed(new_entries):
            RECENT_FACES.appendleft(entry)

    if has_clients and preview_jpeg:
        try:
            loop = asyncio.get_running_loop()
            snapshot = get_status_snapshot(faces_count)
            loop.create_task(_broadcast_frame_and_status(preview_jpeg, snapshot))
        except RuntimeError:
            pass


def get_status_snapshot(faces_count: int, include_system: bool = True) -> dict:
    sys_info = get_system_health() if include_system else None
    with STATE_LOCK:
        st = LAST_EVENT_TEXT
        faces = list(LAST_DETECTED_FACES)
        door_logs = list(DOOR_HISTORY)
        stats = dict(STATS_DATA)
        stats["faces_count"] = faces_count
        logs = [
            {
                "id": x["id"],
                "time": x["time"],
                "name": x["name"],
                "score": x["score"],
            }
            for x in RECENT_FACES
        ]
    res: dict = {
        "status": st,
        "faces": faces,
        "door_logs": door_logs,
        "stats": stats,
        "logs": logs,
    }
    if sys_info is not None:
        res["system"] = sys_info
    return res


def get_recent_thumb(capture_id: str) -> bytes | None:
    with STATE_LOCK:
        for item in RECENT_FACES:
            if item["id"] == capture_id:
                return item["thumb_jpeg"]
    return None


def get_recent_full_image(capture_id: str) -> Image.Image | None:
    with STATE_LOCK:
        for item in RECENT_FACES:
            if item["id"] == capture_id:
                return item["full_img"]
    return None


def get_latest_preview() -> bytes | None:
    with STATE_LOCK:
        return LATEST_PREVIEW_JPEG


def get_latest_clean_image() -> Image.Image | None:
    with STATE_LOCK:
        return LATEST_CLEAN_IMG
