import json
import os
import uuid
from random import choice
from typing import Any, Literal

from aiohttp import ClientError, ClientResponse, ClientSession, ClientTimeout

BASE_API_URL = "myhome.proptech.ru"
APP_VERSION = {"name": "9.11.0", "code": "91100000"}
ANDROID_OS_VER = "16"
ANDROID_DEVICES = [
    {"manufacturer": "Google", "model": "Pixel 7"},
    {"manufacturer": "Google", "model": "Pixel 8"},
    {"manufacturer": "Google", "model": "Pixel 8 Pro"},
    {"manufacturer": "Google", "model": "Pixel 9"},
]

_TIMEOUT = ClientTimeout(total=30, connect=10)
_PREAUTH_PREFIXES = ("/auth/", "/api/mh-customer-device/mobile/public/")
_SHARED_SESSION: ClientSession | None = None


def get_http_session() -> ClientSession:
    global _SHARED_SESSION
    if _SHARED_SESSION is None or _SHARED_SESSION.closed:
        _SHARED_SESSION = ClientSession(timeout=_TIMEOUT)
    return _SHARED_SESSION


async def close_http_session() -> None:
    global _SHARED_SESSION
    if _SHARED_SESSION is not None and not _SHARED_SESSION.closed:
        await _SHARED_SESSION.close()
    _SHARED_SESSION = None


class UserAgent:
    def __init__(self) -> None:
        dev = choice(ANDROID_DEVICES)
        self.phone_manufacturer: str = dev["manufacturer"]
        self.phone_model: str = dev["model"]
        self.android_ver: str = ANDROID_OS_VER
        self.app_version: dict = APP_VERSION
        self.account_id: str = ""
        self.operator_id: str = "null"
        self.uuid: str = str(uuid.uuid4())
        self.place_id: str = "null"

    def to_dict(self) -> dict:
        return {
            "phone_manufacturer": self.phone_manufacturer,
            "phone_model": self.phone_model,
            "android_ver": self.android_ver,
            "account_id": self.account_id,
            "operator_id": self.operator_id,
            "uuid": self.uuid,
            "place_id": self.place_id,
        }

    def from_dict(self, data: dict) -> None:
        self.phone_manufacturer = data["phone_manufacturer"]
        self.phone_model = data["phone_model"]
        self.android_ver = data["android_ver"]
        self.account_id = data.get("account_id", "")
        self.operator_id = data.get("operator_id", "null")
        self.uuid = data["uuid"]
        self.place_id = data.get("place_id", "null")

    def __str__(self) -> str:
        return (
            f"{self.phone_manufacturer} {self.phone_model} | "
            f"Android {self.android_ver} | ntk | "
            f"{self.app_version['name']} ({self.app_version['code']}) | "
            f"{self.account_id} | {self.operator_id} | {self.uuid} | {self.place_id}"
        )


class DomruClient:
    def __init__(
        self,
        session: ClientSession | None = None,
        tokens_file: str = "domru_tokens.json",
    ) -> None:
        self.session = session or get_http_session()
        self.tokens_file = tokens_file
        self.ua = UserAgent()
        self.access_token: str | None = None
        self.refresh_token: str | None = None
        self.operator: str | None = None
        self._phone: str | None = None

        if os.path.exists(self.tokens_file):
            with open(self.tokens_file, "r", encoding="utf-8") as f:
                saved = json.load(f)
            self.ua.from_dict(saved["ua"])
            self.access_token = saved.get("access_token")
            self.refresh_token = saved.get("refresh_token")
            self.operator = saved.get("operator_id")

    def save_tokens(self) -> None:
        with open(self.tokens_file, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "access_token": self.access_token,
                    "refresh_token": self.refresh_token,
                    "operator_id": self.operator,
                    "ua": self.ua.to_dict(),
                },
                f,
                ensure_ascii=False,
                indent=2,
            )

    @property
    def is_authenticated(self) -> bool:
        return bool(self.access_token)

    async def refresh_auth(self) -> bool:
        """Обновляет access_token по refresh_token и сохраняет в файл."""
        if not self.refresh_token:
            return False

        url = f"https://{BASE_API_URL}/auth/v2/auth/{self.refresh_token}/refresh"
        headers = {
            "accept-encoding": "gzip",
            "user-agent": str(self.ua),
        }
        if self.operator:
            headers["operator"] = str(self.operator)

        resp = await self.session.get(url, headers=headers, timeout=_TIMEOUT)
        if not resp.ok:
            return False

        data = await resp.json()
        new_access = data.get("accessToken")
        if not new_access:
            return False

        self.access_token = new_access
        if data.get("refreshToken"):
            self.refresh_token = data["refreshToken"]
        self.save_tokens()
        return True

    async def _req(
        self,
        endpoint: str,
        method: Literal["GET", "POST"] = "GET",
        data: str | None = None,
        _retry_auth: bool = True,
    ) -> ClientResponse:
        url = f"https://{BASE_API_URL}{endpoint}"
        headers = {
            "accept-encoding": "gzip",
            "user-agent": str(self.ua),
        }
        if self.operator:
            headers["operator"] = str(self.operator)
        if method == "POST" and data is not None:
            headers["content-type"] = "application/json; charset=UTF-8"

        is_preauth = any(endpoint.startswith(p) for p in _PREAUTH_PREFIXES)
        if self.access_token and not is_preauth:
            headers["authorization"] = f"Bearer {self.access_token}"

        if method == "GET":
            resp = await self.session.get(url, headers=headers, timeout=_TIMEOUT)
        else:
            resp = await self.session.post(
                url, data=data, headers=headers, timeout=_TIMEOUT
            )

        if resp.status == 401 and _retry_auth and not is_preauth:
            if await self.refresh_auth():
                return await self._req(
                    endpoint, method=method, data=data, _retry_auth=False
                )

        if resp.ok or resp.status == 300:
            return resp
        raise ClientError(f"HTTP {resp.status}: {await resp.text()}")

    async def get_contracts(self, phone: str) -> dict[str, Any]:
        self._phone = phone
        resp = await self._req(f"/auth/v2/login/{phone}")
        if resp.status == 300:
            return {"mode": "sms", "contracts": await resp.json()}
        if resp.status == 200:
            return {"mode": "password", "contracts": []}
        if resp.status == 204:
            raise ValueError("Номер телефона не зарегистрирован в Умный Дом.ру")
        raise ValueError(f"Неожиданный ответ сервера: HTTP {resp.status}")

    async def send_sms(self, contract: dict[str, Any]) -> None:
        body = {
            "accountId": contract["accountId"],
            "address": contract["address"],
            "operatorId": contract["operatorId"],
            "subscriberId": str(contract["subscriberId"]),
            "placeId": contract["placeId"],
        }
        await self._req(
            f"/auth/v2/confirmation/{self._phone}", "POST", json.dumps(body)
        )

    async def verify_sms(self, contract: dict[str, Any], code: str) -> dict[str, Any]:
        body = {
            "accountId": contract["accountId"],
            "confirm1": code,
            "confirm2": code,
            "login": self._phone,
            "operatorId": contract["operatorId"],
            "subscriberId": str(contract["subscriberId"]),
        }
        resp = await self._req(
            f"/auth/v3/auth/{self._phone}/confirmation", "POST", json.dumps(body)
        )
        tokens = await resp.json()
        self.access_token = tokens["accessToken"]
        self.refresh_token = tokens.get("refreshToken")
        self.save_tokens()
        return tokens

    async def get_json(self, endpoint: str) -> Any:
        resp = await self._req(endpoint)
        return await resp.json()

    async def get_stream_url(self, camera_id: str) -> str | None:
        data = await self.get_json(
            f"/rest/v1/forpost/cameras/{camera_id}/video?LightStream=0&Format=H264"
        )
        return (data.get("data") or {}).get("URL")

    async def _send_open_action(self, place_id: str, ac_id: str) -> None:
        await self._req(
            f"/rest/v1/places/{place_id}/accesscontrols/{ac_id}/actions",
            method="POST",
            data=json.dumps({"name": "accessControlOpen"}),
        )

    async def open_door(self, camera_id: str, door_id: str = "") -> str:
        """Открывает выбранный замок или ищет домофон по placeId камеры."""
        if door_id and ":" in door_id:
            pid, ac_id = door_id.split(":", 1)
            await self._send_open_action(pid, ac_id)
            return "Дверь"

        target_cid = str(camera_id).strip()
        places = (await self.get_json("/rest/v3/subscriber-places")).get("data") or []
        all_acs: list[tuple[str, str, str]] = []

        for p in places:
            pid = str((p.get("place") or {}).get("id") or p.get("id") or "")
            if not pid:
                continue

            try:
                acs = (
                    await self.get_json(f"/rest/v1/places/{pid}/accesscontrols")
                ).get("data") or []
            except Exception:
                acs = []

            if not acs:
                continue

            for ac in acs:
                if ac.get("id"):
                    all_acs.append(
                        (
                            pid,
                            str(ac["id"]),
                            str(ac.get("name") or "Дверь"),
                        )
                    )

            for ac in acs:
                ac_id = ac.get("id")
                if not ac_id:
                    continue
                cam_obj = ac.get("camera") or {}
                cam_ids = {
                    str(ac.get("cameraId") or ""),
                    str(ac.get("forpostCameraId") or ""),
                    str(ac.get("externalCameraId") or ""),
                    str(cam_obj.get("id") or ""),
                    str(cam_obj.get("cameraId") or ""),
                }
                for ent in ac.get("entrances") or []:
                    cam_ids.add(str(ent.get("cameraId") or ""))
                    cam_ids.add(str(ent.get("forpostCameraId") or ""))

                if target_cid in cam_ids:
                    await self._send_open_action(pid, str(ac_id))
                    return str(ac.get("name") or "Дверь")

            matched_cam_name = ""
            for url in (
                f"/rest/v1/places/{pid}/cameras",
                f"/rest/v2/places/{pid}/public/cameras",
            ):
                try:
                    cams = (await self.get_json(url)).get("data") or []
                    for c in cams:
                        cid = str(c.get("id") or c.get("cameraId") or "")
                        if cid == target_cid:
                            matched_cam_name = str(c.get("name") or "").lower()
                            break
                except Exception:
                    pass
                if matched_cam_name:
                    break

            if matched_cam_name:
                chosen = next(iter(acs))
                for ac in acs:
                    ac_name = str(ac.get("name") or "").lower()
                    if ac_name and (
                        ac_name in matched_cam_name or matched_cam_name in ac_name
                    ):
                        chosen = ac
                        break
                await self._send_open_action(pid, str(chosen["id"]))
                return str(chosen.get("name") or "Дверь")

        if len(all_acs) == 1:
            pid, ac_id, ac_name = next(iter(all_acs))
            await self._send_open_action(pid, ac_id)
            return ac_name

        if len(all_acs) > 1:
            raise ValueError(
                "В аккаунте несколько дверей — выберите нужную вручную в настройках"
            )

        raise ValueError("В аккаунте не найдено ни одного доступного замка")
