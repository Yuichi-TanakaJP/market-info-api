"""Owner-scoped bounded history extraction; codes are filters, never authorization."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import re
from datetime import date
from typing import Annotated, Literal

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import Field, model_validator

from app import config, credit_history_storage
from app.credit_history_wire import (
    PREFIX,
    MAX_MANIFEST_BYTES,
    DailyArtifact,
    Manifest,
    NikkoRecord,
    SbiRecord,
    WireModel,
    canonical,
    digest,
)

router = APIRouter(
    prefix="/private/credit-inventory", tags=["private-credit-inventory"]
)
_bearer = HTTPBearer(auto_error=False)
_gate = asyncio.Semaphore(1)
_coverage_gate = asyncio.Semaphore(1)
MAX_RESPONSE_BYTES = 256 * 1024
MAX_ROWS = 100
MAX_COVERAGE_REQUEST_BYTES = 128 * 1024
MAX_COVERAGE_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_COVERAGE_CODES = 5000
logger = logging.getLogger(__name__)


def error(status, message):
    return HTTPException(
        status_code=status,
        detail=message,
        headers={"Cache-Control": "private, no-store"},
    )


async def require_key(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Security(_bearer)],
):
    expected = config.CREDIT_HISTORY_API_KEY
    if not expected:
        raise error(503, "private credit-history authentication is not configured")
    if (
        credentials is None
        or credentials.scheme.lower() != "bearer"
        or not hmac.compare_digest(credentials.credentials.encode(), expected.encode())
    ):
        exc = error(401, "invalid or missing bearer token")
        exc.headers["WWW-Authenticate"] = "Bearer"
        raise exc


class Observation(WireModel):
    code: str
    observed_date: str
    observed_at: str
    source_sha256: str
    source_snapshot_id: str
    collection_completeness: Literal["not_attested"]
    record: NikkoRecord | SbiRecord | None


class HistoryPage(WireModel):
    schema: Literal["credit-inventory-history-page-v1"]
    generation: str
    broker: Literal["smbc_nikko", "sbi"]
    codes: list[str]
    start: str
    end: str
    page_month: str | None
    observations: list[Observation] = Field(max_length=MAX_ROWS)
    # Months with no shared source object are explicit, never assumed zero.
    missing_months: list[str]
    complete: bool
    next_cursor: str | None
    live_executability_confirmed: Literal[False] = False


class CoverageQuery(WireModel):
    codes: list[Annotated[str, Field(pattern=r"^[0-9A-Z]{4,5}$")]] = Field(
        min_length=1, max_length=MAX_COVERAGE_CODES
    )
    start: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
    end: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")

    @model_validator(mode="after")
    def validate_filters(self):
        if len(set(self.codes)) != len(self.codes):
            raise ValueError("duplicate code")
        days = (date.fromisoformat(self.end) - date.fromisoformat(self.start)).days
        if not 0 <= days <= 30:
            raise ValueError("observation range must be 1 to 31 days inclusive")
        return self


class NikkoCoverageRecord(WireModel):
    available_shares: int | None = Field(ge=0)
    general_short: bool | None
    has_exchange_regulation: bool | None
    has_internal_regulation: bool | None


class SbiCoverageRecord(WireModel):
    position_status: Literal["available", "limited", "unavailable", "unknown"]
    is_short: bool | None
    is_long: bool | None


class CoverageStock(WireModel):
    code: str
    source_row_count: int = Field(ge=0, le=31)
    latest_record: NikkoCoverageRecord | SbiCoverageRecord | None


class BrokerCoverage(WireModel):
    broker: Literal["smbc_nikko", "sbi"]
    status: Literal["ok", "upstream_unavailable"]
    missing_months: list[str]
    snapshot_dates: list[str]
    latest_observed_at: str | None
    stocks: list[CoverageStock] = Field(max_length=MAX_COVERAGE_CODES)


class CoverageResult(WireModel):
    schema: Literal["credit-inventory-coverage-v1"]
    generation: str = Field(pattern=r"^[0-9a-f]{64}$")
    codes: list[str]
    start: str
    end: str
    collection_completeness: Literal["not_attested"] = "not_attested"
    live_executability_confirmed: Literal[False] = False
    brokers: list[BrokerCoverage] = Field(min_length=2, max_length=2)


def _token(value):
    body = base64.urlsafe_b64encode(canonical(value)).decode().rstrip("=")
    signature = hmac.new(
        config.CREDIT_HISTORY_API_KEY.encode(),
        ("credit-history-v1:" + body).encode(),
        hashlib.sha256,
    ).hexdigest()
    return body + "." + signature


def _decode(token):
    try:
        body, signature = token.split(".")
        expected = hmac.new(
            config.CREDIT_HISTORY_API_KEY.encode(),
            ("credit-history-v1:" + body).encode(),
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(signature, expected):
            raise ValueError()
        value = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        if (
            set(value) != {"generation", "query", "month", "offset"}
            or not re.fullmatch(r"[0-9a-f]{64}", value["generation"])
            or type(value["month"]) is not int
            or type(value["offset"]) is not int
            or value["month"] < 0
            or value["offset"] < 0
        ):
            raise ValueError()
        return value
    except Exception as exc:
        raise error(400, "invalid history cursor") from exc


def _months(start, end):
    y, m = start.year, start.month
    result = []
    while (y, m) <= (end.year, end.month):
        result.append(f"{y:04}-{m:02}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return result


async def _load_artifact(entry, broker):
    body = await credit_history_storage.read_bytes(entry.key, entry.bytes)
    if len(body) != entry.bytes or digest(body) != entry.sha256:
        raise ValueError("artifact integrity mismatch")
    artifact = DailyArtifact.model_validate_json(body)
    if (
        artifact.broker != broker
        or artifact.month != entry.month
        or artifact.observed_dates != entry.observed_dates
    ):
        raise ValueError("artifact identity mismatch")
    return artifact


async def _page(broker, codes, start, end, cursor):
    requested = codes.split(",")
    if (
        not 1 <= len(requested) <= 20
        or len(set(requested)) != len(requested)
        or any(not re.fullmatch(r"[0-9A-Z]{4,5}", c) for c in requested)
    ):
        raise error(422, "codes must contain 1 to 20 unique JPX codes")
    requested.sort()
    if start > end or (end - start).days > 366:
        raise error(
            422, "observation range must be ordered and at most 367 days inclusive"
        )
    query = digest(canonical([broker, requested, start.isoformat(), end.isoformat()]))
    position = _decode(cursor) if cursor else None
    if position and position["query"] != query:
        raise error(400, "cursor does not match request")
    generation = position["generation"] if position else None
    manifest_key = (
        f"{PREFIX}/generations/{generation}.json"
        if generation
        else f"{PREFIX}/manifest.json"
    )
    raw = await credit_history_storage.read_bytes(manifest_key, MAX_MANIFEST_BYTES)
    if generation and digest(raw) != generation:
        raise ValueError("generation digest mismatch")
    manifest = Manifest.model_validate_json(raw)
    generation = digest(raw)
    # The first request also verifies that its fixed generation exists.
    if not position:
        pinned = await credit_history_storage.read_bytes(
            f"{PREFIX}/generations/{generation}.json", MAX_MANIFEST_BYTES
        )
        if pinned != raw:
            raise ValueError("generation unavailable")
    months = _months(start, end)
    entries = {
        e.month: e for e in manifest.entries if e.broker == broker and e.month in months
    }
    missing = [m for m in months if m not in entries]
    available = [entries[m] for m in months if m in entries]
    month_index, offset = (
        (position["month"], position["offset"]) if position else (0, 0)
    )
    if month_index >= len(available) and (position or available):
        raise error(400, "cursor position out of range")
    result = dict(
        schema="credit-inventory-history-page-v1",
        generation=generation,
        broker=broker,
        codes=requested,
        start=start.isoformat(),
        end=end.isoformat(),
        page_month=None,
        observations=[],
        missing_months=missing,
        complete=True,
        next_cursor=None,
        live_executability_confirmed=False,
    )
    if not available:
        return result
    entry = available[month_index]
    artifact = await _load_artifact(entry, broker)
    result["page_month"] = entry.month
    slots = [
        (s, c)
        for s in artifact.snapshots
        if start.isoformat() <= s.observed_date <= end.isoformat()
        for c in requested
    ]
    if offset > len(slots):
        raise error(400, "cursor offset out of range")
    next_offset = offset
    for snapshot, code in slots[offset:]:
        row = snapshot.model_dump(exclude={"by_code", "record_count"})
        record = snapshot.by_code.get(code)
        row.update(code=code, record=None if record is None else record.model_dump())
        # Reserve enough room for the longest cursor and response metadata.
        candidate = result["observations"] + [row]
        if (
            len(candidate) > MAX_ROWS
            or len(canonical({**result, "observations": candidate}))
            > MAX_RESPONSE_BYTES - 2048
        ):
            if not result["observations"]:
                raise ValueError("single observation exceeds response size limit")
            break
        result["observations"].append(row)
        next_offset += 1
    if next_offset < len(slots):
        next_position = dict(
            generation=generation, query=query, month=month_index, offset=next_offset
        )
    elif month_index + 1 < len(available):
        next_position = dict(
            generation=generation, query=query, month=month_index + 1, offset=0
        )
    else:
        next_position = None
    result["complete"] = next_position is None
    result["next_cursor"] = _token(next_position) if next_position else None
    if len(canonical(result)) > MAX_RESPONSE_BYTES:
        raise ValueError("response exceeds size limit")
    return result


async def _broker_coverage(broker, entries, requested, months, start, end):
    missing = [month for month in months if month not in entries]
    counts = dict.fromkeys(requested, 0)
    record_model = NikkoCoverageRecord if broker == "smbc_nikko" else SbiCoverageRecord
    snapshot_dates = []
    latest_at = None
    latest_records = {}
    requested_set = set(requested)
    try:
        for month in months:
            if month not in entries:
                continue
            # Share the detailed-history gate only for this monthly allocation.
            # A waiting detail read can run before the next coverage month.
            async with _gate:
                artifact = await _load_artifact(entries[month], broker)
                snapshots = [s for s in artifact.snapshots if start <= s.observed_date <= end]
                for snapshot in snapshots:
                    snapshot_dates.append(snapshot.observed_date)
                    for code in requested_set.intersection(snapshot.by_code):
                        counts[code] += 1
                if snapshots:
                    latest = snapshots[-1]
                    latest_at = latest.observed_at
                    # Replace the latest slot, including omitted codes, with the last observed day.
                    latest_records = {
                        code: record_model.model_validate(latest.by_code[code].model_dump(
                            include=set(record_model.model_fields)
                        )) for code in requested_set.intersection(latest.by_code)
                    }
                    del snapshot, latest
                # Release all full monthly references before admitting the next reader.
                del artifact, snapshots
    except (BotoCoreError, ClientError, RuntimeError, ValueError, OSError) as exc:
        logger.warning("Credit coverage source read failed: broker=%s error=%s", broker, type(exc).__name__)
        return BrokerCoverage(
            broker=broker, status="upstream_unavailable", missing_months=[],
            snapshot_dates=[], latest_observed_at=None, stocks=[],
        )
    return BrokerCoverage(
        broker=broker, status="ok", missing_months=missing,
        snapshot_dates=snapshot_dates, latest_observed_at=latest_at,
        stocks=[CoverageStock(code=code, source_row_count=counts[code],
                              latest_record=latest_records.get(code)) for code in requested],
    )


async def _coverage(query):
    async with _gate:
        raw = await credit_history_storage.read_bytes(f"{PREFIX}/manifest.json", MAX_MANIFEST_BYTES)
        manifest = Manifest.model_validate_json(raw)
        generation = digest(raw)
        pinned = await credit_history_storage.read_bytes(
            f"{PREFIX}/generations/{generation}.json", MAX_MANIFEST_BYTES
        )
        if pinned != raw:
            raise ValueError("generation unavailable")
    months = _months(date.fromisoformat(query.start), date.fromisoformat(query.end))
    requested = sorted(query.codes)
    results = []
    for broker in ("smbc_nikko", "sbi"):
        entries = {e.month: e for e in manifest.entries if e.broker == broker and e.month in months}
        results.append(await _broker_coverage(broker, entries, requested, months, query.start, query.end))
    result = CoverageResult(schema="credit-inventory-coverage-v1", generation=generation,
                            codes=requested, start=query.start, end=query.end, brokers=results)
    body = canonical(result.model_dump())
    if len(body) > MAX_COVERAGE_RESPONSE_BYTES:
        raise ValueError("coverage exceeds response size limit")
    return Response(body, media_type="application/json", headers={"Cache-Control": "private, no-store"})


@router.post(
    "/coverage", response_model=CoverageResult, dependencies=[Depends(require_key)],
    summary="Summarize observed daily inventory coverage for both brokers",
    openapi_extra={"requestBody": {"required": True, "content": {
        "application/json": {"schema": CoverageQuery.model_json_schema()}
    }}},
)
async def coverage(request: Request):
    """Read each selected monthly artifact once, using a single pinned generation.

    Up to 5000 explicit codes and 31 days. An absent record remains null;
    an unread broker has no successful summary. No source collection or live
    executability is attested.
    """
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_COVERAGE_REQUEST_BYTES:
            raise error(413, "coverage request exceeds size limit")
        body.extend(chunk)
    try:
        query = CoverageQuery.model_validate_json(body)
    except ValueError as exc:
        raise error(422, "invalid coverage filters") from exc
    try:
        async with _coverage_gate:
            return await _coverage(query)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "NoSuchKey":
            raise error(503, "requested history generation/source is unavailable") from exc
        raise error(502, "private credit history unavailable") from exc
    except RuntimeError as exc:
        raise error(503, "private credit history storage is not configured") from exc
    except Exception as exc:
        raise error(502, "invalid or unavailable private credit history") from exc


@router.get(
    "/history",
    response_model=HistoryPage,
    dependencies=[Depends(require_key)],
    summary="Extract explicitly requested private daily inventory observations",
)
async def history(
    response: Response,
    broker: Literal["smbc_nikko", "sbi"],
    codes: Annotated[str, Query(max_length=119)],
    start: date,
    end: date,
    cursor: Annotated[str | None, Query(max_length=2048)] = None,
):
    """One monthly object per page, maximum 20 codes, 100 rows and 256 KiB.

    Follow next_cursor until complete; complete describes pagination, never source
    collection completeness. Unobserved dates are absent and missing codes have
    record=null. All times retain their original JST source evidence.
    """
    response.headers["Cache-Control"] = "private, no-store"
    try:
        async with _gate:
            return await _page(broker, codes, start, end, cursor)
    except HTTPException:
        raise
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "NoSuchKey":
            raise error(
                409 if cursor else 503,
                "requested history generation/source is unavailable",
            ) from exc
        raise error(502, "private credit history unavailable") from exc
    except RuntimeError as exc:
        raise error(503, "private credit history storage is not configured") from exc
    except Exception as exc:
        raise error(502, "invalid or unavailable private credit history") from exc
