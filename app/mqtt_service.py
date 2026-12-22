import asyncio
import os
import time
import aiomqtt

from app.config import get_config
from app.domru_api import DomruClient
from app.face_engine import YuNetSFacePipeline
from app.telemetry import (
    WS_CLIENTS,
    broadcast_json,
    get_status_snapshot,
    record_door_open,
)

SENSOR_HOLD_SEC = 30.0
SENSOR_COOLDOWN_SEC = 35.0


class DealgateMqttService:
    def __init__(self, pipeline: YuNetSFacePipeline, tokens_file: str) -> None:
        self.pipeline = pipeline
        self.tokens_file = tokens_file
        self._client: aiomqtt.Client | None = None
        self._reconnect_event = asyncio.Event()
        self._person_seen_until: float = 0.0
        self._last_open_pulse: float = 0.0
        self._last_motion_pulse: float = 0.0
        self._last_event_id: str | None = None
        self._cached_place_id: str = ""

    def request_reconnect(self) -> None:
        self._cached_place_id = ""
        self._reconnect_event.set()

    def on_person_seen(self) -> None:
        self._person_seen_until = time.monotonic() + 10.0

    async def publish(self, topic: str, payload: str) -> None:
        if not topic or self._client is None:
            return
        try:
            await self._client.publish(topic, payload.encode("utf-8"), qos=1)
        except Exception as e:
            print(f"[!] MQTT ошибка отправки в {topic}: {e}")

    async def _pulse_sensor(
        self, topic: str, hold_sec: float = SENSOR_HOLD_SEC
    ) -> None:
        if not topic or self._client is None:
            return
        await self.publish(topic, "1")
        await asyncio.sleep(hold_sec)
        await self.publish(topic, "0")

    def notify_face_recognized(self, person_name: str) -> None:
        cfg = get_config()
        if not cfg.get("mqtt_enabled"):
            return
        now = time.monotonic()
        if (now - self._last_open_pulse) < SENSOR_COOLDOWN_SEC:
            return
        self._last_open_pulse = now
        topic = str(cfg.get("mqtt_topic_open", "")).strip()
        if topic:
            print(
                f"[*] MQTT: сенсор открытия -> {person_name} (на {int(SENSOR_HOLD_SEC)}с)"
            )
            asyncio.create_task(self._pulse_sensor(topic, SENSOR_HOLD_SEC))

    def notify_doorbell_ring(self) -> None:
        cfg = get_config()
        if not cfg.get("mqtt_enabled"):
            return
        now = time.monotonic()
        if (now - self._last_motion_pulse) < SENSOR_COOLDOWN_SEC:
            return
        self._last_motion_pulse = now
        topic = str(cfg.get("mqtt_topic_motion", "")).strip()
        if topic:
            print(
                f"[*] MQTT: звонок в домофон -> датчик движения (на {int(SENSOR_HOLD_SEC)}с)"
            )
            asyncio.create_task(self._pulse_sensor(topic, SENSOR_HOLD_SEC))

    async def test_topic(self, kind: str) -> tuple[bool, str]:
        if self._client is None:
            return False, "MQTT не подключен (включите и сохраните настройки)"
        cfg = get_config()
        if kind == "power":
            asyncio.create_task(self._handle_power_command("1"))
            return True, "Тест кнопки: команда открытия отправлена"
        if kind == "open":
            topic = str(cfg.get("mqtt_topic_open", "")).strip()
            if not topic:
                return False, "Не указан топик датчика открытия"
            asyncio.create_task(self._pulse_sensor(topic, SENSOR_HOLD_SEC))
            return True, f"Тест: отправлено 1 в {topic} на {int(SENSOR_HOLD_SEC)}с"
        if kind == "motion":
            topic = str(cfg.get("mqtt_topic_motion", "")).strip()
            if not topic:
                return False, "Не указан топик датчика движения"
            asyncio.create_task(self._pulse_sensor(topic, SENSOR_HOLD_SEC))
            return True, f"Тест: отправлено 1 в {topic} на {int(SENSOR_HOLD_SEC)}с"
        return False, "Неизвестный тип теста"

    async def _handle_power_command(self, payload: str) -> None:
        val = payload.strip().lower()
        if val not in ("1", "on", "true", "open"):
            return

        cfg = get_config()
        power_topic = str(cfg.get("mqtt_topic_power", "")).strip()
        cid = str(cfg.get("camera_id", ""))
        did = str(cfg.get("door_id", ""))

        try:
            if not os.path.exists(self.tokens_file):
                raise RuntimeError("Нет авторизации Дом.ру")
            client = DomruClient(tokens_file=self.tokens_file)
            door_name = await client.open_door(cid, did)
            print(f"[*] MQTT / Алиса: открыта дверь ({door_name})")
            record_door_open("Алиса", door_name, True)
            await broadcast_json(
                get_status_snapshot(
                    len(self.pipeline.known_db), include_system=bool(WS_CLIENTS)
                )
            )
            await broadcast_json(
                {"door_event": {"ok": True, "message": f"Алиса: {door_name}"}}
            )
        except Exception as e:
            print(f"[!] MQTT ошибка открытия двери: {e}")
            record_door_open("Алиса", "Ошибка открытия", False)
            await broadcast_json(
                get_status_snapshot(
                    len(self.pipeline.known_db), include_system=bool(WS_CLIENTS)
                )
            )
        finally:
            await asyncio.sleep(1.5)
            await self.publish(power_topic, "0")

    async def _resolve_place_and_ac(self, client: DomruClient) -> tuple[str, str]:
        cfg = get_config()
        did = str(cfg.get("door_id", ""))
        if ":" in did:
            pid, ac_id = did.split(":", 1)
            self._cached_place_id = pid
            return pid, ac_id

        if self._cached_place_id:
            return self._cached_place_id, ""

        places = (await client.get_json("/rest/v3/subscriber-places")).get("data") or []
        for p in places:
            pid = str((p.get("place") or {}).get("id") or p.get("id") or "")
            if pid:
                self._cached_place_id = pid
                break
        return self._cached_place_id, ""

    async def _poll_doorbell_loop(self) -> None:
        while True:
            await asyncio.sleep(1.5)
            cfg = get_config()
            if (
                not cfg.get("mqtt_enabled")
                or cfg.get("stream_source", "domru") != "domru"
            ):
                continue
            if not os.path.exists(self.tokens_file):
                continue

            need_init = self._last_event_id is None
            if not need_init and time.monotonic() > self._person_seen_until:
                continue

            try:
                client = DomruClient(tokens_file=self.tokens_file)
                pid, target_ac_id = await self._resolve_place_and_ac(client)
                if not pid:
                    continue

                data = await client.get_json(f"/rest/v1/places/{pid}/events")
                events = data.get("data") if isinstance(data, dict) else []
                if not isinstance(events, list) or not events:
                    continue

                latest = next(iter(events))
                ev_id = str(latest.get("id") or "")
                ev_type = str(latest.get("eventTypeName") or "")
                src = latest.get("source") or {}
                src_ac_id = str(src.get("id") or "")

                if self._last_event_id is None:
                    self._last_event_id = ev_id
                    print(
                        f"[*] MQTT: базовое событие зафиксировано (ID: {ev_id}, {ev_type})"
                    )
                    continue

                if ev_id and ev_id != self._last_event_id:
                    self._last_event_id = ev_id
                    if target_ac_id and src_ac_id and target_ac_id != src_ac_id:
                        continue
                    if ev_type.startswith("accessControlCall"):
                        print(f"[*] MQTT: обнаружен вызов ({ev_type}, ID: {ev_id})")
                        self.notify_doorbell_ring()
            except Exception as e:
                print(f"[!] Ошибка опроса событий Дом.ру: {e}")

    async def run(self) -> None:
        asyncio.create_task(self._poll_doorbell_loop())

        while True:
            self._reconnect_event.clear()
            cfg = get_config()
            if not cfg.get("mqtt_enabled"):
                await asyncio.sleep(2.0)
                continue

            host = str(cfg.get("mqtt_host", "mqtt.dealgate.ru")).strip()
            port = int(cfg.get("mqtt_port", 1883))
            user = str(cfg.get("mqtt_user", "")).strip() or None
            password = str(cfg.get("mqtt_pass", "")) or None
            client_id = str(cfg.get("mqtt_client_id", "intercom-domru")).strip()
            power_topic = str(cfg.get("mqtt_topic_power", "")).strip()

            try:
                async with aiomqtt.Client(
                    hostname=host,
                    port=port,
                    username=user,
                    password=password,
                    identifier=client_id,
                    keepalive=30,
                ) as client:
                    self._client = client
                    print(f"[*] MQTT: подключено к {host}:{port} (ID: {client_id})")
                    if power_topic:
                        await client.subscribe(power_topic, qos=1)
                        await self.publish(power_topic, "0")

                    open_topic = str(cfg.get("mqtt_topic_open", "")).strip()
                    motion_topic = str(cfg.get("mqtt_topic_motion", "")).strip()
                    if open_topic:
                        await self.publish(open_topic, "0")
                    if motion_topic:
                        await self.publish(motion_topic, "0")

                    msg_iter = client.messages.__aiter__()
                    while not self._reconnect_event.is_set():
                        get_msg = asyncio.create_task(msg_iter.__anext__())
                        wait_reconn = asyncio.create_task(self._reconnect_event.wait())
                        done, pending = await asyncio.wait(
                            {get_msg, wait_reconn},
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                        for task in pending:
                            task.cancel()

                        if wait_reconn in done:
                            break
                        if get_msg in done:
                            msg = get_msg.result()
                            payload = msg.payload.decode("utf-8", errors="ignore")
                            asyncio.create_task(self._handle_power_command(payload))
            except Exception as err:
                print(f"[!] MQTT переподключение ({err})...")
            finally:
                self._client = None
                if not self._reconnect_event.is_set():
                    await asyncio.sleep(5.0)
