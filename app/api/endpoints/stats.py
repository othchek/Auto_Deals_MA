import logging

from fastapi import APIRouter, Depends, Query
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.stats import BrandStat, CityStat, MarketSummary
from db.redis import cache_get, cache_set
from db.session import get_db
from models.car import Car, DealClassification
from services.price_model import get_model_metadata

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/stats", tags=["stats"])


@router.get(
    "/summary",
    response_model=MarketSummary,
    summary="Market summary",
    description="Top-line numbers for the dashboard hero cards.",
)
async def market_summary(db: AsyncSession = Depends(get_db)):
    cached = await cache_get("stats:summary")
    if cached:
        return cached

    counts = await db.execute(
        select(
            func.count(Car.id),
            func.sum(case((Car.deal_classification == DealClassification.UNDERVALUED, 1), else_=0)),
            func.sum(case((Car.deal_classification == DealClassification.FAIR, 1), else_=0)),
            func.sum(case((Car.deal_classification == DealClassification.OVERPRICED, 1), else_=0)),
            func.percentile_cont(0.5).within_group(Car.price),
            func.percentile_cont(0.5).within_group(Car.year),
            func.percentile_cont(0.5).within_group(Car.mileage_km),
        ).where(Car.is_active == True)  # noqa: E712
    )
    total, under, fair, over, p50_price, p50_year, p50_mileage = counts.one()

    meta = get_model_metadata()
    summary = MarketSummary(
        total_active=int(total or 0),
        total_undervalued=int(under or 0),
        total_fair=int(fair or 0),
        total_overpriced=int(over or 0),
        median_price=float(p50_price) if p50_price is not None else None,
        median_year=int(p50_year) if p50_year is not None else None,
        median_mileage_km=int(p50_mileage) if p50_mileage is not None else None,
        model_trained_rows=meta.trained_rows if meta else None,
        model_mape=round(meta.cv_mape, 2) if meta else None,
    )
    await cache_set("stats:summary", summary.model_dump(), ttl=120)
    return summary


@router.get(
    "/brands",
    response_model=list[BrandStat],
    summary="Stats by brand",
)
async def brand_stats(
    limit: int = Query(default=25, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    stmt = (
        select(
            Car.brand,
            func.count(Car.id),
            func.avg(Car.deal_score),
            func.percentile_cont(0.5).within_group(Car.price),
            func.sum(case((Car.deal_classification == DealClassification.UNDERVALUED, 1), else_=0)),
        )
        .where(
            Car.is_active == True,  # noqa: E712
            Car.brand.is_not(None),
        )
        .group_by(Car.brand)
        .order_by(func.count(Car.id).desc())
        .limit(limit)
    )
    rows = (await db.execute(stmt)).all()
    return [
        BrandStat(
            brand=brand,
            listing_count=int(cnt),
            avg_deal_score=float(avg_ds) if avg_ds is not None else None,
            median_price=float(p50) if p50 is not None else None,
            undervalued_count=int(under or 0),
        )
        for brand, cnt, avg_ds, p50, under in rows
    ]


@router.get(
    "/cities",
    response_model=list[CityStat],
    summary="Stats by city",
)
async def city_stats(
    limit: int = Query(default=25, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    stmt = (
        select(
            Car.city,
            func.count(Car.id),
            func.avg(Car.deal_score),
            func.percentile_cont(0.5).within_group(Car.price),
            func.sum(case((Car.deal_classification == DealClassification.UNDERVALUED, 1), else_=0)),
        )
        .where(
            Car.is_active == True,  # noqa: E712
            Car.city.is_not(None),
        )
        .group_by(Car.city)
        .order_by(func.count(Car.id).desc())
        .limit(limit)
    )
    rows = (await db.execute(stmt)).all()
    return [
        CityStat(
            city=city,
            listing_count=int(cnt),
            avg_deal_score=float(avg_ds) if avg_ds is not None else None,
            median_price=float(p50) if p50 is not None else None,
            undervalued_count=int(under or 0),
        )
        for city, cnt, avg_ds, p50, under in rows
    ]
