import asyncio
import json
import os
from threading import Event
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from botocore.exceptions import ClientError, ConnectTimeoutError, ReadTimeoutError

from fastapi.testclient import TestClient
from urllib3.exceptions import ReadTimeoutError as StreamReadTimeoutError

os.environ.setdefault("R2_PUBLIC_BASE_URL", "https://example.invalid")

from app import config, dividend_source_storage as storage
from app.main import app
from app.routers import shikiho


def test_shikiho_auth_and_single_key(monkeypatch):
    monkeypatch.setattr(config, "SHIKIHO_API_KEY", "fixture-token")
    reader = AsyncMock(
        return_value=json.dumps(
            {
                "schema_version": 1,
                "code": "7203",
                "source": "sbi-shikiho",
                "edition_date": "2026-12-02",
                "observed_at": "2026-12-03T09:00:00+09:00",
                "company_name": "fixture",
                "sections": {"fixture": "test"},
            }
        ).encode()
    )
    monkeypatch.setattr(shikiho, "read_shikiho_bytes", reader)
    client = TestClient(app)
    rejected = client.get("/private/shikiho/7203")
    assert rejected.status_code == 401
    assert rejected.headers["cache-control"] == "private, no-store"
    assert rejected.headers["WWW-Authenticate"] == "Bearer"
    assert rejected.headers["X-Shikiho-Error"] == "authentication"
    assert UUID(rejected.headers["X-Request-ID"]).version == 4
    reader.assert_not_called()
    request_id = str(uuid4())
    result = client.get(
        "/private/shikiho/7203",
        headers={"Authorization": "Bearer fixture-token", "X-Request-ID": request_id},
    )
    assert result.status_code == 200
    assert result.headers["X-Request-ID"] == request_id
    assert "X-Shikiho-Error" not in result.headers
    assert result.headers["cache-control"] == "private, no-store"
    assert result.json()["code"] == "7203"
    reader.assert_awaited_once_with("shikiho/by-code/7203/latest.json", 128 * 1024)

@pytest.mark.parametrize(("error", "status", "reason"), [
    (storage.ShikihoReadBusy("hidden"), 503, "busy"),
    (storage.ShikihoConfigurationError("hidden"), 503, "configuration"),
    (storage.PrivateObjectInvalid("hidden"), 503, "invalid_data"),
    (storage.PrivateReadBudgetExceeded("hidden"), 503, "timeout"),
    (ConnectTimeoutError(endpoint_url="https://hidden.example"), 503, "timeout"),
    (ReadTimeoutError(endpoint_url="https://hidden.example"), 503, "timeout"),
    (StreamReadTimeoutError(None, "https://hidden.example", "hidden"), 503, "timeout"),
    (ClientError({"Error": {"Code": "NoSuchKey", "Message": "hidden"}}, "GetObject"), 404, "not_found"),
    (ClientError({"Error": {"Code": "AccessDenied", "Message": "hidden"}}, "GetObject"), 503, "configuration"),
    (ClientError({"Error": {"Code": "SlowDown", "Message": "hidden"}}, "GetObject"), 503, "busy"),
    (ClientError({"Error": {"Code": "Unknown", "Message": "hidden"}}, "GetObject"), 503, "unavailable"),
    (ClientError({"Error": {"Code": "429"}, "ResponseMetadata": {"HTTPStatusCode": 429}}, "GetObject"), 503, "busy"),
    (RuntimeError("hidden"), 503, "unavailable"),
])
def test_shikiho_classifies_storage_failures(monkeypatch, caplog, error, status, reason):
    monkeypatch.setattr(config, "SHIKIHO_API_KEY", "fixture-token")
    monkeypatch.setattr(shikiho, "read_shikiho_bytes", AsyncMock(side_effect=error))
    request_id = str(uuid4())
    result = TestClient(app).get(
        "/private/shikiho/7203",
        headers={"Authorization": "Bearer fixture-token", "X-Request-ID": request_id},
    )
    assert result.status_code == status
    assert result.headers["X-Request-ID"] == request_id
    assert result.headers["X-Shikiho-Error"] == reason
    assert result.headers.get("Retry-After") == ("60" if reason == "busy" else None)
    assert result.headers["cache-control"] == "private, no-store"
    assert result.json()["detail"] == (
        "no saved Shikiho observation" if status == 404 else "saved Shikiho observation unavailable"
    )
    messages = [json.loads(r.message) for r in caplog.records if '"event": "shikiho_read"' in r.message]
    assert len(messages) == 1
    assert messages[0]["request_id"] == request_id
    assert messages[0]["reason"] == reason
    assert messages[0]["stage"] == "storage"
    assert messages[0]["http_status"] == status
    assert messages[0]["elapsed_ms"] >= 0
    assert "hidden" not in caplog.text
    assert "fixture-token" not in caplog.text
    assert "7203" not in messages[0].values()


def test_shikiho_invalid_body_replaces_untrusted_request_id(monkeypatch, caplog):
    monkeypatch.setattr(config, "SHIKIHO_API_KEY", "fixture-token")
    monkeypatch.setattr(shikiho, "read_shikiho_bytes", AsyncMock(return_value=b"private-body"))
    result = TestClient(app).get(
        "/private/shikiho/7203",
        headers={"Authorization": "Bearer fixture-token", "X-Request-ID": "untrusted-id"},
    )
    assert result.status_code == 503
    assert result.headers["X-Shikiho-Error"] == "invalid_data"
    assert UUID(result.headers["X-Request-ID"]).version == 4
    assert "untrusted-id" not in caplog.text
    assert "private-body" not in caplog.text


def test_shikiho_missing_auth_config_never_reads_storage(monkeypatch):
    monkeypatch.setattr(config, "SHIKIHO_API_KEY", "")
    reader = AsyncMock()
    monkeypatch.setattr(shikiho, "read_shikiho_bytes", reader)
    result = TestClient(app).get("/private/shikiho/7203")
    assert result.status_code == 503
    assert result.headers["X-Shikiho-Error"] == "configuration"
    reader.assert_not_awaited()


def configure_storage(monkeypatch):
    for name, value in {
        "BUCKET": "fixture-bucket",
        "ENDPOINT": "https://" + "a" * 32 + ".r2.cloudflarestorage.com",
        "ACCESS_KEY_ID": "fixture-id",
        "SECRET_ACCESS_KEY": "fixture-secret",
    }.items():
        monkeypatch.setattr(config, "SHIKIHO_PRIVATE_R2_" + name, value)


async def test_shikiho_slots_survive_cancellation_and_recover(monkeypatch):
    configure_storage(monkeypatch)
    entered = [Event(), Event()]
    release = Event()

    def worker(key, limit, *, available_chunks, private_config):
        assert available_chunks is True
        assert private_config[0]["BUCKET"] == "fixture-bucket"
        if key in {"first", "second"}:
            entered[0 if key == "first" else 1].set()
            assert release.wait(5)
        return b"{}"

    monkeypatch.setattr(storage, "_read_claimed", worker)
    first = asyncio.create_task(storage.read_shikiho_bytes("first", 100))
    second = asyncio.create_task(storage.read_shikiho_bytes("second", 100))
    try:
        assert await asyncio.to_thread(entered[0].wait, 2)
        assert await asyncio.to_thread(entered[1].wait, 2)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        with pytest.raises(storage.ShikihoReadBusy):
            await storage.read_shikiho_bytes("third", 100)
    finally:
        release.set()
        await asyncio.gather(first, second, return_exceptions=True)
    assert second.result() == b"{}"
    for _ in range(50):
        try:
            assert await storage.read_shikiho_bytes("third", 100) == b"{}"
            break
        except storage.ShikihoReadBusy:
            await asyncio.sleep(0.01)
    else:
        pytest.fail("Shikiho read capacity did not recover")


def test_shikiho_invalid_storage_settings_are_classified_and_slot_released(monkeypatch):
    configure_storage(monkeypatch)
    monkeypatch.setattr(config, "SHIKIHO_PRIVATE_R2_ACCESS_KEY_ID", "")
    with pytest.raises(storage.ShikihoConfigurationError):
        storage._read_shikiho_sync("fixture", 100)
    assert storage._SHIKIHO_READ_SLOT.acquire(blocking=False)
    storage._SHIKIHO_READ_SLOT.release()
