import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.valuation import ValuationResponse
from db.session import get_db
from services.valuation import valuate_one_by_id

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/valuation", tags=["valuation"])


@router.get(
    "",
    response_model=ValuationResponse,
    summary="Valuate a car",
    description="Estimate the fair price of a car using the trained ML model. "
    "Falls back to the brand/model/year median when the model has no coverage.",
)
async def get_valuation(
    car_id: UUID = Query(..., description="Car UUID to valuate"),
    db: AsyncSession = Depends(get_db),
):
    result = await valuate_one_by_id(db, str(car_id))
    if not result:
        raise HTTPException(status_code=404, detail="Car not found")
    return ValuationResponse(
        car_id=result.car_id,
        estimated_price=result.estimated_price,
        estimated_price_low=result.estimated_price_low,
        estimated_price_high=result.estimated_price_high,
        actual_price=result.actual_price,
        deal_score=result.deal_score,
        classification=result.classification,
        confidence=result.confidence,
        confidence_score=result.confidence_score,
        method=result.method,
        model_mape=result.model_mape,
    )
