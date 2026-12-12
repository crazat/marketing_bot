from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from services import webhook_guard
from services.webhook_guard import SECRET_HEADER, verify_telegram_request

CHAT_ID = "111222333"


def _update(sender: str = CHAT_ID) -> dict:
    return {
        "callback_query": {
            "id": "cb-1",
            "data": "approve:42",
            "from": {"id": int(sender)},
            "message": {"message_id": 7, "chat": {"id": int(sender)}},
        }
    }


def _client(monkeypatch, secret: str | None = "s3cret", allow_unsigned: bool = False) -> TestClient:
    monkeypatch.setattr(webhook_guard, "_config_value", lambda name: {
        "TELEGRAM_WEBHOOK_SECRET": secret or "",
        "TELEGRAM_CHAT_ID": CHAT_ID,
    }.get(name, ""))
    if allow_unsigned:
        monkeypatch.setenv("TELEGRAM_WEBHOOK_ALLOW_UNSIGNED", "true")
    else:
        monkeypatch.delenv("TELEGRAM_WEBHOOK_ALLOW_UNSIGNED", raising=False)

    app = FastAPI()

    @app.post("/hook")
    async def hook(request: Request):
        verify_telegram_request(request, await request.json())
        return {"ok": True}

    return TestClient(app)


def test_valid_secret_and_sender_passes(monkeypatch):
    client = _client(monkeypatch)
    resp = client.post("/hook", json=_update(), headers={SECRET_HEADER: "s3cret"})
    assert resp.status_code == 200


def test_missing_secret_header_is_rejected(monkeypatch):
    client = _client(monkeypatch)
    assert client.post("/hook", json=_update()).status_code == 401


def test_wrong_secret_header_is_rejected(monkeypatch):
    client = _client(monkeypatch)
    resp = client.post("/hook", json=_update(), headers={SECRET_HEADER: "guess"})
    assert resp.status_code == 401


def test_callback_from_other_chat_is_rejected(monkeypatch):
    client = _client(monkeypatch)
    resp = client.post("/hook", json=_update("999"), headers={SECRET_HEADER: "s3cret"})
    assert resp.status_code == 403


def test_unconfigured_secret_fails_closed(monkeypatch):
    client = _client(monkeypatch, secret=None)
    assert client.post("/hook", json=_update()).status_code == 503


def test_allow_unsigned_still_checks_sender(monkeypatch):
    client = _client(monkeypatch, secret=None, allow_unsigned=True)
    assert client.post("/hook", json=_update()).status_code == 200
    assert client.post("/hook", json=_update("999")).status_code == 403
