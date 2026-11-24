import asyncio
import io
import os
import time

from PIL import Image

from app.config import get_config
from app.door_service import can_trigger_auto_open, trigger_auto_open
from app.face_engine import INPUT_H, INPUT_W, YuNetSFacePipeline
from app.face_tracker import FaceTracker
from app.mqtt_service import DealgateMqttService
from app.stream_reader import fetch_domru_stream_url, start_ffmpeg_process
from app.telemetry import (
    WS_CLIENTS,
    consume_restart_flag,
    get_latest_preview,
    update_state,
)


async def run_video_worker(
    pipeline: YuNetSFacePipeline,
    tokens_file: str,
    mqtt_service: DealgateMqttService | None = None,
) -> None:
    frame_bytes = INPUT_W * INPUT_H * 3
    tracker = FaceTracker(pipeline)

    while True:
        cfg = get_config()
        stream_source = str(cfg.get("stream_source", "domru"))
        custom_url = str(cfg.get("stream_url", "")).strip()

        if stream_source == "url":
            if not custom_url:
                await asyncio.sleep(2)
                continue
        elif not os.path.exists(tokens_file):
            await asyncio.sleep(2)
            continue

        proc = None
        tracker.reset()
        try:
            stream_url = (
                custom_url
                if stream_source == "url"
                else await fetch_domru_stream_url(
                    tokens_file, str(cfg["camera_id"]), bool(cfg["light_stream"])
                )
            )
            started = time.monotonic()
            proc = await start_ffmpeg_process(
                stream_source, stream_url, int(cfg["fps"]), int(cfg["crop_x"])
            )

            while True:
                expired = (stream_source == "domru") and (
                    time.monotonic() - started > 28 * 60
                )
                if consume_restart_flag() or expired:
                    break

                assert proc.stdout is not None
                try:
                    raw = await asyncio.wait_for(
                        proc.stdout.readexactly(frame_bytes), timeout=10.0
                    )
                except (asyncio.IncompleteReadError, asyncio.TimeoutError):
                    if proc.returncode is None:
                        try:
                            proc.kill()
                        except ProcessLookupError:
                            pass
                        await proc.wait()

                    if proc.stderr is not None:
                        try:
                            raw_err = await asyncio.wait_for(
                                proc.stderr.read(2048), timeout=1.0
                            )
                            err_out = raw_err.decode("utf-8", errors="ignore").strip()
                            if err_out:
                                print(f"[!] FFmpeg: {err_out}")
                        except asyncio.TimeoutError:
                            pass
                    break

                t0 = time.perf_counter()
                clean_img = Image.frombytes("RGB", (INPUT_W, INPUT_H), raw)
                faces = await asyncio.to_thread(pipeline.detect_faces, clean_img)
                t_det = (time.perf_counter() - t0) * 1000

                if faces and mqtt_service is not None:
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
                    buf = io.BytesIO()
                    clean_img.save(buf, format="JPEG", quality=75)
                    jpeg_bytes = buf.getvalue()

                update_state(
                    clean_img,
                    jpeg_bytes,
                    status_text,
                    det_ms=t_det,
                    rec_ms=t_rec,
                    stream_started=started,
                    detected_faces=history_faces,
                    overlay_faces=overlay_faces,
                    faces_count=len(pipeline.known_db),
                )

        except Exception as err:
            print(f"[!] Перезапуск потока ({err})...")
        finally:
            if proc is not None and proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.wait()
            await asyncio.sleep(1.5)
