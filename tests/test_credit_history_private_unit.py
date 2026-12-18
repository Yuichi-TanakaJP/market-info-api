from __future__ import annotations

import asyncio
import copy
import json
import threading
from pathlib import Path

import pytest
import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from botocore.exceptions import ClientError

from app import config, credit_history_storage
from app.credit_history_wire import PREFIX, canonical, digest
from app.routers import credit_history as router

FIXTURE = Path(__file__).parent / "fixtures/credit_inventory_daily_builder_shape.json"


def test_cancelled_read_waits_for_blocking_worker(monkeypatch):
    started = threading.Event()
    release = threading.Event()

    def read_sync(key, limit):
        started.set()
        assert release.wait(5)
        return b"value"

    async def exercise():
        task = asyncio.create_task(credit_history_storage.read_bytes("fixture", 8))
        try:
            assert await asyncio.to_thread(started.wait, 5)
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
            task.cancel()
            await asyncio.sleep(0)
            assert not task.done()
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    monkeypatch.setattr(credit_history_storage, "_read_sync", read_sync)
    asyncio.run(exercise())


def build_objects(payloads):
    objects, entries = {}, []
    for payload in payloads:
        body = canonical(payload)
        sha = digest(body)
        key = f"{PREFIX}/months/{payload['broker']}/{payload['month']}/{sha}.json"
        objects[key] = body
        entries.append(
            dict(
                broker=payload["broker"],
                month=payload["month"],
                sha256=sha,
                bytes=len(body),
                key=key,
                observed_dates=payload["observed_dates"],
            )
        )
    manifest = canonical(
        dict(
            schema="credit-inventory-history-manifest-v1",
            entries=sorted(entries, key=lambda x: (x["broker"], x["month"])),
        )
    )
    generation = digest(manifest)
    objects[f"{PREFIX}/manifest.json"] = manifest
    objects[f"{PREFIX}/generations/{generation}.json"] = manifest
    return objects, generation


@pytest.fixture
def setup(monkeypatch):
    monkeypatch.setattr(config, "CREDIT_HISTORY_API_KEY", "test-only-owner-key")
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    objects, generation = build_objects([payload])
    calls = []

    async def read(key, limit):
        calls.append((key, limit))
        if key not in objects:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        body = objects[key]
        if len(body) > limit:
            raise ValueError("oversized")
        return body

    monkeypatch.setattr(credit_history_storage, "read_bytes", read)
    app = FastAPI()
    app.include_router(router.router)
    with TestClient(app) as client:
        yield client, payload, objects, calls, generation


def get(client, **params):
    query = dict(
        broker="smbc_nikko", codes="2730", start="2026-09-01", end="2026-09-30"
    )
    query.update(params)
    return client.get(
        "/private/credit-inventory/history",
        params=query,
        headers={"Authorization": "Bearer test-only-owner-key"},
    )


def test_auth_closed_and_no_storage_access(setup, monkeypatch):
    client, _, _, calls, _ = setup
    assert client.get("/private/credit-inventory/history").status_code == 401
    monkeypatch.setattr(config, "CREDIT_HISTORY_API_KEY", "")
    response = get(client)
    assert response.status_code == 503 and calls == []
    assert response.headers["cache-control"] == "private, no-store"


def test_builder_shape_zero_unknown_restock_and_gaps(setup):
    client, payload, _, calls, generation = setup
    response = get(client, codes="367A,2730")
    assert response.status_code == 200, response.text
    page = response.json()
    assert page["generation"] == generation
    assert page["complete"] and page["next_cursor"] is None
    assert page["live_executability_confirmed"] is False
    rows = page["observations"]
    present = [r for r in rows if r["code"] == "2730"]
    assert [r["record"]["available_shares"] for r in present] == [500, 0, None, 1200]
    assert [r["observed_date"] for r in present] == payload["observed_dates"]
    assert all(r["record"] is None for r in rows if r["code"] == "367A")
    assert all(r["collection_completeness"] == "not_attested" for r in rows)
    assert len(calls) == 3  # latest manifest + pinned manifest + one month
    assert response.headers["cache-control"] == "private, no-store"
    assert len(response.content) <= router.MAX_RESPONSE_BYTES


def test_generation_pinned_pages_even_when_latest_changes(setup):
    client, payload, objects, calls, old_generation = setup
    codes = [f"{1000 + i}" for i in range(20)]
    # Six observation days * twenty requested codes force pagination.
    for day in (25, 28):
        snapshot = copy.deepcopy(payload["snapshots"][0])
        snapshot["observed_date"] = f"2026-09-{day}"
        snapshot["observed_at"] = f"2026-09-{day}T09:00:00+09:00"
        snapshot["source_snapshot_id"] = (
            f"smbc_nikko:{snapshot['observed_at']}:{snapshot['source_sha256']}"
        )
        payload["snapshots"].append(snapshot)
        payload["observed_dates"].append(snapshot["observed_date"])
    payload["selected_snapshot_count"] = payload["source_snapshot_count"] = 6
    new, generation = build_objects([payload])
    objects.clear()
    objects.update(new)
    first = get(client, codes=",".join(codes)).json()
    assert first["complete"] is False and len(first["observations"]) == 100
    objects[f"{PREFIX}/manifest.json"] = b"broken-latest"
    calls.clear()
    response = get(client, codes=",".join(reversed(codes)), cursor=first["next_cursor"])
    assert response.status_code == 200, response.text
    second = response.json()
    assert second["generation"] == generation and second["complete"]
    assert len(second["observations"]) == 20 and len(calls) == 2
    assert get(client, cursor=first["next_cursor"]).status_code == 400
    assert (
        get(
            client, codes=",".join(codes), cursor=first["next_cursor"] + "x"
        ).status_code
        == 400
    )


def test_missing_months_and_partial_not_zero(setup):
    client, _, _, _, _ = setup
    page = get(client, start="2026-08-01", end="2026-10-31").json()
    assert page["missing_months"] == ["2026-08", "2026-10"]
    assert len(page["observations"]) == 4
    page = get(client, start="2026-01-01", end="2026-01-31").json()
    assert page["observations"] == [] and page["missing_months"] == ["2026-01"]


@pytest.mark.parametrize(
    "params",
    [
        dict(codes="2730,2730"),
        dict(codes="../x"),
        dict(codes=",".join(str(1000 + i) for i in range(21))),
        dict(start="2026-10-01"),
        dict(start="2025-08-01"),
        dict(cursor="forged"),
    ],
)
def test_invalid_filter_does_not_read_storage(setup, params):
    client, _, _, calls, _ = setup
    assert get(client, **params).status_code in {400, 422}
    assert calls == []


def test_tampered_artifact_not_served(setup):
    client, _, objects, _, _ = setup
    key = next(k for k in objects if "/months/" in k)
    objects[key] = objects[key].replace(b"500", b"501")
    response = get(client)
    assert response.status_code == 502
    assert "501" not in response.text


def test_missing_pinned_generation_not_success(setup):
    client, _, objects, _, generation = setup
    del objects[f"{PREFIX}/generations/{generation}.json"]
    assert get(client).status_code == 503


def test_unbounded_or_unsafe_manifest_is_rejected(setup):
    client, _, objects, _, _ = setup
    manifest = json.loads(objects[f"{PREFIX}/manifest.json"])
    manifest["entries"][0]["key"] = "unrelated/secret.json"
    raw = canonical(manifest)
    generation = digest(raw)
    objects[f"{PREFIX}/manifest.json"] = raw
    objects[f"{PREFIX}/generations/{generation}.json"] = raw
    assert get(client).status_code == 502


def test_byte_bound_paginates_without_losing_observations(setup):
    client, payload, objects, _, _ = setup
    codes = [str(1000 + i) for i in range(20)]
    for snapshot in payload["snapshots"]:
        record = copy.deepcopy(snapshot["by_code"]["2730"])
        record["regulation_sources_raw"] = "x" * 4096
        record["regulation_details_raw"] = "y" * 4096
        snapshot["by_code"] = {c: copy.deepcopy(record) for c in codes}
        snapshot["record_count"] = len(codes)
    new, _ = build_objects([payload])
    objects.clear()
    objects.update(new)
    cursor, rows, pages = None, [], 0
    while True:
        response = get(
            client, codes=",".join(codes), **({"cursor": cursor} if cursor else {})
        )
        assert response.status_code == 200, response.text
        assert len(response.content) <= router.MAX_RESPONSE_BYTES
        page = response.json()
        rows.extend(page["observations"])
        pages += 1
        if page["complete"]:
            break
        cursor = page["next_cursor"]
        assert pages < 10
    assert pages > 1 and len(rows) == 80
    assert len({(r["observed_date"], r["code"]) for r in rows}) == 80


def test_month_pages_and_empty_month_slice(setup):
    client, september, objects, _, _ = setup
    october = copy.deepcopy(september)
    october["month"] = "2026-10"
    for s in october["snapshots"]:
        s["observed_date"] = s["observed_date"].replace("2026-09", "2026-10")
        s["observed_at"] = s["observed_at"].replace("2026-09", "2026-10")
        s["source_snapshot_id"] = f"smbc_nikko:{s['observed_at']}:{s['source_sha256']}"
    october["observed_dates"] = [s["observed_date"] for s in october["snapshots"]]
    new, _ = build_objects([september, october])
    objects.clear()
    objects.update(new)
    first = get(client, start="2026-09-29", end="2026-10-30").json()
    assert first["observations"] == [] and first["complete"] is False
    second = get(
        client, start="2026-09-29", end="2026-10-30", cursor=first["next_cursor"]
    ).json()
    assert second["page_month"] == "2026-10" and len(second["observations"]) == 4
    assert second["complete"] and second["missing_months"] == []


def coverage(client, **filters):
    request = dict(codes=["2730", "367A"], start="2026-09-01", end="2026-09-30")
    request.update(filters)
    return client.post("/private/credit-inventory/coverage", json=request,
                       headers={"Authorization": "Bearer test-only-owner-key"})


def _sbi_month(payload):
    result = copy.deepcopy(payload)
    result["broker"] = "sbi"
    for snapshot in result["snapshots"]:
        snapshot["source_snapshot_id"] = f"sbi:{snapshot['observed_at']}:{snapshot['source_sha256']}"
        snapshot["by_code"] = {"2730": dict(position_status="available", position_status_raw="available",
                                    available_shares=None, unit_upper_limit_raw=None,
                                    is_short=True, is_long=False, is_daily=None, is_hyper=None)}
        snapshot["record_count"] = 1
    return result


def _month(payload, month):
    result = copy.deepcopy(payload)
    old = result["month"]
    result["month"] = month
    result["observed_dates"] = [day.replace(old, month) for day in result["observed_dates"]]
    for snapshot in result["snapshots"]:
        snapshot["observed_date"] = snapshot["observed_date"].replace(old, month)
        snapshot["observed_at"] = snapshot["observed_at"].replace(old, month)
        snapshot["source_snapshot_id"] = snapshot["source_snapshot_id"].replace(old, month)
    return result


def test_coverage_large_cohort_two_brokers_one_read_per_month(setup):
    client, payload, objects, calls, _ = setup
    sbi = _sbi_month(payload)
    october = _month(payload, "2026-10")
    sbi_october = _month(sbi, "2026-10")
    new, generation = build_objects([payload, sbi, october, sbi_october])
    objects.clear()
    objects.update(new)
    codes = [str(i) for i in range(1000, 1233)] + ["2730", "367A"]
    response = coverage(client, codes=list(reversed(codes)), start="2026-09-20", end="2026-10-20")
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    body = response.json()
    assert body["generation"] == generation and body["codes"] == sorted(codes)
    assert len(calls) == 6 and len({key for key, _ in calls}) == 6
    assert body["collection_completeness"] == "not_attested"
    assert body["live_executability_confirmed"] is False
    for broker in body["brokers"]:
        assert broker["status"] == "ok" and broker["missing_months"] == []
        assert len(broker["stocks"]) == 235
        row = next(s for s in broker["stocks"] if s["code"] == "2730")
        assert row["source_row_count"] == len(broker["snapshot_dates"])
        missing = next(s for s in broker["stocks"] if s["code"] == "367A")
        assert missing == {"code": "367A", "source_row_count": 0, "latest_record": None}
    assert body["brokers"][1]["stocks"][-2]["latest_record"] == {
        "position_status": "available", "is_short": True, "is_long": False,
    }


def test_coverage_omitted_latest_and_missing_vs_unread(setup):
    client, payload, objects, _, _ = setup
    payload["snapshots"][-1]["by_code"] = {"367A": payload["snapshots"][-1]["by_code"]["2730"]}
    payload["snapshots"][-1]["record_count"] = 1
    new, _ = build_objects([payload])
    objects.clear()
    objects.update(new)
    page = coverage(client).json()
    first, second = page["brokers"]
    assert first["stocks"][0] == {"code": "2730", "source_row_count": 3, "latest_record": None}
    assert second["status"] == "ok" and second["missing_months"] == ["2026-09"]
    assert all(row["source_row_count"] == 0 for row in second["stocks"])
    key = next(k for k in objects if "/months/" in k)
    objects[key] = b"changed"
    first, second = coverage(client).json()["brokers"]
    assert first == dict(broker="smbc_nikko", status="upstream_unavailable", stocks=[],
                         missing_months=[], snapshot_dates=[], latest_observed_at=None)
    assert second["status"] == "ok"


def test_coverage_generation_pin_failure(setup):
    client, _, objects, calls, generation = setup
    del objects[f"{PREFIX}/generations/{generation}.json"]
    assert coverage(client).status_code == 503
    assert len(calls) == 2


def test_coverage_keeps_generation_when_latest_changes_between_reads(setup, monkeypatch):
    client, payload, objects, _, generation = setup
    existing_read = credit_history_storage.read_bytes
    updated_objects, updated_generation = build_objects([payload, _sbi_month(payload)])

    async def read(key, limit):
        value = await existing_read(key, limit)
        if key == f"{PREFIX}/manifest.json":
            objects.update(updated_objects)
        return value

    monkeypatch.setattr(credit_history_storage, "read_bytes", read)
    result = coverage(client).json()
    assert generation != updated_generation and result["generation"] == generation
    assert result["brokers"][1]["missing_months"] == ["2026-09"]
    assert coverage(client).json()["generation"] == updated_generation


@pytest.mark.asyncio
async def test_coverage_and_history_share_monthly_read_gate(monkeypatch):
    monkeypatch.setattr(config, "CREDIT_HISTORY_API_KEY", "test-only-owner-key")
    monkeypatch.setattr(router, "_gate", asyncio.Semaphore(1))
    monkeypatch.setattr(router, "_coverage_gate", asyncio.Semaphore(1))
    payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
    objects, _ = build_objects([payload, _month(payload, "2026-10")])
    entered = asyncio.Event()
    release = asyncio.Event()
    calls = []

    async def read(key, limit):
        calls.append(key)
        if len(calls) == 3:
            entered.set()
            await release.wait()
        return objects[key]

    monkeypatch.setattr(credit_history_storage, "read_bytes", read)
    app = FastAPI()
    app.include_router(router.router)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        headers = {"Authorization": "Bearer test-only-owner-key"}
        summary = asyncio.create_task(client.post("/private/credit-inventory/coverage", headers=headers,
            json={"codes":["2730"],"start":"2026-09-20","end":"2026-10-20"}))
        await entered.wait()
        history = asyncio.create_task(client.get("/private/credit-inventory/history", headers=headers,
            params={"broker":"smbc_nikko","codes":"2730","start":"2026-09-01","end":"2026-09-30"}))
        try:
            await asyncio.sleep(0)
            assert len(calls) == 3 and not history.done()
        finally:
            release.set()
        assert all(response.status_code == 200 for response in await asyncio.gather(summary, history))
        assert len(calls) == 7
        # Detail's manifest and month run before coverage advances to October.
        assert calls[3] == f"{PREFIX}/manifest.json"
        assert "/2026-09/" in calls[5] and "/2026-10/" in calls[6]


def test_coverage_three_calendar_months_and_maximum_codes(setup):
    client, payload, objects, calls, _ = setup
    months = ["2026-01", "2026-02", "2026-03"]
    new, generation = build_objects([
        _month(broker_payload, month)
        for broker_payload in (payload, _sbi_month(payload)) for month in months
    ])
    objects.clear()
    objects.update(new)
    codes = [str(i) for i in range(1000, 6000)]
    response = coverage(client, codes=codes, start="2026-01-31", end="2026-03-02")
    assert response.status_code == 200, response.text
    assert len(response.content) <= router.MAX_COVERAGE_RESPONSE_BYTES
    body = response.json()
    assert body["generation"] == generation and len(calls) == 8
    for broker in body["brokers"]:
        assert broker["missing_months"] == []
        assert len(broker["stocks"]) == 5000
        assert broker["snapshot_dates"] == ["2026-02-01", "2026-02-08", "2026-02-15",
                                            "2026-02-22", "2026-03-01"]


@pytest.mark.parametrize("end,shares", [("2026-09-08", 0), ("2026-09-15", None),
                                          ("2026-09-22", 1200)])
def test_coverage_latest_native_values_without_forward_fill(setup, end, shares):
    client, _, _, _, _ = setup
    page = coverage(client, codes=["2730"], end=end).json()["brokers"][0]
    assert page["stocks"][0]["latest_record"]["available_shares"] == shares
    assert page["latest_observed_at"].startswith(end)


@pytest.mark.parametrize("filters", [dict(codes=[]), dict(codes=["2730", "2730"]),
    dict(codes=["abcd"]), dict(start="2026-08-01"), dict(start="2026-09-31"),
    dict(codes=[str(i) for i in range(1000, 6001)])])
def test_coverage_rejects_invalid_filters_before_storage(setup, filters):
    client, _, _, calls, _ = setup
    assert coverage(client, **filters).status_code == 422
    assert calls == []


def test_coverage_auth_and_request_bytes(setup):
    client, _, _, calls, _ = setup
    assert client.post("/private/credit-inventory/coverage", json={}).status_code == 401
    response = client.post("/private/credit-inventory/coverage",
                           content=b" " * (router.MAX_COVERAGE_REQUEST_BYTES + 1),
                           headers={"Authorization": "Bearer test-only-owner-key"})
    assert response.status_code == 413
    assert response.headers["cache-control"] == "private, no-store"
    assert calls == []
