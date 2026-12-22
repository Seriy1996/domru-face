import asyncio
import io
import os
import re
import time
import uuid
from aiohttp import web
from PIL import Image

from app.face_engine import KNOWN_DIR, YuNetSFacePipeline
from app.telemetry import (
    get_latest_clean_image,
    get_recent_full_image,
    get_recent_thumb,
    make_face_thumbnail,
)


def register_faces_routes(app: web.Application, pipeline: YuNetSFacePipeline) -> None:
    known_thumbs: dict[str, bytes] = {}
    save_lock = asyncio.Lock()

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

        cached = known_thumbs.get(fname)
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
        known_thumbs[fname] = data
        return web.Response(body=data, content_type="image/jpeg")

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
        img = get_recent_full_image(cap_id) if cap_id else get_latest_clean_image()
        if img is None:
            msg = "Снимок уже вытеснен из истории" if cap_id else "Кадр ещё не получен"
            return web.json_response({"ok": False, "message": msg})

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
            known_thumbs.pop(fname, None)
            if os.path.exists(fpath):
                os.remove(fpath)
                await asyncio.to_thread(pipeline.load_known_faces)
        return web.json_response({"ok": True})

    app.router.add_get("/thumb/{id}.jpg", handle_thumb)
    app.router.add_get("/known/{file}", handle_known_img)
    app.router.add_get("/faces", handle_faces)
    app.router.add_post("/save", handle_save)
    app.router.add_post("/delete", handle_delete)
