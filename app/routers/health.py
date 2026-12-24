from __future__ import annotations

from fastapi import APIRouter, Request
from app.runtime_measurement import emit_runtime_measurement
from pydantic import BaseModel

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    status: str


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="ヘルスチェック",
)
async def health(request: Request) -> HealthResponse:
    """API プロセスが起動しているかを確認する。R2 の疎通は検証しない。"""
    if request.headers.get("x-health-center-runtime-probe") == "1":
        emit_runtime_measurement()
    return HealthResponse(status="ok")
