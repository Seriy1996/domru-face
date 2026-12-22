import asyncio
from collections import deque
import re

from app.domru_api import DomruClient

DEFAULT_TARGET_SIDE = 528
_VIDEO_DIM_RE = re.compile(r"Video:.*?\b(\d{2,5})x(\d{2,5})\b")


def calc_target_side(
    width: int, height: int, target_side: int = DEFAULT_TARGET_SIDE
) -> int:
    if width <= 0 or height <= 0:
        return 0
    return min(max(240, target_side), width, height)


def _parse_fps_fraction(raw: str) -> int:
    raw = raw.strip()
    if "/" in raw:
        num_s, den_s = raw.split("/", 1)
        if num_s.isdigit() and den_s.isdigit() and int(den_s) > 0:
            val = round(int(num_s) / int(den_s))
            return val if 1 <= val <= 120 else 0
    if raw.replace(".", "", 1).isdigit():
        val = round(float(raw))
        return val if 1 <= val <= 120 else 0
    return 0


async def fetch_domru_stream_url(
    tokens_file: str, camera_id: str, light_stream: bool
) -> str:
    ls_val = 1 if light_stream else 0
    client = DomruClient(tokens_file=tokens_file)
    data = await client.get_json(
        f"/rest/v1/forpost/cameras/{camera_id}/video?LightStream={ls_val}&Format=H264"
    )
    url = (data.get("data") or {}).get("URL")
    return url or await client.get_stream_url(camera_id)


async def probe_stream_info(
    stream_source: str, stream_url: str
) -> tuple[int, int, int, int]:
    """Возвращает (width, height, fps, bitrate_kbps) видеопотока через ffprobe."""
    is_live = (
        stream_source == "domru"
        or stream_url.lower().startswith("rtsp://")
        or ".m3u8" in stream_url.lower()
    )
    args = ["ffprobe", "-v", "error"]
    if is_live:
        args.extend(
            [
                "-timeout",
                "5000000",
                "-analyzeduration",
                "1000000",
                "-probesize",
                "1000000",
            ]
        )
    if stream_url.lower().startswith("rtsp://"):
        args.extend(["-rtsp_transport", "tcp"])
    args.extend(
        [
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height,r_frame_rate,avg_frame_rate,bit_rate:format=bit_rate",
            "-of",
            "default=noprint_wrappers=1",
            stream_url,
        ]
    )

    proc = await asyncio.create_subprocess_exec(
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=12.0)
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        try:
            await asyncio.wait_for(proc.wait(), timeout=2.0)
        except asyncio.TimeoutError:
            pass
        raise ValueError("Таймаут подключения к видеопотоку (12 сек)")

    kv: dict[str, str] = {}
    for line in out.decode("utf-8", errors="ignore").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            key = k.strip()
            val = v.strip()
            if key not in kv or kv[key] in ("", "N/A", "0"):
                kv[key] = val

    w = int(kv["width"]) if kv.get("width", "").isdigit() else 0
    h = int(kv["height"]) if kv.get("height", "").isdigit() else 0
    fps = _parse_fps_fraction(kv.get("avg_frame_rate", "")) or _parse_fps_fraction(
        kv.get("r_frame_rate", "")
    )
    raw_br = int(kv["bit_rate"]) if kv.get("bit_rate", "").isdigit() else 0
    bitrate_kbps = round(raw_br / 1000) if raw_br > 0 else 0

    if w > 0 and h > 0:
        return w, h, fps, bitrate_kbps

    err_msg = err.decode("utf-8", errors="ignore").strip().splitlines()
    last_err = err_msg[-1] if err_msg else "не удалось прочитать видеодорожку"
    raise ValueError(f"Ошибка потока: {last_err}")


def build_ffmpeg_args(
    stream_source: str,
    stream_url: str,
    fps: int,
    crop_pct: int,
    known_side: int = 0,
    target_side: int = DEFAULT_TARGET_SIDE,
) -> list[str]:
    max_side = max(240, target_side)
    vf_filter = (
        f"fps={fps},"
        f"crop=min(iw\\,ih):min(iw\\,ih):(iw-min(iw\\,ih))*{crop_pct}/100:(ih-min(iw\\,ih))/2,"
        f"scale='min({max_side},iw)':'min({max_side},ih)':flags=fast_bilinear"
    )

    is_live = (
        stream_source == "domru"
        or stream_url.lower().startswith("rtsp://")
        or ".m3u8" in stream_url.lower()
    )
    args = [
        "ffmpeg",
        "-loglevel",
        "error" if known_side > 0 else "info",
        "-nostats",
        "-threads",
        "2",
        "-skip_loop_filter",
        "noref",
    ]

    if is_live:
        args.extend(
            [
                "-timeout",
                "5000000",
                "-fflags",
                "nobuffer+discardcorrupt",
                "-flags",
                "low_delay",
                "-analyzeduration",
                "500000",
                "-probesize",
                "500000",
            ]
        )

    else:
        args.extend(["-re", "-stream_loop", "-1"])

    if stream_url.lower().startswith("rtsp://"):
        args.extend(["-rtsp_transport", "tcp"])

    args.extend(
        [
            "-i",
            stream_url,
            "-an",
            "-vf",
            vf_filter,
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "pipe:1",
        ]
    )
    return args


async def start_ffmpeg_process(
    stream_source: str,
    stream_url: str,
    fps: int,
    crop_pct: int,
    known_side: int = 0,
    target_side: int = DEFAULT_TARGET_SIDE,
) -> asyncio.subprocess.Process:
    args = build_ffmpeg_args(
        stream_source,
        stream_url,
        fps,
        crop_pct,
        known_side=known_side,
        target_side=target_side,
    )
    return await asyncio.create_subprocess_exec(
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )


async def detect_stream_side(
    proc: asyncio.subprocess.Process,
    err_tail: deque[str],
    target_side: int = DEFAULT_TARGET_SIDE,
) -> int:
    assert proc.stderr is not None
    side = 0
    while True:
        raw_line = await asyncio.wait_for(proc.stderr.readline(), timeout=10.0)
        if not raw_line:
            break
        line = raw_line.decode("utf-8", errors="ignore").strip()
        if line:
            err_tail.append(line)
        match = _VIDEO_DIM_RE.search(line)
        if match:
            w = int(match.group(1))
            h = int(match.group(2))
            side = calc_target_side(w, h, target_side)
            break

    if side <= 0:
        raise ValueError("Не удалось определить разрешение видеопотока из FFmpeg")
    return side


async def drain_ffmpeg_stderr(
    stderr: asyncio.StreamReader, err_tail: deque[str]
) -> None:
    try:
        while True:
            raw_line = await stderr.readline()
            if not raw_line:
                break
            line = raw_line.decode("utf-8", errors="ignore").strip()
            if line:
                err_tail.append(line)
    except Exception:
        pass
