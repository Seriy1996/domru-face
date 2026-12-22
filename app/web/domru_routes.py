import os
from aiohttp import web

from app.config import get_config
from app.domru_api import DomruClient
from app.face_engine import YuNetSFacePipeline
from app.mqtt_service import DealgateMqttService
from app.stream_reader import (
    calc_target_side,
    fetch_domru_stream_url,
    probe_stream_info,
)
from app.telemetry import (
    WS_CLIENTS,
    broadcast_json,
    get_status_snapshot,
    record_door_open,
)
from app.web.auth_routes import TOKENS_FILE


async def fetch_cameras_and_doors() -> tuple[
    list[dict[str, str]], list[dict[str, str]]
]:
    if not os.path.exists(TOKENS_FILE):
        return [], []

    client = DomruClient(tokens_file=TOKENS_FILE)
    places = (await client.get_json("/rest/v3/subscriber-places")).get("data") or []
    cameras: list[dict[str, str]] = []
    doors: list[dict[str, str]] = []
    seen_cams: set[str] = set()
    seen_doors: set[str] = set()

    def add_cam(cid, name: str) -> None:
        if cid and str(cid) not in seen_cams:
            seen_cams.add(str(cid))
            cameras.append({"id": str(cid), "name": name})

    for p in places:
        pid = str((p.get("place") or {}).get("id") or p.get("id") or "")
        if not pid:
            continue

        try:
            acs = (await client.get_json(f"/rest/v1/places/{pid}/accesscontrols")).get(
                "data"
            ) or []
            for ac in acs:
                ac_id = ac.get("id")
                ac_name = ac.get("name", "Домофон")
                if ac_id:
                    door_key = f"{pid}:{ac_id}"
                    if door_key not in seen_doors:
                        seen_doors.add(door_key)
                        doors.append({"id": door_key, "name": ac_name})

                add_cam(ac.get("cameraId"), ac_name)
                add_cam(ac.get("forpostCameraId"), ac_name)
                for ent in ac.get("entrances") or []:
                    add_cam(
                        ent.get("cameraId"),
                        f"{ac_name} ({ent.get('name', 'Вход')})",
                    )
        except Exception:
            pass

        for url in (
            f"/rest/v1/places/{pid}/cameras",
            f"/rest/v2/places/{pid}/public/cameras",
        ):
            try:
                cams = (await client.get_json(url)).get("data") or []
                for c in cams:
                    add_cam(c.get("id") or c.get("cameraId"), c.get("name", "Камера"))
            except Exception:
                pass

    return cameras, doors


def register_domru_routes(
    app: web.Application,
    pipeline: YuNetSFacePipeline,
    mqtt_service: DealgateMqttService | None = None,
) -> None:
    async def handle_open_door(request: web.Request) -> web.Response:
        if not os.path.exists(TOKENS_FILE):
            return web.json_response({"ok": False, "message": "Требуется авторизация"})
        cfg = get_config()
        cid = str(cfg.get("camera_id", ""))
        did = str(cfg.get("door_id", ""))
        try:
            client = DomruClient(tokens_file=TOKENS_FILE)
            door_name = await client.open_door(cid, did)
            record_door_open("Вручную", door_name, True)
            await broadcast_json(
                get_status_snapshot(
                    len(pipeline.known_db), include_system=bool(WS_CLIENTS)
                )
            )
            return web.json_response({"ok": True, "message": f"Открыто: {door_name}"})
        except Exception as e:
            record_door_open("Вручную", "Ошибка открытия", False)
            await broadcast_json(
                get_status_snapshot(
                    len(pipeline.known_db), include_system=bool(WS_CLIENTS)
                )
            )
            return web.json_response({"ok": False, "message": f"Ошибка: {e}"})

    async def handle_mqtt_test(request: web.Request) -> web.Response:
        if mqtt_service is None:
            return web.json_response(
                {"ok": False, "message": "MQTT не инициализирован"}
            )
        body = await request.json()
        kind = str(body.get("kind", "")).strip()
        ok, msg = await mqtt_service.test_topic(kind)
        return web.json_response({"ok": ok, "message": msg})

    async def handle_cameras(request: web.Request) -> web.Response:
        try:
            cams, doors = await fetch_cameras_and_doors()
            return web.json_response({"ok": True, "cameras": cams, "doors": doors})
        except Exception as e:
            return web.json_response(
                {"ok": False, "cameras": [], "doors": [], "message": str(e)}
            )

    async def handle_stream_probe(request: web.Request) -> web.Response:
        body = await request.json()
        source = str(body.get("stream_source", "domru")).strip()
        try:
            if source == "domru":
                if not os.path.exists(TOKENS_FILE):
                    return web.json_response(
                        {"ok": False, "message": "Сначала выполните вход в Дом.ру"}
                    )
                cid = str(body.get("camera_id", "")).strip()
                if not cid:
                    return web.json_response(
                        {"ok": False, "message": "Камера не выбрана"}
                    )
                light = bool(body.get("light_stream", True))
                url = await fetch_domru_stream_url(TOKENS_FILE, cid, light)
                if not url:
                    return web.json_response(
                        {"ok": False, "message": "Не удалось получить ссылку на поток"}
                    )
            else:
                url = str(body.get("stream_url", "")).strip()
                if not url:
                    return web.json_response(
                        {"ok": False, "message": "Укажите ссылку на поток"}
                    )

            w, h, fps, bitrate = await probe_stream_info(source, url)
            target_side = int(
                body.get("analysis_size") or get_config().get("analysis_size", 528)
            )
            return web.json_response(
                {
                    "ok": True,
                    "width": w,
                    "height": h,
                    "fps": fps,
                    "bitrate": bitrate,
                    "max_side": min(w, h),
                    "side": calc_target_side(w, h, target_side),
                }
            )

        except Exception as e:
            return web.json_response({"ok": False, "message": str(e)})

    app.router.add_post("/api/door/open", handle_open_door)
    app.router.add_post("/api/mqtt/test", handle_mqtt_test)
    app.router.add_get("/api/cameras", handle_cameras)
    app.router.add_post("/api/stream/probe", handle_stream_probe)
