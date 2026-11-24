import asyncio
import os

from app.domru_api import close_http_session
from app.face_engine import YuNetSFacePipeline
from app.mqtt_service import DealgateMqttService
from app.video_worker import run_video_worker
from app.web.server import start_web_server

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOKENS_FILE = os.path.join(ROOT_DIR, "data", "domru_tokens.json")
WEB_PORT = 8080

PIPELINE = YuNetSFacePipeline()
MQTT_SERVICE = DealgateMqttService(PIPELINE, tokens_file=TOKENS_FILE)


async def main() -> None:
    PIPELINE.load_known_faces()
    asyncio.create_task(MQTT_SERVICE.run())
    await start_web_server(PIPELINE, mqtt_service=MQTT_SERVICE, port=WEB_PORT)
    try:
        await run_video_worker(
            PIPELINE, tokens_file=TOKENS_FILE, mqtt_service=MQTT_SERVICE
        )
    finally:
        await close_http_session()


if __name__ == "__main__":
    asyncio.run(main())
