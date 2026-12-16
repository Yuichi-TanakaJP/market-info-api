"""Authenticated immutable original bytes; no official-site fetching or writes."""

from __future__ import annotations

import asyncio
import re
from datetime import date, datetime, timedelta

from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, HTTPException, Response

from app import dividend_source_storage as storage
from app.dividend_source_wire import parse_object
from app.routers.dividend_sources import require_key
from app.routers.tdnet import get_disclosures_by_date
from app.tdnet_source_original import (
    MAX_RECORD_BYTES,
    PREFIX,
    SourceOriginal,
    canonical_bytes,
    digest,
    parse_record,
    validate_content,
)

router = APIRouter(
    prefix="/private/tdnet/source-originals", tags=["private-source-originals"]
)
_gate = asyncio.Semaphore(1)
_HEADERS = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}


def error(status, detail):
    return HTTPException(status_code=status, detail=detail, headers=dict(_HEADERS))


def selector(code, disclosure_id, sha):
    if (
        not re.fullmatch(r"[0-9A-Z]{4}", code)
        or not re.fullmatch(r"[0-9]{18}", disclosure_id)
        or not re.fullmatch(r"[0-9a-f]{64}", sha)
    ):
        raise error(400, "invalid original selector")


async def _read(code, disclosure_id, sha, content=False):
    selector(code, disclosure_id, sha)
    async with _gate:
        record_validated = False
        try:
            body = await storage.read_bytes(
                f"{PREFIX}/by-code/{code}/documents/{disclosure_id}/{sha}.json",
                MAX_RECORD_BYTES,
            )
            record = parse_record(body, code, disclosure_id, sha)
            record_validated = True
            headers = _HEADERS | {
                "X-Content-SHA256": sha,
                "Content-Disposition": f'attachment; filename="{disclosure_id}-{sha}.json"',
            }
            media = "application/json"
            if content:
                body = await storage.read_bytes(
                    record.raw_key, record.content_limit, available_chunks=True
                )
                validate_content(body, record)
                extension = "zip" if record.source_kind == "xbrl_zip" else "pdf"
                headers |= {
                    "X-Content-SHA256": record.content_sha256,
                    "X-Source-Record-SHA256": sha,
                    "Content-Disposition": f'attachment; filename="{disclosure_id}-{record.content_sha256}.{extension}"',
                }
                media = record.media_type
            return Response(body, media_type=media, headers=headers)
        except ClientError as exc:
            if (
                exc.response.get("Error", {}).get("Code") == "NoSuchKey"
                and not record_validated
            ):
                raise error(404, "original is not saved") from exc
            raise error(503, "saved original unavailable") from exc
        except HTTPException:
            raise
        except Exception as exc:
            raise error(503, "saved original unavailable or invalid") from exc


@router.get(
    "/{security_code}/{disclosure_id}/{record_sha256}",
    dependencies=[Depends(require_key)],
    response_model=SourceOriginal,
    summary="Read exact immutable TDnet original metadata",
)
async def metadata(security_code: str, disclosure_id: str, record_sha256: str):
    """Verify canonical metadata, exact hash and issuer/disclosure binding before return."""
    return await _read(security_code, disclosure_id, record_sha256)


@router.get(
    "/{security_code}/{disclosure_id}/{record_sha256}/content",
    dependencies=[Depends(require_key)],
    response_class=Response,
    summary="Download verified immutable TDnet ZIP or PDF",
)
async def content(security_code: str, disclosure_id: str, record_sha256: str):
    """Authorize via exact pinned metadata, then verify raw SHA, length and magic."""
    return await _read(security_code, disclosure_id, record_sha256, content=True)


@router.get(
    "/{security_code}/{disclosure_id}/references/{official_url_sha256}",
    dependencies=[Depends(require_key)],
    response_model=SourceOriginal,
    summary="Resolve an immutable original by its official URL hash",
)
async def reference(security_code: str, disclosure_id: str, official_url_sha256: str):
    """Resolve only a committed original; no discovery, source fetching or writes.

    A missing reference is pending, not proof that the disclosure has no data.
    The exact metadata bytes are returned with their record digest, which the
    consumer must pin for the existing metadata/content reads.
    """
    selector(security_code, disclosure_id, official_url_sha256)
    async with _gate:
        reference_loaded = False
        try:
            body = await storage.read_bytes(
                f"{PREFIX}/by-code/{security_code}/documents/{disclosure_id}"
                f"/references/{official_url_sha256}.json",
                MAX_RECORD_BYTES,
            )
            reference_loaded = True
            sha = digest(body)
            record = parse_record(body, security_code, disclosure_id, sha)
            if digest(record.official_url.encode("ascii")) != official_url_sha256:
                raise ValueError("reference official URL mismatch")
            pinned = await storage.read_bytes(
                f"{PREFIX}/by-code/{security_code}/documents/{disclosure_id}/{sha}.json",
                MAX_RECORD_BYTES,
            )
            if pinned != body:
                raise ValueError("reference pinned metadata mismatch")
            return Response(
                body,
                media_type="application/json",
                headers=_HEADERS
                | {
                    "X-Content-SHA256": sha,
                    "Content-Disposition": f'attachment; filename="{disclosure_id}-{sha}.json"',
                },
            )
        except ClientError as exc:
            if (
                exc.response.get("Error", {}).get("Code") == "NoSuchKey"
                and not reference_loaded
            ):
                raise error(404, "original reference is not saved") from exc
            raise error(503, "saved original reference unavailable") from exc
        except HTTPException:
            raise
        except Exception as exc:
            raise error(503, "saved original reference unavailable or invalid") from exc


@router.get(
    "/{security_code}/{disclosure_id}/{record_sha256}/financial-observations/{extractor_version}",
    dependencies=[Depends(require_key)],
    response_class=Response,
    summary="Read an immutable source-bound TDnet financial observation batch",
)
async def financial_observations(
    security_code: str, disclosure_id: str, record_sha256: str, extractor_version: str
):
    """Resolve a committed XBRL record and return its exact stored observation batch."""
    selector(security_code, disclosure_id, record_sha256)
    if not re.fullmatch(r"[1-9][0-9]{0,8}", extractor_version):
        raise error(400, "invalid financial extractor version")
    async with _gate:
        try:
            raw_record = await storage.read_bytes(
                f"{PREFIX}/by-code/{security_code}/documents/{disclosure_id}/{record_sha256}.json",
                MAX_RECORD_BYTES,
            )
            record = parse_record(
                raw_record, security_code, disclosure_id, record_sha256
            )
            if record.source_kind != "xbrl_zip":
                raise error(400, "financial observations require an XBRL record")
            key = (
                f"tdnet/financial-observations/v1/{security_code}/{disclosure_id}/"
                f"{record.content_sha256}/{extractor_version}.json"
            )
            body = await storage.read_bytes(key, 1024 * 1024)
            batch = parse_object(body, 1024 * 1024)
            expected = {
                "schema_version": "tdnet-financial-observation-batch-v1",
                "security_code": security_code,
                "disclosure_id": disclosure_id,
                "record_sha256": record_sha256,
                "content_sha256": record.content_sha256,
                "extractor_version": extractor_version,
                "official_url": record.official_url,
                "publication_time_basis": "caller_supplied",
            }
            if any(batch.get(field) != value for field, value in expected.items()):
                raise ValueError("financial observation source binding mismatch")
            stamp = datetime.fromisoformat(batch["published_at"])
            if (
                stamp.utcoffset() != timedelta(hours=9)
                or stamp.date().isoformat() != record.disclosure_date
                or not batch.get("member")
                or not isinstance(batch["member"], str)
                or not isinstance(batch.get("observations"), list)
                or not isinstance(batch.get("issues"), list)
                or batch.get("dividend_status")
                not in {"parsed", "no_supported_facts", "source_rejected"}
                or canonical_bytes(batch) != body
            ):
                raise ValueError("invalid financial observation batch envelope")
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "NoSuchKey":
                raise error(404, "financial observations are not saved") from exc
            raise error(503, "financial observation storage unavailable") from exc
        except HTTPException:
            raise
        except Exception as exc:
            raise error(
                503, "saved financial observations unavailable or invalid"
            ) from exc
    return Response(
        body,
        media_type="application/json",
        headers=_HEADERS
        | {
            "X-Content-SHA256": digest(body),
            "X-Source-Record-SHA256": record_sha256,
        },
    )


@router.get(
    "/financial-lineage/{security_code}/{notice_id}/{sha256}",
    dependencies=[Depends(require_key)],
    response_class=Response,
)
async def financial_lineage(security_code: str, notice_id: str, sha256: str):
    """Read one pinned, reviewed relationship from private storage."""
    selector(security_code, notice_id, sha256)
    async with _gate:
        try:
            body = await storage.read_bytes(
                f"tdnet/financial-lineage/v1/{security_code}/{notice_id}/{sha256}.json",
                8192,
            )
            packet = parse_object(body, 8192)
            if (
                digest(body) != sha256
                or canonical_bytes(packet) != body
                or packet.get("schema_version") != "tdnet-financial-lineage-v1"
                or packet.get("security_code") != security_code
                or packet.get("notice_id") != notice_id
            ):
                raise ValueError("financial lineage binding mismatch")
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "NoSuchKey":
                raise error(404, "financial lineage is not saved") from exc
            raise error(503, "financial lineage storage unavailable") from exc
        except Exception as exc:
            raise error(503, "financial lineage unavailable or invalid") from exc
    return Response(
        body,
        media_type="application/json",
        headers=_HEADERS | {"X-Content-SHA256": sha256},
    )


@router.get(
    "/financial-reviewed-days/{day}",
    dependencies=[Depends(require_key)],
    response_class=Response,
)
async def financial_reviewed_day(day: date):
    """Return the immutable private delivery for one review day."""
    day_key = day.isoformat()
    async with _gate:
        try:
            body = await storage.read_bytes(
                f"tdnet/financial-lineage/v1/reviewed-days/{day_key}.json",
                256 * 1024,
            )
            packet = parse_object(body, 256 * 1024)
            if (
                packet.get("schema_version") != "tdnet-financial-reviewed-day-v1"
                or packet.get("date") != day_key
                or not re.fullmatch(
                    r"[0-9a-f]{64}", str(packet.get("inventory_sha256", ""))
                )
                or not isinstance(packet.get("entries"), list)
                or len(packet["entries"]) > 500
                or canonical_bytes(packet) != body
            ):
                raise ValueError("reviewed day binding mismatch")
            current_inventory = await get_disclosures_by_date(day_key, Response())
            if (
                current_inventory.get("target_date") != day_key
                or digest(canonical_bytes(current_inventory)) != packet["inventory_sha256"]
            ):
                raise error(409, "reviewed day inventory has changed")
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "NoSuchKey":
                raise error(404, "financial reviewed day is not saved") from exc
            raise error(503, "financial reviewed day storage unavailable") from exc
        except HTTPException:
            raise
        except Exception as exc:
            raise error(503, "financial reviewed day unavailable or invalid") from exc
    return Response(
        body,
        media_type="application/json",
        headers=_HEADERS | {"X-Content-SHA256": digest(body)},
    )
