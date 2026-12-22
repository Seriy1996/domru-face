import os
import time
from datetime import datetime

from app.config import get_config
from app.domru_api import DomruClient
from app.face_engine import YuNetSFacePipeline
from app.telemetry import (
    WS_CLIENTS,
    broadcast_json,
    get_status_snapshot,
    record_door_open,
)

LAST_AUTO_OPEN_TS: float = 0.0
AUTO_OPEN_IN_PROGRESS: bool = False


def can_trigger_auto_open(now_mono: float) -> bool:
    if AUTO_OPEN_IN_PROGRESS:
        return False
    cfg = get_config()
    if cfg.get("stream_source", "domru") != "domru" or not cfg.get("auto_open"):
        return False
    cooldown = float(cfg.get("auto_open_cooldown", 15))
    return (now_mono - LAST_AUTO_OPEN_TS) >= cooldown


async def trigger_auto_open(
    pipeline: YuNetSFacePipeline,
    tokens_file: str,
    person_name: str,
    score: float,
) -> None:
    global LAST_AUTO_OPEN_TS, AUTO_OPEN_IN_PROGRESS
    if AUTO_OPEN_IN_PROGRESS or not os.path.exists(tokens_file):
        return

    AUTO_OPEN_IN_PROGRESS = True
    LAST_AUTO_OPEN_TS = time.monotonic()
    cfg = get_config()
    cid = str(cfg.get("camera_id", ""))
    did = str(cfg.get("door_id", ""))

    try:
        client = DomruClient(tokens_file=tokens_file)
        door_name = await client.open_door(cid, did)
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        print(f"[{now_str}] Автооткрытие: {door_name} для {person_name} ({score:.2f})")
        record_door_open("Авто", door_name, True, person_name)
        await broadcast_json(
            get_status_snapshot(len(pipeline.known_db), include_system=bool(WS_CLIENTS))
        )
        await broadcast_json(
            {
                "door_event": {
                    "ok": True,
                    "message": f"Авто: {person_name} ({door_name})",
                }
            }
        )
    except Exception as e:
        print(f"[!] Ошибка автооткрытия двери: {e}")
        record_door_open("Авто", "Ошибка открытия", False, person_name)
        await broadcast_json(
            get_status_snapshot(len(pipeline.known_db), include_system=bool(WS_CLIENTS))
        )
        await broadcast_json(
            {
                "door_event": {
                    "ok": False,
                    "message": f"Ошибка открытия: {e}",
                }
            }
        )
    finally:
        AUTO_OPEN_IN_PROGRESS = False
