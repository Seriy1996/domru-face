import asyncio
import os
from aiohttp import WSMsgType, web

from app.config import get_config, save_config
from app.face_engine import YuNetSFacePipeline
from app.mqtt_service import DealgateMqttService
from app.telemetry import (
    WS_CLIENTS,
    broadcast_json,
    get_latest_preview,
    get_local_ip,
    get_status_snapshot,
    register_ws_client,
    request_stream_restart,
    unregister_ws_client,
)
from app.web.auth_routes import TOKENS_FILE, register_auth_routes
from app.web.domru_routes import register_domru_routes
from app.web.faces_routes import register_faces_routes

WEB_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(WEB_DIR, "static")
HTML_PATH = os.path.join(STATIC_DIR, "index.html")
CSS_PATH = os.path.join(STATIC_DIR, "style.css")
JS_DIR = os.path.join(STATIC_DIR, "js")


async def telemetry_broadcaster(pipeline: YuNetSFacePipeline) -> None:
    while True:
        await asyncio.sleep(1.0)
        if WS_CLIENTS:
            await broadcast_json(get_status_snapshot(len(pipeline.known_db)))


async def start_web_server(
    pipeline: YuNetSFacePipeline,
    mqtt_service: DealgateMqttService | None = None,
    port: int = 8080,
) -> None:
    async def handle_index(request: web.Request) -> web.Response:
        if not os.path.exists(HTML_PATH):
            return web.Response(status=404, text="Файл index.html не найден")
        return web.FileResponse(HTML_PATH, headers={"Cache-Control": "no-cache"})

    async def handle_css(request: web.Request) -> web.Response:
        if not os.path.exists(CSS_PATH):
            return web.Response(status=404, text="Файл style.css не найден")
        return web.FileResponse(CSS_PATH, headers={"Cache-Control": "no-cache"})

    async def handle_js_module(request: web.Request) -> web.Response:
        fname = os.path.basename(request.match_info.get("file", ""))
        fpath = os.path.join(JS_DIR, fname)
        if not fname.endswith(".js") or not os.path.isfile(fpath):
            return web.Response(status=404, text="JS module not found")
        with open(fpath, "rb") as f:
            data = f.read()
        return web.Response(
            body=data,
            content_type="application/javascript",
            headers={"Cache-Control": "no-cache"},
        )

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

    async def handle_status(request: web.Request) -> web.Response:
        return web.json_response(get_status_snapshot(len(pipeline.known_db)))

    async def handle_get_settings(request: web.Request) -> web.Response:
        cfg = get_config()
        cfg["authenticated"] = os.path.exists(TOKENS_FILE)
        return web.json_response(cfg)

    async def handle_post_settings(request: web.Request) -> web.Response:
        old_cfg = get_config()
        body = await request.json()
        new_cfg = save_config(body)

        stream_keys = (
            "stream_source",
            "stream_url",
            "camera_id",
            "light_stream",
            "stream_width",
            "stream_height",
            "stream_fps",
            "analysis_size",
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

    app = web.Application()
    register_auth_routes(app)
    register_domru_routes(app, pipeline, mqtt_service=mqtt_service)
    register_faces_routes(app, pipeline)

    app.router.add_get("/", handle_index)
    app.router.add_get("/style.css", handle_css)
    app.router.add_get("/js/{file}", handle_js_module)
    app.router.add_get("/ws", handle_ws)
    app.router.add_get("/frame.jpg", handle_frame)
    app.router.add_get("/status", handle_status)
    app.router.add_get("/settings", handle_get_settings)
    app.router.add_post("/settings", handle_post_settings)

    asyncio.create_task(telemetry_broadcaster(pipeline))

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", port, reuse_address=True)
    await site.start()
    print(f"[*] Веб-интерфейс запущен: http://{get_local_ip()}:{port}")
