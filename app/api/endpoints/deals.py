import logging

from fastapi import APIRouter, Depends, Query
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.deal import DealResponse
from db.redis import cache_get, cache_set
from db.session import get_db
from models.car import Car, Condition, DealClassification
from services.valuation import find_hot_deals

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/deals", tags=["deals"])


@router.get(
    "/hot",
    response_model=list[DealResponse],
    summary="Hot car deals",
    description=(
        "Returns the most undervalued cars right now, sorted by % savings vs "
        "the ML-predicted fair price. Each result links straight to the original "
        "Avito listing via the `url` field. Cached for 60 seconds."
    ),
)
async def hot_deals(
    city: str | None = Query(default=None, description="Filter by city"),
    brand: str | None = Query(default=None, description="Filter by brand"),
    model: str | None = Query(default=None, description="Filter by model (use with brand)"),
    min_year: int | None = Query(default=None, description="Minimum model year"),
    max_price: float | None = Query(default=None, description="Maximum price (MAD)"),
    min_confidence: float = Query(
        default=0.0, ge=0.0, le=1.0,
        description="Drop deals where the model isn't sure (0.0–1.0).",
    ),
    limit: int = Query(default=30, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    cache_key = f"deals:hot:{city}:{brand}:{model}:{min_year}:{max_price}:{min_confidence}:{limit}"
    cached = await cache_get(cache_key)
    if cached:
        return cached

    cars = await find_hot_deals(
        db,
        city=city,
        brand=brand,
        model=model,
        min_year=min_year,
        max_price=max_price,
        min_confidence=min_confidence,
        limit=limit,
    )

    response: list[dict] = []
    for car in cars:
        item = DealResponse.model_validate(car).model_dump()
        if car.estimated_price and car.price:
            item["savings_mad"] = round(car.estimated_price - car.price, 2)
            item["savings_pct"] = car.deal_score
        response.append(item)

    await cache_set(cache_key, response, ttl=60)
    return response


@router.get(
    "/by_model",
    summary="Listings grouped by car model",
    description=(
        "Returns one row per (brand, model) currently in the active inventory, "
        "ranked so models with the most undervalued listings come first. "
        "Models with no current deals are still included — clicking one shows "
        "all its listings sorted by best deal score, so the user can see what's "
        "available even when nothing is officially flagged as 'undervalued' yet."
    ),
)
async def deals_by_model(
    brand: str | None = Query(default=None, description="Narrow to a single brand"),
    min_deals: int = Query(
        default=0, ge=0,
        description="Min undervalued count to include. Default 0 = show every model.",
    ),
    limit: int = Query(default=200, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
):
    cache_key = f"deals:by_model:{brand}:{min_deals}:{limit}"
    cached = await cache_get(cache_key)
    if cached:
        return cached

    filters = [
        Car.is_active == True,  # noqa: E712
        Car.is_outlier == False,  # noqa: E712
        Car.brand.is_not(None),
        Car.model.is_not(None),
        Car.condition != Condition.DAMAGED,
    ]
    if brand:
        filters.append(Car.brand == brand)

    stmt = (
        select(
            Car.brand,
            Car.model,
            func.count(Car.id).label("total_count"),
            func.sum(
                case((Car.deal_classification == DealClassification.UNDERVALUED, 1), else_=0)
            ).label("deal_count"),
            func.avg(
                case(
                    (Car.deal_classification == DealClassification.UNDERVALUED, Car.deal_score),
                )
            ).label("avg_savings_pct"),
            func.avg(Car.deal_score).label("avg_deal_score_overall"),
            func.percentile_cont(0.5).within_group(Car.price).label("median_price"),
            func.min(Car.year).label("min_year"),
            func.max(Car.year).label("max_year"),
        )
        .where(*filters)
        .group_by(Car.brand, Car.model)
        .order_by(
            func.sum(
                case((Car.deal_classification == DealClassification.UNDERVALUED, 1), else_=0)
            ).desc(),
            func.count(Car.id).desc(),
            Car.brand.asc(),
            Car.model.asc(),
        )
        .limit(limit)
    )
    rows = (await db.execute(stmt)).all()

    response = []
    for r in rows:
        deal_count = int(r.deal_count or 0)
        if deal_count < min_deals:
            continue
        response.append({
            "brand": r.brand,
            "model": r.model,
            "total_count": int(r.total_count or 0),
            "deal_count": deal_count,
            "avg_savings_pct": float(r.avg_savings_pct) if r.avg_savings_pct is not None else None,
            "avg_deal_score_overall": (
                float(r.avg_deal_score_overall) if r.avg_deal_score_overall is not None else None
            ),
            "median_price": float(r.median_price) if r.median_price is not None else None,
            "min_year": int(r.min_year) if r.min_year is not None else None,
            "max_year": int(r.max_year) if r.max_year is not None else None,
        })

    await cache_set(cache_key, response, ttl=60)
    return response
