import asyncio

from app.domru_api import DomruClient
from app.face_engine import INPUT_H, INPUT_W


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


def build_ffmpeg_args(
    stream_source: str, stream_url: str, fps: int, crop_pct: int
) -> list[str]:
    vf_filter = (
        f"fps={fps},"
        f"crop=min(iw\\,ih):min(iw\\,ih):(iw-min(iw\\,ih))*{crop_pct}/100:(ih-min(iw\\,ih))/2,"
        f"scale={INPUT_W}:{INPUT_H}"
    )

    is_live = (
        stream_source == "domru"
        or stream_url.lower().startswith("rtsp://")
        or ".m3u8" in stream_url.lower()
    )
    args = ["ffmpeg", "-loglevel", "error", "-threads", "1"]

    if is_live:
        args.extend(
            [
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
) -> asyncio.subprocess.Process:
    args = build_ffmpeg_args(stream_source, stream_url, fps, crop_pct)
    return await asyncio.create_subprocess_exec(
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
