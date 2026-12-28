import asyncio
import hashlib
import os
from unittest.mock import AsyncMock

import pytest
from botocore.exceptions import ClientError
from fastapi.testclient import TestClient

os.environ.setdefault("R2_PUBLIC_BASE_URL", "https://example.invalid")

from app import config
from app.main import app
from app.routers import shikiho
from app.shikiho_summary import MAX_PAGE_BYTES, METRICS, json_bytes

URL = "/private/shikiho/summary/query"
AUTH = {"Authorization": "Bearer fixture-token"}
EDITION = "2026-09-16"


def observation(code):
    amount = {"state": "point", "value": "100.5", "lower": None, "upper": None}
    period = {
        "period_label": "連26.3予", "period_end_month": "2026-03", "period_kind": "annual",
        "scope": "consolidated", "origin": "shikiho_forecast", "metrics": {name: amount for name in METRICS},
        "share_basis_status": "unknown", "period_comparability": "unknown", "dps_component_hint": "unknown",
    }
    dividend = {"period_label": "26.3予", "period_end_month": "2026-03", "origin": "shikiho_forecast",
                "leg": "unknown", "component_kind": "unknown", "amount": amount}
    return {"code": code, "observed_at": "2026-09-17T09:00:00+09:00", "source_record_sha256": "a" * 64,
            "status": "partial", "periods": [period, period | {"period_label": "連27.3予", "period_end_month": "2027-03"},
                        period | {"period_label": "連28.3予", "period_end_month": "2028-03"}],
            "dividends": [dividend], "dividend_components_status": "unknown"}


def artifact(codes):
    return {"schema_version": 1, "edition_date": EDITION, "source": "sbi-shikiho",
            "parser_version": "shikiho-summary-v1", "records": [observation(code) for code in codes]}


def install(monkeypatch, payload, *, release_bytes=None):
    body = json_bytes(payload)
    release_id = hashlib.sha256(body).hexdigest()
    manifest = json_bytes({"schema_version": 1, "edition_date": EDITION, "release_id": release_id})
    prefix = f"shikiho/summary/{EDITION}"

    async def read(key, limit):
        if key == f"{prefix}/manifest.json":
            assert limit == 4096
            return manifest
        assert key == f"{prefix}/releases/{release_id}.json"
        assert limit == 2 * 1024 * 1024
        return body if release_bytes is None else release_bytes

    reader = AsyncMock(side_effect=read)
    monkeypatch.setattr(config, "SHIKIHO_API_KEY", "fixture-token")
    monkeypatch.setattr(shikiho, "read_shikiho_bytes", reader)
    return release_id, reader


def test_summary_pagination_in_request_order_and_bounded(monkeypatch):
    codes = [str(1000 + index) for index in range(37)]
    release_id, reader = install(monkeypatch, artifact(codes[1:]))
    client = TestClient(app)
    body = {"codes": codes, "edition_date": EDITION, "limit": 50}
    rejected = client.post(URL, json=body)
    assert rejected.status_code == 401
    reader.assert_not_called()
    collected = []
    pages = 0
    while True:
        result = client.post(URL, json=body, headers=AUTH)
        assert result.status_code == 200
        assert result.headers["Cache-Control"] == "private, no-store"
        assert len(result.content) <= MAX_PAGE_BYTES
        page = result.json()
        assert page["release_id"] == release_id and page["requested_count"] == 37
        assert page["offset"] == len(collected)
        collected.extend(page["items"])
        pages += 1
        if page["next_offset"] is None:
            break
        assert page["next_offset"] == len(collected)
        body.update(release_id=release_id, query_fingerprint=page["query_fingerprint"], offset=page["next_offset"])
    assert pages > 1
    assert [item["code"] for item in collected] == codes
    assert collected[0] == {"code": codes[0], "status": "not_saved", "record": None}
    assert all(item["record"]["status"] == "partial" for item in collected[1:])
    assert reader.await_count == pages + 1


def test_summary_filters_and_cursor_binding(monkeypatch):
    release_id, reader = install(monkeypatch, artifact(["123A", "123B"]))
    client = TestClient(app)
    body = {"codes": [" 123a ", "123b"], "edition_date": EDITION, "limit": 1,
            "metrics": ["eps"], "origins": ["shikiho_forecast"], "period_end_months": ["2026-03"]}
    result = client.post(URL, json=body, headers=AUTH)
    assert result.status_code == 200
    first = result.json()
    assert first["items"][0]["code"] == "123A"
    record = first["items"][0]["record"]
    assert record["dividends"] == []
    assert set(record["periods"][0]["metrics"]) == {"eps"}
    body.update(release_id=release_id, query_fingerprint=first["query_fingerprint"], offset=1)
    assert client.post(URL, json=body, headers=AUTH).json()["next_offset"] is None
    body["metrics"] = ["dps"]
    reader.reset_mock()
    assert client.post(URL, json=body, headers=AUTH).status_code == 422
    reader.assert_not_called()


@pytest.mark.parametrize("change", [
    {"codes": ["123a", "123A"]}, {"offset": 1}, {"edition_date": "2026-02-31"}, {"metrics": ["eps", "eps"]},
])
def test_summary_invalid_query_does_not_read(monkeypatch, change):
    _, reader = install(monkeypatch, artifact(["123A"]))
    body = {"codes": ["123A", "123B"], "edition_date": EDITION} | change
    assert TestClient(app).post(URL, json=body, headers=AUTH).status_code == 422
    reader.assert_not_called()


@pytest.mark.parametrize("damage", ["hash", "duplicate", "duplicate_period", "edition", "metric", "unknown_field", "amount"])
def test_summary_corrupt_release_fails_closed(monkeypatch, damage):
    payload = artifact(["123A"])
    if damage == "duplicate":
        payload["records"].append(payload["records"][0])
    elif damage == "duplicate_period":
        payload["records"][0]["periods"].append(payload["records"][0]["periods"][0])
    elif damage == "edition":
        payload["edition_date"] = "2026-09-17"
    elif damage == "metric":
        del payload["records"][0]["periods"][0]["metrics"]["eps"]
    elif damage == "unknown_field":
        payload["records"][0]["sections"] = {"hidden": "raw"}
    elif damage == "amount":
        payload["records"][0]["periods"][0]["metrics"]["eps"]["state"] = "missing"
    install(monkeypatch, payload, release_bytes=b"{}" if damage == "hash" else None)
    result = TestClient(app).post(URL, json={"codes": ["123A"], "edition_date": EDITION}, headers=AUTH)
    assert result.status_code == 503
    assert result.headers["X-Shikiho-Error"] == "invalid_data"
    assert "hidden" not in result.text


def test_summary_missing_manifest_and_pinned_release(monkeypatch):
    monkeypatch.setattr(config, "SHIKIHO_API_KEY", "fixture-token")
    reader = AsyncMock(side_effect=ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject"))
    monkeypatch.setattr(shikiho, "read_shikiho_bytes", reader)
    client = TestClient(app)
    body = {"codes": ["123A"], "edition_date": EDITION}
    assert client.post(URL, json=body, headers=AUTH).status_code == 404
    result = client.post(URL, json=body | {"release_id": "a" * 64}, headers=AUTH)
    assert result.status_code == 404
    assert result.headers["X-Shikiho-Error"] == "not_found"


def test_summary_dangling_manifest_is_invalid_data(monkeypatch):
    monkeypatch.setattr(config, "SHIKIHO_API_KEY", "fixture-token")
    reader = AsyncMock(side_effect=[
        json_bytes({"schema_version": 1, "edition_date": EDITION, "release_id": "a" * 64}),
        ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject"),
    ])
    monkeypatch.setattr(shikiho, "read_shikiho_bytes", reader)
    result = TestClient(app).post(URL, json={"codes": ["123A"], "edition_date": EDITION}, headers=AUTH)
    assert result.status_code == 503
    assert result.headers["X-Shikiho-Error"] == "invalid_data"


def test_summary_invalid_payload_authenticated_before_validation_and_no_echo(monkeypatch):
    _, reader = install(monkeypatch, artifact(["123A"]))
    client = TestClient(app)
    body = {"codes": ["hidden"], "edition_date": EDITION}
    assert client.post(URL, json=body).status_code == 401
    result = client.post(URL, json=body, headers=AUTH)
    assert result.status_code == 422 and "hidden" not in result.text
    assert result.headers["Cache-Control"] == "private, no-store"
    reader.assert_not_called()


def test_summary_duplicate_json_and_oversized_item_fail_closed(monkeypatch):
    monkeypatch.setattr(config, "SHIKIHO_API_KEY", "fixture-token")
    client = TestClient(app)
    body = {"codes": ["123A"], "edition_date": EDITION}
    duplicate = json_bytes(artifact(["123A"])).replace(b'"value":"100.5"', b'"value":"0","value":"100.5"', 1)
    release_id = hashlib.sha256(duplicate).hexdigest()
    reader = AsyncMock(return_value=duplicate)
    monkeypatch.setattr(shikiho, "read_shikiho_bytes", reader)
    result = client.post(URL, json=body | {"release_id": release_id}, headers=AUTH)
    assert result.status_code == 503 and result.headers["X-Shikiho-Error"] == "invalid_data"
    reader.return_value = b'{"schema_version":1,"schema_version":1,"edition_date":"2026-09-16","release_id":"' + b'a' * 64 + b'"}'
    result = client.post(URL, json=body, headers=AUTH)
    assert result.status_code == 503 and result.headers["X-Shikiho-Error"] == "invalid_data"
    payload = artifact(["123A"])
    period = payload["records"][0]["periods"][0]
    payload["records"][0]["periods"] = [
        period | {"period_label": f"連{year:02d}.3予", "period_end_month": f"20{year:02d}-03"}
        for year in range(50)
    ]
    install(monkeypatch, payload)
    result = client.post(URL, json=body, headers=AUTH)
    assert result.status_code == 503 and result.headers["X-Shikiho-Error"] == "invalid_data"


@pytest.mark.parametrize("version", ["shikiho-summary-v1", "shikiho-summary-v2"])
def test_financial_metrics_preserve_edition_and_v1_compatibility(monkeypatch, version):
    payload = artifact(["123A"])
    payload["parser_version"] = version
    if version.endswith("v2"):
        for period in payload["records"][0]["periods"]:
            period["metrics"] = period["metrics"] | {"pretax_profit": period["metrics"]["eps"]}
            period["metrics"]["ordinary_profit"] = {"state": "unresolved", "value": None, "lower": None, "upper": None}
    release_id, _ = install(monkeypatch, payload)
    client = TestClient(app)
    query = {"codes": ["123A"], "edition_date": EDITION, "release_id": release_id}
    full = client.post(URL, json=query, headers=AUTH)
    assert full.status_code == 200
    assert full.json()["parser_version"] == version
    metrics = full.json()["items"][0]["record"]["periods"][0]["metrics"]
    assert set(metrics) == (METRICS | {"pretax_profit"} if version.endswith("v2") else METRICS)
    result = client.post(URL, json=query | {"metrics": ["eps", "pretax_profit", "net_business_profit"]}, headers=AUTH)
    assert result.status_code == 200
    filtered = result.json()["items"][0]["record"]["periods"][0]["metrics"]
    assert filtered["eps"]["state"] == "point"
    assert filtered["pretax_profit"]["state"] == ("point" if version.endswith("v2") else "unresolved")
    assert filtered["net_business_profit"]["state"] == "unresolved"


def test_v1_rejects_new_financial_fields(monkeypatch):
    payload = artifact(["123A"])
    payload["records"][0]["periods"][0]["metrics"]["pretax_profit"] = {"state": "point", "value": "1", "lower": None, "upper": None}
    install(monkeypatch, payload)
    assert TestClient(app).post(URL, json={"codes": ["123A"], "edition_date": EDITION}, headers=AUTH).status_code == 503


@pytest.mark.parametrize("extra", ["pretax_profit", "net_business_profit"])
def test_v2_rejects_unknown_layout_or_conflated_metric(monkeypatch, extra):
    payload = artifact(["123A"])
    payload["parser_version"] = "shikiho-summary-v2"
    metrics = payload["records"][0]["periods"][0]["metrics"]
    metrics[extra] = metrics["eps"].copy()
    install(monkeypatch, payload)
    result = TestClient(app).post(URL, json={"codes": ["123A"], "edition_date": EDITION}, headers=AUTH)
    assert result.status_code == 503 and result.headers["X-Shikiho-Error"] == "invalid_data"

def install_shards(monkeypatch, index_edit=lambda value: value, shard_edit=lambda parts: parts):
    prefix = f"shikiho/summary/{EDITION}"
    bodies = [json_bytes(artifact([code])) for code in ("1201", "1301", "1401")]
    descriptors = [
        {"sha256": hashlib.sha256(body).hexdigest(), "codes": [code]}
        for code, body in zip(("1201", "1301", "1401"), bodies)
    ]
    index = index_edit({
        "schema_version": 2, "edition_date": EDITION, "source": "sbi-shikiho",
        "parser_version": "shikiho-summary-v1", "shards": descriptors,
    })
    encoded = json_bytes(index)
    release = hashlib.sha256(encoded).hexdigest()
    shards = shard_edit({
        f"{prefix}/shards/{shard['sha256']}.json": body
        for shard, body in zip(descriptors, bodies)
    })
    objects = {
        f"{prefix}/manifest.json": json_bytes({
            "schema_version": 1, "edition_date": EDITION, "release_id": release,
        }),
        f"{prefix}/releases/{release}.json": encoded,
        **shards,
    }

    async def read(key, limit):
        if key not in objects:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        assert len(objects[key]) <= limit
        return objects[key]

    reader = AsyncMock(side_effect=read)
    monkeypatch.setattr(config, "SHIKIHO_API_KEY", "fixture-token")
    monkeypatch.setattr(shikiho, "read_shikiho_bytes", reader)
    return release, reader


def test_sharded_summary_reads_only_needed_parts_and_preserves_page_order(monkeypatch):
    release, reader = install_shards(monkeypatch)
    client = TestClient(app)
    body = {"edition_date": EDITION, "codes": ["1401", "1101", "1201", "1301"], "limit": 20}
    response = client.post(URL, json=body, headers=AUTH)
    assert response.status_code == 200
    first = response.json()
    assert [item["code"] for item in first["items"]] == ["1401", "1101", "1201"]
    assert first["items"][1]["status"] == "not_saved"
    assert first["next_offset"] == 3
    assert first["release_id"] == release
    assert reader.await_count == 4  # manifest, index, and two requested shards
    reader.reset_mock()
    body.update(release_id=release, query_fingerprint=first["query_fingerprint"], offset=3)
    second = client.post(URL, json=body, headers=AUTH).json()
    assert second["next_offset"] is None
    assert [item["code"] for item in second["items"]] == ["1301"]
    assert reader.await_count == 2  # pinned index and remaining shard


@pytest.mark.parametrize("failure", ["missing", "wrong_hash", "coverage", "wrong_edition", "float_version"])
def test_sharded_summary_fails_closed(monkeypatch, failure):
    def edit_index(index):
        if failure == "coverage":
            index["shards"][0]["codes"] += ["1202"]
        if failure == "wrong_edition":
            index["edition_date"] = "2026-12-16"
        if failure == "float_version":
            index["schema_version"] = 2.0
        return index

    def edit_shards(shards):
        key = next(iter(shards))
        if failure == "missing":
            del shards[key]
        if failure == "wrong_hash":
            shards[key] += b" "
        return shards

    release, _ = install_shards(monkeypatch, edit_index, edit_shards)
    response = TestClient(app).post(URL, headers=AUTH, json={
        "edition_date": EDITION, "codes": ["1201"], "release_id": release,
    })
    assert response.status_code == 503
    assert response.headers["X-Shikiho-Error"] == "invalid_data"


def test_sharded_summary_deadline_includes_manifest_and_index(monkeypatch):
    _, reader = install_shards(monkeypatch)
    original = reader.side_effect

    async def read(key, limit):
        if "/releases/" in key:
            await asyncio.sleep(1)
        return await original(key, limit)

    reader.side_effect = read
    monkeypatch.setattr(shikiho, "_SUMMARY_DEADLINE_SECONDS", 0.05)
    response = TestClient(app).post(URL, headers=AUTH, json={
        "edition_date": EDITION, "codes": ["1201"],
    })
    assert response.status_code == 503
    assert response.headers["X-Shikiho-Error"] == "timeout"
    assert reader.await_count == 2
