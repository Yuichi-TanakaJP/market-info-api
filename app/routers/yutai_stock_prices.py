from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app import cache
from app.auth import require_yutai_stock_prices_key

router = APIRouter(
    prefix="/yutai/stock-prices",
    tags=["yutai-stock-prices"],
)

@router.get(
    "/latest",
    deprecated=True,
    dependencies=[Depends(require_yutai_stock_prices_key)],
    responses={410: {"description": "Use /stock-prices/by-code/latest"}},
)
async def get_latest() -> None:
    raise HTTPException(
        status_code=410,
        detail={"error": "endpoint_retired", "replacement": "/stock-prices/by-code/latest"},
        headers={"Cache-Control": cache.PRIVATE_HTTP_CACHE_CONTROL},
    )
