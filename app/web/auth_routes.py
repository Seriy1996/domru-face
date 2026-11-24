import os
from aiohttp import web

from app.domru_api import DomruClient
from app.telemetry import request_stream_restart

WEB_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(os.path.dirname(WEB_DIR))

AUTH_HTML_PATH = os.path.join(WEB_DIR, "static", "auth.html")
TOKENS_FILE = os.path.join(ROOT_DIR, "data", "domru_tokens.json")
DUMMY_TOKENS = "/tmp/domru_nonexistent_tmp.json"


def register_auth_routes(app: web.Application) -> None:
    async def handle_auth_page(request: web.Request) -> web.Response:
        if not os.path.exists(AUTH_HTML_PATH):
            return web.Response(status=404, text="Файл auth.html не найден")
        return web.FileResponse(AUTH_HTML_PATH)

    async def handle_auth_contracts(request: web.Request) -> web.Response:
        body = await request.json()
        phone = str(body.get("phone", "")).strip()
        try:
            client = DomruClient(tokens_file=DUMMY_TOKENS)
            res = await client.get_contracts(phone)
            if res["mode"] == "password":
                return web.json_response(
                    {
                        "ok": False,
                        "message": "Для этого номера настроен вход по паролю (не по SMS).",
                    }
                )
            return web.json_response({"ok": True, "contracts": res["contracts"]})
        except Exception as e:
            return web.json_response({"ok": False, "message": str(e)})

    async def handle_auth_sms(request: web.Request) -> web.Response:
        body = await request.json()
        phone = str(body.get("phone", "")).strip()
        contract = body.get("contract") or {}
        try:
            client = DomruClient(tokens_file=DUMMY_TOKENS)
            client._phone = phone
            op_id = str(contract["operatorId"])
            client.operator = op_id
            client.ua.operator_id = op_id
            client.ua.account_id = str(contract["accountId"])
            client.ua.place_id = str(contract["placeId"])
            await client.send_sms(contract)
            return web.json_response({"ok": True})
        except Exception as e:
            return web.json_response(
                {"ok": False, "message": f"Не удалось отправить SMS: {e}"}
            )

    async def handle_auth_verify(request: web.Request) -> web.Response:
        body = await request.json()
        phone = str(body.get("phone", "")).strip()
        contract = body.get("contract") or {}
        code = str(body.get("code", "")).strip()
        try:
            os.makedirs(os.path.dirname(TOKENS_FILE), exist_ok=True)
            if os.path.exists(TOKENS_FILE):
                os.remove(TOKENS_FILE)
            client = DomruClient(tokens_file=TOKENS_FILE)
            client._phone = phone
            op_id = str(contract["operatorId"])
            client.operator = op_id
            client.ua.operator_id = op_id
            client.ua.account_id = str(contract["accountId"])
            client.ua.place_id = str(contract["placeId"])
            await client.verify_sms(contract, code)

            request_stream_restart()
            return web.json_response({"ok": True})
        except Exception as e:
            return web.json_response(
                {"ok": False, "message": f"Неверный код или ошибка: {e}"}
            )

    app.router.add_get("/auth", handle_auth_page)
    app.router.add_post("/api/auth/contracts", handle_auth_contracts)
    app.router.add_post("/api/auth/sms", handle_auth_sms)
    app.router.add_post("/api/auth/verify", handle_auth_verify)
