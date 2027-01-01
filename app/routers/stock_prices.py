"""Read the owner's unified Japanese stock-price snapshots."""

from datetime import date
from hashlib import sha256
from hmac import compare_digest
from typing import Annotated, Literal

from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import AwareDatetime, BaseModel, Field, field_validator, model_validator

from app import config, private_r2

ROUTE_PREFIX = "/stock-prices"
router = APIRouter(prefix=ROUTE_PREFIX, tags=["private-stock-prices"])
_bearer = HTTPBearer(auto_error=False)
_CODE = r"^[0-9][0-9A-Z]{3,4}$"
_ISO_DAY = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"
_MAX_RECORDS = 10_000


async def require_key(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Security(_bearer)],
) -> None:
    expected = config.STOCK_PRICES_API_KEY
    if not expected:
        raise HTTPException(503, "stock price authentication is not configured")
    if credentials is None or not compare_digest(
        credentials.credentials.encode(), expected.encode()
    ):
        raise HTTPException(401, "invalid or missing bearer token", {"WWW-Authenticate": "Bearer"})


class StockPrice(BaseModel):
    code: str = Field(pattern=_CODE)
    price_jpy: float = Field(strict=True, gt=0, allow_inf_nan=False)


class StockPrices(BaseModel):
    schema_version: Literal[1]
    trading_date: str = Field(pattern=_ISO_DAY)
    revision: int = Field(strict=True, ge=1)
    records: list[StockPrice] = Field(min_length=1, max_length=_MAX_RECORDS)

    @field_validator("schema_version", mode="before")
    @classmethod
    def validate_version(cls, value):
        if type(value) is not int:
            raise ValueError("an integer schema version is required")
        return value

    @field_validator("trading_date")
    @classmethod
    def validate_date(cls, value: str) -> str:
        return date.fromisoformat(value).isoformat()

    @field_validator("records")
    @classmethod
    def validate_codes(cls, records: list[StockPrice]) -> list[StockPrice]:
        if len({record.code for record in records}) != len(records):
            raise ValueError("duplicate stock code")
        return records


_RESPONSES = {
    401: {"description": "専用 Bearer token がない、または一致しない"},
    404: {"description": "指定のスナップショットが未保存"},
    502: {"description": "Private R2 の読取り失敗、または保存データが不正"},
    503: {"description": "認証または Private R2 が未設定"},
}
CodeQuery = Annotated[str | None, Query(pattern=_CODE, description="銘柄コードで絞り込む")]


async def _read_snapshot(key: str, code: str | None, expected_date: str | None = None) -> dict:
    try:
        snapshot = StockPrices.model_validate(await private_r2.fetch_stock_prices_json(key))
        if expected_date is not None and snapshot.trading_date != expected_date:
            raise ValueError("private snapshot date mismatch")
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "NoSuchKey":
            raise HTTPException(404, "stock price snapshot not found") from None
        raise HTTPException(502, "private stock prices unavailable") from None
    except private_r2.StockPriceStorageNotConfigured:
        raise HTTPException(503, "private stock price storage is not configured") from None
    except Exception:
        raise HTTPException(502, "private stock prices unavailable or invalid") from None

    result = snapshot.model_dump()
    if code is not None:
        result["records"] = [record for record in result["records"] if record["code"] == code]
    return result


class StockPricesResponse(StockPrices):
    # A code lookup can match no record in an otherwise valid snapshot.
    records: list[StockPrice] = Field(max_length=_MAX_RECORDS)


@router.get(
    "/latest",
    response_model=StockPricesResponse,
    summary="統合株価の最新スナップショットを取得",
    dependencies=[Depends(require_key)],
    responses=_RESPONSES,
)
async def latest(code: CodeQuery = None) -> dict:
    """Private R2 の最新の検証済み取引日・版を返す。"""
    return await _read_snapshot("stock-prices/latest.json", code)


@router.get(
    "/{trading_date}",
    response_model=StockPricesResponse,
    summary="指定取引日の統合株価を取得",
    dependencies=[Depends(require_key)],
    responses={**_RESPONSES, 422: {"description": "日付または銘柄コードの形式が不正"}},
)
async def daily(trading_date: Annotated[str, Path(pattern=_ISO_DAY)], code: CodeQuery = None) -> dict:
    """日付別スナップショットの現行版を返す。最新データへのフォールバックはしない。"""
    try:
        requested_date = date.fromisoformat(trading_date).isoformat()
    except ValueError:
        raise HTTPException(422, "invalid trading date") from None
    return await _read_snapshot(f"stock-prices/daily/{requested_date}.json", code, requested_date)


class LatestPriceByCode(StockPrice):
    price_jpy: float | None = Field(default=None, strict=True, gt=0, allow_inf_nan=False)
    trading_date: str | None = Field(default=None, pattern=_ISO_DAY)
    price_status: Literal["available", "not_verified"]
    source: str | None = Field(default=None, max_length=2048)

    @model_validator(mode="after")
    def check_price_and_date(self):
        if self.price_status == "available":
            if self.price_jpy is None or self.trading_date is None:
                raise ValueError("available quote needs price and trading date")
            if date.fromisoformat(self.trading_date).isoformat() != self.trading_date:
                raise ValueError("invalid trading date")
        elif self.price_jpy is not None or self.trading_date is not None:
            raise ValueError("unverified quote must omit price and date")
        return self


class LatestPricesByCode(BaseModel):
    schema_version: Literal[1]
    generated_at: AwareDatetime
    record_count: int = Field(strict=True, ge=1, le=_MAX_RECORDS)
    records: list[LatestPriceByCode] = Field(min_length=1, max_length=_MAX_RECORDS)

    @model_validator(mode="after")
    def check_records(self):
        if len(self.records) != self.record_count or len({r.code for r in self.records}) != self.record_count:
            raise ValueError("stock price count or unique-code validation failed")
        return self


class LatestPricesByCodeResponse(BaseModel):
    schema_version: Literal[1] = 1
    generated_at: AwareDatetime
    snapshot_sha256: str
    record_count: int
    records: list[LatestPriceByCode]


@router.get("/by-code/latest", response_model=LatestPricesByCodeResponse, dependencies=[Depends(require_key)])
async def latest_by_code(
    code: Annotated[str | None, Query(pattern=_CODE)] = None,
) -> LatestPricesByCodeResponse:
    """Read the newest verified quote per code from the unified price namespace."""
    try:
        raw = await private_r2.fetch_stock_prices_json("stock-prices/by-code/latest.json")
        snapshot = LatestPricesByCode.model_validate(raw)
        records = snapshot.records if code is None else [row for row in snapshot.records if row.code == code]
        return LatestPricesByCodeResponse(
            generated_at=snapshot.generated_at,
            snapshot_sha256=sha256(snapshot.model_dump_json().encode()).hexdigest(),
            record_count=len(records),
            records=records,
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "NoSuchKey":
            raise HTTPException(404, "stock price snapshot not found") from None
        raise HTTPException(502, "private stock prices unavailable") from None
    except private_r2.StockPriceStorageNotConfigured:
        raise HTTPException(503, "private stock price storage is not configured") from None
    except Exception:
        raise HTTPException(502, "private stock prices unavailable or invalid") from None
