import asyncio
from collections import deque
import io
import os
import time

from PIL import Image

from app.config import get_config, save_config
from app.door_service import can_trigger_auto_open, trigger_auto_open
from app.face_engine import YuNetSFacePipeline
from app.face_tracker import FaceTracker
from app.mqtt_service import DealgateMqttService
from app.stream_reader import (
    calc_target_side,
    detect_stream_side,
    drain_ffmpeg_stderr,
    fetch_domru_stream_url,
    start_ffmpeg_process,
)
from app.telemetry import (
    WS_CLIENTS,
    consume_restart_flag,
    get_latest_preview,
    set_stream_status,
    update_state,
)

_CLK_TCK = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100
TURBO_HOLD_SEC = 5.0


def _read_proc_cpu_sec(pid: int | None) -> float | None:
    if not pid:
        return None
    try:
        with open(f"/proc/{pid}/stat", "r", encoding="utf-8") as f:
            data = f.read()
        _, _, after_comm = data.rpartition(")")
        rest = after_comm.split()
        utime = int(rest.pop(11))
        stime = int(rest.pop(11))
        return (utime + stime) / _CLK_TCK
    except Exception:
        return None


async def _kill_ffmpeg(proc: asyncio.subprocess.Process | None) -> None:
    if proc is None:
        return
    if proc.returncode is None:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
    try:
        await asyncio.wait_for(proc.wait(), timeout=3.0)
    except asyncio.TimeoutError:
        print(f"[!] FFmpeg (PID {proc.pid}) не завершился за 3с, продолжаем")


def _encode_preview_jpeg(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=75)
    return buf.getvalue()


async def run_video_worker(
    pipeline: YuNetSFacePipeline,
    tokens_file: str,
    mqtt_service: DealgateMqttService | None = None,
) -> None:
    tracker = FaceTracker(pipeline)

    while True:
        cfg = get_config()
        stream_source = str(cfg.get("stream_source", "domru"))
        custom_url = str(cfg.get("stream_url", "")).strip()

        if stream_source == "url":
            if not custom_url:
                set_stream_status("Укажите ссылку на видеопоток в настройках")
                await asyncio.sleep(2)
                continue
        elif not os.path.exists(tokens_file):
            set_stream_status("Требуется авторизация в Умный Дом.ру")
            await asyncio.sleep(2)
            continue

        proc = None
        drain_task = None
        err_tail: deque[str] = deque(maxlen=10)
        tracker.reset()
        set_stream_status("⏳ Подключение к видеопотоку...")

        try:
            stream_url = (
                custom_url
                if stream_source == "url"
                else await fetch_domru_stream_url(
                    tokens_file,
                    str(cfg.get("camera_id", "")),
                    bool(cfg.get("light_stream", True)),
                )
            )
            if not stream_url:
                raise ValueError("Пустой URL видеопотока")

            known_w = int(cfg.get("stream_width", 0))
            known_h = int(cfg.get("stream_height", 0))
            target_side = int(cfg.get("analysis_size", 528))
            side = calc_target_side(known_w, known_h, target_side)

            started = time.monotonic()
            proc = await start_ffmpeg_process(
                stream_source,
                stream_url,
                int(cfg.get("fps", 4)),
                int(cfg.get("crop_x", 0)),
                known_side=side,
                target_side=target_side,
            )
            if side <= 0:
                side = await detect_stream_side(proc, err_tail, target_side=target_side)
                save_config({"stream_width": side, "stream_height": side})

            frame_bytes = side * side * 3
            assert proc.stderr is not None
            drain_task = asyncio.create_task(drain_ffmpeg_stderr(proc.stderr, err_tail))
            prev_ffmpeg_cpu = _read_proc_cpu_sec(proc.pid)
            turbo_until = started + TURBO_HOLD_SEC
            last_infer_ts = 0.0
            frames_since_infer = 0

            while True:
                expired = (stream_source == "domru") and (
                    time.monotonic() - started > 28 * 60
                )
                if consume_restart_flag() or expired:
                    break

                now_mono = time.monotonic()
                cur_cfg = get_config()
                active_target_fps = max(1, int(cur_cfg.get("fps", 4)))
                idle_target_fps = max(
                    1, min(active_target_fps, int(cur_cfg.get("idle_fps", 1)))
                )
                is_turbo = (idle_target_fps >= active_target_fps) or (
                    now_mono <= turbo_until
                )
                effective_fps = active_target_fps if is_turbo else idle_target_fps
                min_interval = (1.0 / effective_fps) * 0.90
                skip_frame = (not is_turbo) and (
                    (now_mono - last_infer_ts) < min_interval
                )

                assert proc.stdout is not None
                try:
                    raw = await asyncio.wait_for(
                        proc.stdout.readexactly(frame_bytes), timeout=10.0
                    )
                except (asyncio.IncompleteReadError, asyncio.TimeoutError):
                    await _kill_ffmpeg(proc)
                    if err_tail:
                        print(f"[!] FFmpeg: {' | '.join(err_tail)}")
                    break

                frames_since_infer += 1
                if skip_frame:
                    continue

                clean_img = Image.frombytes("RGB", (side, side), raw)
                last_infer_ts = time.monotonic()
                t_frame_start = time.perf_counter()
                stream_ms = 0.0
                if WS_CLIENTS:
                    cur_ffmpeg_cpu = _read_proc_cpu_sec(proc.pid)
                    if cur_ffmpeg_cpu is not None and prev_ffmpeg_cpu is not None:
                        raw_stream_ms = max(
                            0.0, (cur_ffmpeg_cpu - prev_ffmpeg_cpu) * 1000.0
                        )
                        stream_ms = raw_stream_ms / max(1, frames_since_infer)
                    prev_ffmpeg_cpu = cur_ffmpeg_cpu
                frames_since_infer = 0

                t0 = time.perf_counter()
                faces = await asyncio.to_thread(pipeline.detect_faces, clean_img)
                t_det = (time.perf_counter() - t0) * 1000

                if faces:
                    turbo_until = time.monotonic() + TURBO_HOLD_SEC
                    if mqtt_service is not None:
                        mqtt_service.on_person_seen()

                (
                    status_text,
                    overlay_faces,
                    history_faces,
                    recognized,
                    t_rec,
                ) = await tracker.process_faces(clean_img, faces)

                if recognized is not None:
                    rec_name, rec_score = recognized
                    if mqtt_service is not None:
                        mqtt_service.notify_face_recognized(rec_name)
                    if can_trigger_auto_open(time.monotonic()):
                        asyncio.create_task(
                            trigger_auto_open(
                                pipeline, tokens_file, rec_name, rec_score
                            )
                        )

                jpeg_bytes = b""
                if WS_CLIENTS or (get_latest_preview() is None):
                    jpeg_bytes = await asyncio.to_thread(
                        _encode_preview_jpeg, clean_img
                    )

                cur_cfg = get_config()
                active_target_fps = max(1, int(cur_cfg.get("fps", 4)))
                budget_ms = 1000.0 / active_target_fps
                total_ms = (time.perf_counter() - t_frame_start) * 1000

                update_state(
                    clean_img,
                    jpeg_bytes,
                    status_text,
                    stream_ms=stream_ms,
                    det_ms=t_det,
                    rec_ms=t_rec,
                    total_ms=total_ms,
                    budget_ms=budget_ms,
                    stream_started=started,
                    detected_faces=history_faces,
                    overlay_faces=overlay_faces,
                    faces_count=len(pipeline.known_db),
                )

        except Exception as err:
            print(f"[!] Перезапуск потока ({err})...")
            set_stream_status("⚠️ Ошибка потока, переподключение...")
        finally:
            if drain_task is not None:
                drain_task.cancel()
                try:
                    await asyncio.wait_for(drain_task, timeout=1.0)
                except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                    pass
            await _kill_ffmpeg(proc)
            await asyncio.sleep(1.5)
