"""Owner-scoped lookup of one saved Shikiho observation."""

from datetime import date
from hmac import compare_digest
from typing import Annotated, Literal

from botocore.exceptions import ClientError
from fastapi import APIRouter, HTTPException, Path, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app import config
from app.dividend_source_storage import read_shikiho_bytes

router = APIRouter(prefix="/private/shikiho", tags=["private-shikiho"])
_bearer = HTTPBearer(auto_error=False)
_CODE = r"^[0-9][0-9A-Z]{3}$"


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
) -> ShikihoRecord:
    if not config.SHIKIHO_API_KEY:
        raise HTTPException(503, "private Shikiho authentication is not configured")
    if credentials is None or not compare_digest(
        credentials.credentials.encode(), config.SHIKIHO_API_KEY.encode()
    ):
        raise HTTPException(
            401, "invalid or missing bearer token", {"WWW-Authenticate": "Bearer"}
        )
    try:
        body = await read_shikiho_bytes(
            f"shikiho/by-code/{code}/latest.json", 128 * 1024
        )
        record = ShikihoRecord.model_validate_json(body)
        if record.code != code:
            raise ValueError("stored code does not match")
        return record
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "NoSuchKey":
            raise HTTPException(404, "no saved Shikiho observation") from None
        raise HTTPException(503, "saved Shikiho observation unavailable") from None
    except Exception:
        raise HTTPException(503, "saved Shikiho observation unavailable") from None
