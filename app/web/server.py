import asyncio
import io
import os
import re
import time
import uuid
from aiohttp import WSMsgType, web
from PIL import Image

from app.config import get_config, save_config
from app.domru_api import DomruClient
from app.face_engine import KNOWN_DIR, YuNetSFacePipeline
from app.mqtt_service import DealgateMqttService
from app.telemetry import (
    WS_CLIENTS,
    broadcast_json,
    get_latest_clean_image,
    get_latest_preview,
    get_local_ip,
    get_recent_full_image,
    get_recent_thumb,
    get_status_snapshot,
    make_face_thumbnail,
    record_door_open,
    register_ws_client,
    request_stream_restart,
    unregister_ws_client,
)
from app.web.auth_routes import TOKENS_FILE, register_auth_routes

WEB_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(WEB_DIR, "static")
HTML_PATH = os.path.join(STATIC_DIR, "index.html")
CSS_PATH = os.path.join(STATIC_DIR, "style.css")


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


async def telemetry_broadcaster(pipeline: YuNetSFacePipeline) -> None:
    while True:
        await asyncio.sleep(1.0)
        if WS_CLIENTS:
            snapshot = get_status_snapshot(len(pipeline.known_db))
            await broadcast_json(snapshot)


async def start_web_server(
    pipeline: YuNetSFacePipeline,
    mqtt_service: DealgateMqttService | None = None,
    port: int = 8080,
) -> None:
    KNOWN_THUMBS: dict[str, bytes] = {}
    save_lock = asyncio.Lock()

    async def handle_index(request: web.Request) -> web.Response:
        cfg = get_config()
        is_custom_url = cfg.get("stream_source") == "url" and bool(
            cfg.get("stream_url")
        )
        if not is_custom_url and not os.path.exists(TOKENS_FILE):
            raise web.HTTPFound("/auth")
        if not os.path.exists(HTML_PATH):
            return web.Response(status=404, text="Файл index.html не найден")
        return web.FileResponse(HTML_PATH, headers={"Cache-Control": "no-cache"})

    async def handle_css(request: web.Request) -> web.Response:
        if not os.path.exists(CSS_PATH):
            return web.Response(status=404, text="Файл style.css не найден")
        return web.FileResponse(CSS_PATH, headers={"Cache-Control": "no-cache"})

    async def handle_js_file(request: web.Request) -> web.Response:
        fname = os.path.basename(request.path)
        fpath = os.path.join(STATIC_DIR, fname)
        if not fname.endswith(".js") or not os.path.isfile(fpath):
            return web.Response(status=404, text=f"Файл {fname} не найден")
        return web.FileResponse(fpath, headers={"Cache-Control": "no-cache"})

    async def handle_ws(request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=20.0)
        await ws.prepare(request)
        register_ws_client(ws)

        try:
            await ws.send_json(get_status_snapshot(len(pipeline.known_db)))
            latest = get_latest_preview()
            if latest:
                await ws.send_bytes(latest)

            async for msg in ws:
                if msg.type in (WSMsgType.ERROR, WSMsgType.CLOSE):
                    break
        finally:
            unregister_ws_client(ws)
        return ws

    async def handle_frame(request: web.Request) -> web.Response:
        data = get_latest_preview()
        if not data:
            return web.Response(status=503, text="No frame yet")
        return web.Response(body=data, content_type="image/jpeg")

    async def handle_thumb(request: web.Request) -> web.Response:
        cap_id = request.match_info.get("id", "")
        data = get_recent_thumb(cap_id)
        if not data:
            return web.Response(status=404, text="Not found")
        return web.Response(body=data, content_type="image/jpeg")

    async def handle_known_img(request: web.Request) -> web.Response:
        fname = os.path.basename(request.match_info.get("file", ""))
        fpath = os.path.join(KNOWN_DIR, fname)
        if not fname or not os.path.isfile(fpath):
            return web.Response(status=404, text="Not found")

        cached = KNOWN_THUMBS.get(fname)
        if cached:
            return web.Response(body=cached, content_type="image/jpeg")

        def build_thumb() -> bytes:
            img = Image.open(fpath).convert("RGB")
            faces = pipeline.detect_faces(img, 0.45)
            if faces:
                first_face = next(iter(faces))
                return make_face_thumbnail(img, first_face["box"])
            buf = io.BytesIO()
            img.resize((240, 240), Image.BILINEAR).save(buf, format="JPEG", quality=85)
            return buf.getvalue()

        data = await asyncio.to_thread(build_thumb)
        KNOWN_THUMBS[fname] = data
        return web.Response(body=data, content_type="image/jpeg")

    async def handle_status(request: web.Request) -> web.Response:
        return web.json_response(get_status_snapshot(len(pipeline.known_db)))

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
            await broadcast_json(get_status_snapshot(len(pipeline.known_db)))
            return web.json_response({"ok": True, "message": f"Открыто: {door_name}"})
        except Exception as e:
            record_door_open("Вручную", "Ошибка открытия", False)
            await broadcast_json(get_status_snapshot(len(pipeline.known_db)))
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

    async def handle_get_settings(request: web.Request) -> web.Response:
        return web.json_response(get_config())

    async def handle_post_settings(request: web.Request) -> web.Response:
        old_cfg = get_config()
        body = await request.json()
        new_cfg = save_config(body)

        stream_keys = (
            "stream_source",
            "stream_url",
            "camera_id",
            "light_stream",
            "fps",
            "crop_x",
        )
        need_restart = any(old_cfg.get(k) != new_cfg.get(k) for k in stream_keys)
        if need_restart:
            request_stream_restart()

        mqtt_keys = (
            "mqtt_enabled",
            "mqtt_host",
            "mqtt_port",
            "mqtt_user",
            "mqtt_pass",
            "mqtt_client_id",
            "mqtt_topic_power",
            "mqtt_topic_open",
            "mqtt_topic_motion",
            "door_id",
        )
        if mqtt_service is not None and any(
            old_cfg.get(k) != new_cfg.get(k) for k in mqtt_keys
        ):
            mqtt_service.request_reconnect()

        msg = (
            "Настройки сохранены (поток перезапускается...)"
            if need_restart
            else "Настройки применены!"
        )
        return web.json_response({"ok": True, "message": msg, "config": new_cfg})

    async def handle_faces(request: web.Request) -> web.Response:
        if not os.path.exists(KNOWN_DIR):
            return web.json_response([])
        exts = (".jpg", ".jpeg", ".png")
        files = sorted(f for f in os.listdir(KNOWN_DIR) if f.lower().endswith(exts))
        return web.json_response(files)

    async def handle_save(request: web.Request) -> web.Response:
        body = await request.json()
        raw_name = re.sub(
            r"[^a-zA-Z0-9а-яА-ЯёЁ_-]", "", str(body.get("name", "")).strip()
        )
        if not raw_name:
            return web.json_response({"ok": False, "message": "Некорректное имя"})

        cap_id = str(body.get("capture_id", "")).strip()
        if cap_id:
            img = get_recent_full_image(cap_id)
            if img is None:
                return web.json_response(
                    {"ok": False, "message": "Снимок уже вытеснен из истории"}
                )
        else:
            img = get_latest_clean_image()
            if img is None:
                return web.json_response(
                    {"ok": False, "message": "Кадр ещё не получен"}
                )

        faces = await asyncio.to_thread(pipeline.detect_faces, img, 0.45)
        if not faces:
            return web.json_response(
                {"ok": False, "message": "Лицо не найдено на кадре!"}
            )

        async with save_lock:
            os.makedirs(KNOWN_DIR, exist_ok=True)
            filename = f"{raw_name}_{int(time.time())}.jpg"
            final_path = os.path.join(KNOWN_DIR, filename)
            tmp_path = os.path.join(KNOWN_DIR, f".tmp_{uuid.uuid4().hex}.jpg")
            img.save(tmp_path, format="JPEG", quality=95)
            os.replace(tmp_path, final_path)

            await asyncio.to_thread(pipeline.load_known_faces)

        return web.json_response({"ok": True, "message": f"Сохранено: {filename}"})

    async def handle_delete(request: web.Request) -> web.Response:
        body = await request.json()
        fname = os.path.basename(str(body.get("file", "")))
        fpath = os.path.join(KNOWN_DIR, fname)
        async with save_lock:
            KNOWN_THUMBS.pop(fname, None)
            if os.path.exists(fpath):
                os.remove(fpath)
                await asyncio.to_thread(pipeline.load_known_faces)
        return web.json_response({"ok": True})

    app = web.Application()
    register_auth_routes(app)

    app.router.add_get("/", handle_index)
    app.router.add_get("/style.css", handle_css)
    app.router.add_get("/app.js", handle_js_file)
    app.router.add_get("/tab-camera.js", handle_js_file)
    app.router.add_get("/tab-base.js", handle_js_file)
    app.router.add_get("/tab-settings.js", handle_js_file)
    app.router.add_get("/ws", handle_ws)
    app.router.add_get("/frame.jpg", handle_frame)
    app.router.add_get("/thumb/{id}.jpg", handle_thumb)
    app.router.add_get("/known/{file}", handle_known_img)
    app.router.add_get("/status", handle_status)
    app.router.add_post("/api/door/open", handle_open_door)
    app.router.add_post("/api/mqtt/test", handle_mqtt_test)
    app.router.add_get("/api/cameras", handle_cameras)
    app.router.add_get("/settings", handle_get_settings)
    app.router.add_post("/settings", handle_post_settings)
    app.router.add_get("/faces", handle_faces)
    app.router.add_post("/save", handle_save)
    app.router.add_post("/delete", handle_delete)

    asyncio.create_task(telemetry_broadcaster(pipeline))

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", port, reuse_address=True)
    await site.start()
    print(f"[*] Веб-интерфейс запущен: http://{get_local_ip()}:{port}")
