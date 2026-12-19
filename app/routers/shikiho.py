"""Owner-scoped lookup of one saved Shikiho observation."""

import asyncio
import hashlib
import json
import logging
from datetime import date
from hmac import compare_digest
from time import monotonic
from typing import Annotated, Literal
from uuid import UUID, uuid4

from botocore.exceptions import ClientError, ConnectTimeoutError, ReadTimeoutError
from fastapi import APIRouter, Header, HTTPException, Path, Request, Response, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from urllib3.exceptions import ReadTimeoutError as StreamReadTimeoutError

from app import config
from app.dividend_source_storage import (
    PrivateObjectInvalid,
    PrivateReadBudgetExceeded,
    ShikihoConfigurationError,
    ShikihoReadBusy,
    read_shikiho_bytes,
)

from app.shikiho_summary import (
    MAX_MANIFEST_BYTES, MAX_RELEASE_BYTES, Manifest, Release, SummaryPage, SummaryQuery, make_page, unique_json,
)

router = APIRouter(prefix="/private/shikiho", tags=["private-shikiho"])
_bearer = HTTPBearer(auto_error=False)
_CODE = r"^[0-9][0-9A-Z]{3}$"
logger = logging.getLogger("uvicorn.error")


def _request_id(value: str | None) -> str:
    if value and len(value) == 36:
        try:
            parsed = UUID(value)
            if parsed.version == 4 and str(parsed) == value:
                return value
        except ValueError:
            pass
    return str(uuid4())


def _diagnostic(request_id: str, started: float, *, status: int | None, reason: str, stage: str):
    logger.log(
        logging.INFO if status == 200 else logging.WARNING,
        "%s", json.dumps({
            "event": "shikiho_read", "request_id": request_id, "http_status": status,
            "reason": reason, "stage": stage, "elapsed_ms": round((monotonic() - started) * 1000),
        }),
    )


def _failure(
    request_id: str, started: float, status: int, reason: str, stage: str,
    detail: str = "saved Shikiho observation unavailable",
) -> HTTPException:
    _diagnostic(request_id, started, status=status, reason=reason, stage=stage)
    headers = {"X-Request-ID": request_id, "X-Shikiho-Error": reason}
    if reason == "busy":
        headers["Retry-After"] = "60"
    if status == 401:
        headers["WWW-Authenticate"] = "Bearer"
    return HTTPException(status, detail, headers=headers)


def _authorize(credentials, request_id: str, started: float) -> None:
    if not config.SHIKIHO_API_KEY:
        raise _failure(
            request_id, started, 503, "configuration", "authentication",
            "private Shikiho authentication is not configured",
        )
    if credentials is None or not compare_digest(
        credentials.credentials.encode(), config.SHIKIHO_API_KEY.encode()
    ):
        raise _failure(
            request_id, started, 401, "authentication", "authentication",
            "invalid or missing bearer token",
        )


async def _read(key: str, limit: int, request_id: str, started: float, *, missing_allowed: bool = True) -> bytes:
    try:
        return await read_shikiho_bytes(key, limit)
    except asyncio.CancelledError:
        _diagnostic(request_id, started, status=None, reason="cancelled", stage="storage")
        raise
    except ShikihoReadBusy:
        raise _failure(request_id, started, 503, "busy", "storage") from None
    except ShikihoConfigurationError:
        raise _failure(request_id, started, 503, "configuration", "storage") from None
    except (ConnectTimeoutError, ReadTimeoutError, StreamReadTimeoutError, PrivateReadBudgetExceeded):
        raise _failure(request_id, started, 503, "timeout", "storage") from None
    except PrivateObjectInvalid:
        raise _failure(request_id, started, 503, "invalid_data", "storage") from None
    except ClientError as exc:
        error_code = exc.response.get("Error", {}).get("Code")
        if error_code == "NoSuchKey" and missing_allowed:
            raise _failure(
                request_id, started, 404, "not_found", "storage", "no saved Shikiho observation",
            ) from None
        if error_code == "NoSuchKey":
            raise _failure(request_id, started, 503, "invalid_data", "storage") from None
        if error_code in {
            "AccessDenied", "InvalidAccessKeyId", "SignatureDoesNotMatch",
            "InvalidToken", "ExpiredToken", "NoSuchBucket",
        }:
            raise _failure(request_id, started, 503, "configuration", "storage") from None
        if (
            error_code in {"SlowDown", "Throttling", "ThrottlingException", "TooManyRequests"}
            or exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") == 429
        ):
            raise _failure(request_id, started, 503, "busy", "storage") from None
        raise _failure(request_id, started, 503, "unavailable", "storage") from None
    except Exception:
        raise _failure(request_id, started, 503, "unavailable", "storage") from None


class ShikihoRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1]
    code: str = Field(pattern=_CODE)
    source: Literal["sbi-shikiho"]
    edition_date: date
    observed_at: AwareDatetime
    company_name: str
    sections: dict[str, str] = Field(min_length=1)


@router.get(
    "/{code}", response_model=ShikihoRecord, summary="保存済みの四季報を1銘柄取得"
)
async def get_shikiho(
    code: Annotated[str, Path(pattern=_CODE)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Security(_bearer)],
    response: Response,
    incoming_id: Annotated[str | None, Header(alias="X-Request-ID")] = None,
) -> ShikihoRecord:
    request_id = _request_id(incoming_id)
    started = monotonic()
    _authorize(credentials, request_id, started)
    body = await _read(f"shikiho/by-code/{code}/latest.json", 128 * 1024, request_id, started)
    try:
        record = ShikihoRecord.model_validate_json(body)
        if record.code != code:
            raise ValueError("stored code does not match")
    except (ValueError, RecursionError):
        raise _failure(request_id, started, 503, "invalid_data", "validation") from None
    response.headers["X-Request-ID"] = request_id
    _diagnostic(request_id, started, status=200, reason="ok", stage="validation")
    return record


@router.post(
    "/summary/query", response_model=SummaryPage, summary="保存済み四季報数値の版指定検索",
    openapi_extra={"requestBody": {"required": True, "content": {
        "application/json": {"schema": SummaryQuery.model_json_schema()},
    }}},
)
async def query_shikiho_summary(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Security(_bearer)],
    incoming_id: Annotated[str | None, Header(alias="X-Request-ID")] = None,
) -> Response:
    request_id = _request_id(incoming_id)
    started = monotonic()
    _authorize(credentials, request_id, started)
    payload = bytearray()
    try:
        async for chunk in request.stream():
            if len(payload) + len(chunk) > 16 * 1024:
                raise ValueError("query exceeds byte budget")
            payload.extend(chunk)
        query = SummaryQuery.model_validate_json(unique_json(bytes(payload)))
    except (ValueError, RecursionError):
        raise _failure(request_id, started, 422, "invalid_input", "validation", "invalid summary query") from None
    prefix = f"shikiho/summary/{query.edition_date}"
    release_id = query.release_id
    if release_id is None:
        raw_manifest = await _read(f"{prefix}/manifest.json", MAX_MANIFEST_BYTES, request_id, started)
        try:
            manifest = Manifest.model_validate_json(unique_json(raw_manifest))
            if manifest.edition_date.isoformat() != query.edition_date:
                raise ValueError("manifest edition mismatch")
        except (ValueError, RecursionError):
            raise _failure(request_id, started, 503, "invalid_data", "validation") from None
        release_id = manifest.release_id
    if query.query_fingerprint is not None and query.query_fingerprint != query.fingerprint(release_id):
        raise _failure(request_id, started, 422, "invalid_input", "validation", "query fingerprint mismatch")
    body = await _read(
        f"{prefix}/releases/{release_id}.json", MAX_RELEASE_BYTES, request_id, started, missing_allowed=query.release_id is not None,
    )
    try:
        if hashlib.sha256(body).hexdigest() != release_id:
            raise ValueError("release hash mismatch")
        release = Release.model_validate_json(unique_json(body))
        if release.edition_date.isoformat() != query.edition_date:
            raise ValueError("release edition mismatch")
        result = make_page(query, release_id, release)
    except (ValueError, RecursionError):
        raise _failure(request_id, started, 503, "invalid_data", "validation") from None
    _diagnostic(request_id, started, status=200, reason="ok", stage="validation")
    return Response(result, media_type="application/json", headers={"X-Request-ID": request_id})
