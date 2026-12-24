import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from app.routers.health import router


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("K_SERVICE", "market-info-api")
    monkeypatch.setenv("K_REVISION", "market-info-api-00123-test")
    monkeypatch.setenv("APP_SOURCE_COMMIT", "a" * 40)
    monkeypatch.setenv("PRIVATE_VALUE", "never-emit-this-canary")
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_health_is_unchanged_without_probe(client, capsys):
    assert client.get("/health").json() == {"status": "ok"}
    assert capsys.readouterr().out == ""


def test_probe_emits_only_correlated_process_versions(client, capsys):
    response = client.get("/health", headers={"x-health-center-runtime-probe": "1"})
    assert response.status_code == 200 and response.json() == {"status": "ok"}
    raw = capsys.readouterr().out
    rows = [json.loads(line) for line in raw.splitlines()]
    assert {r["runtime"] for r in rows} == {"python", "openssl", "libexpat"}
    assert len({r["measurement_id"] for r in rows}) == 1
    assert len({r["observed_at"] for r in rows}) == 1
    assert all(r["deployment_id"] == "market-info-api-00123-test" and r["commit_sha"] == "a" * 40
               and r["phase"] == "runtime" and r["provider"] == "cloud-run" for r in rows)
    assert "never-emit-this-canary" not in raw and "PRIVATE_VALUE" not in raw


@pytest.mark.parametrize("key,value", [("APP_SOURCE_COMMIT", "not-a-commit"),
                                       ("K_SERVICE", "other"), ("K_REVISION", "unknown")])
def test_unbound_probe_does_not_claim_runtime(client, monkeypatch, capsys, key, value):
    monkeypatch.setenv(key, value)
    assert client.get("/health", headers={"x-health-center-runtime-probe": "1"}).status_code == 200
    assert capsys.readouterr().out == ""


def test_log_write_failure_cannot_break_health(client, monkeypatch):
    def failed(*args, **kwargs):
        raise OSError("test stdout unavailable")
    monkeypatch.setattr("builtins.print", failed)
    assert client.get("/health", headers={"x-health-center-runtime-probe": "1"}).json() == {"status": "ok"}


def test_unexpected_library_version_cannot_break_health(client, monkeypatch, capsys):
    monkeypatch.setattr("app.runtime_measurement.ssl.OPENSSL_VERSION", "unknown")
    assert client.get("/health", headers={"x-health-center-runtime-probe": "1"}).json() == {"status": "ok"}
    assert capsys.readouterr().out == ""
