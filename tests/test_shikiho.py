import json
import os
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

os.environ.setdefault("R2_PUBLIC_BASE_URL", "https://example.invalid")

from app import config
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
    reader.assert_not_called()
    result = client.get(
        "/private/shikiho/7203", headers={"Authorization": "Bearer fixture-token"}
    )
    assert result.status_code == 200
    assert result.json()["code"] == "7203"
    reader.assert_awaited_once_with("shikiho/by-code/7203/latest.json", 128 * 1024)
