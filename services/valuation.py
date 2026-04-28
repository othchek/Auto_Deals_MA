"""Per-car valuation: ML primary, brand-model heuristic fallback.

The output is denormalized onto the Car row (estimated_price, deal_score,
deal_classification, ...) so the dashboard's Hot Deals query is one fast
indexed sort, not a per-row recompute.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from models.car import BrandModelStat, Car, Condition, DealClassification
from services.price_model import predict_price

logger = logging.getLogger(__name__)

# Cars depreciate predictably so we can use slightly tighter bands than
# real estate. Thresholds in price-ratio space (actual / estimated):
#  ratio ≤ 0.80 → undervalued (≥20% below model estimate)
#  ratio ≥ 1.25 → overpriced
UNDERVALUED_THRESHOLD = 0.80
OVERPRICED_THRESHOLD = 1.25


@dataclass
class ValuationResult:
    car_id: str
    estimated_price: float | None
    estimated_price_low: float | None
    estimated_price_high: float | None
    actual_price: float | None
    deal_score: float | None       # % savings vs estimate (positive = better deal)
    classification: str
    confidence: str
    confidence_score: float | None
    method: str                    # "ml" | "heuristic" | "skipped"
    model_mape: float | None


def _classify(actual: float | None, estimated: float | None) -> tuple[float | None, str]:
    if not actual or not estimated or estimated <= 0:
        return None, DealClassification.UNKNOWN.value
    ratio = actual / estimated
    deal_score = round((1.0 - ratio) * 100, 2)  # +20 = 20% below estimate
    if ratio <= UNDERVALUED_THRESHOLD:
        return deal_score, DealClassification.UNDERVALUED.value
    if ratio >= OVERPRICED_THRESHOLD:
        return deal_score, DealClassification.OVERPRICED.value
    return deal_score, DealClassification.FAIR.value


async def _heuristic_estimate(session: AsyncSession, car: Car) -> float | None:
    """Fallback when ML model isn't available: median price for the
    (brand, model, year) bucket from BrandModelStat."""
    if not car.brand or not car.model or not car.year:
        return None
    stmt = select(BrandModelStat).where(
        BrandModelStat.brand == car.brand,
        BrandModelStat.model == car.model,
        BrandModelStat.year_bucket == car.year,
    )
    stat = (await session.execute(stmt)).scalar_one_or_none()
    if not stat or not stat.median_price or stat.listing_count < 4:
        return None
    return float(stat.median_price)


async def _valuate_one(session: AsyncSession, car: Car) -> ValuationResult:
    if not car.price or car.condition == Condition.DAMAGED:
        return ValuationResult(
            car_id=str(car.id),
            estimated_price=None,
            estimated_price_low=None,
            estimated_price_high=None,
            actual_price=car.price,
            deal_score=None,
            classification=DealClassification.UNKNOWN.value,
            confidence="low",
            confidence_score=None,
            method="skipped",
            model_mape=None,
        )

    prediction = predict_price(
        year=car.year,
        mileage_km=car.mileage_km,
        brand=car.brand,
        model=car.model,
        fuel=car.fuel.value if car.fuel else None,
        transmission=car.transmission.value if car.transmission else None,
        body_type=car.body_type.value if car.body_type else None,
        city=car.city,
        condition=car.condition.value if car.condition else None,
        doors=car.doors,
        power_hp=car.power_hp,
        age_years=car.age_years,
    )

    if prediction is not None:
        deal_score, classification = _classify(car.price, prediction.estimated_price)
        return ValuationResult(
            car_id=str(car.id),
            estimated_price=round(prediction.estimated_price, 2),
            estimated_price_low=round(prediction.low, 2),
            estimated_price_high=round(prediction.high, 2),
            actual_price=car.price,
            deal_score=deal_score,
            classification=classification,
            confidence=prediction.confidence_label,
            confidence_score=round(prediction.confidence, 3),
            method="ml",
            model_mape=round(prediction.mape, 2),
        )

    # Fallback
    estimated = await _heuristic_estimate(session, car)
    if estimated is None:
        return ValuationResult(
            car_id=str(car.id),
            estimated_price=None,
            estimated_price_low=None,
            estimated_price_high=None,
            actual_price=car.price,
            deal_score=None,
            classification=DealClassification.UNKNOWN.value,
            confidence="low",
            confidence_score=None,
            method="heuristic",
            model_mape=None,
        )
    deal_score, classification = _classify(car.price, estimated)
    return ValuationResult(
        car_id=str(car.id),
        estimated_price=round(estimated, 2),
        estimated_price_low=None,
        estimated_price_high=None,
        actual_price=car.price,
        deal_score=deal_score,
        classification=classification,
        confidence="medium",
        confidence_score=0.5,
        method="heuristic",
        model_mape=None,
    )


async def revaluate_all(session: AsyncSession, batch_size: int = 500) -> dict:
    """Recompute valuation for every active car. Writes results back onto the
    Car row so the dashboard can query directly without round-tripping the
    ML pipeline per request.
    """
    stats = {"valuated": 0, "ml": 0, "heuristic": 0, "skipped": 0,
             "undervalued": 0, "fair": 0, "overpriced": 0}

    offset = 0
    while True:
        stmt = (
            select(Car)
            .where(Car.is_active == True, Car.is_outlier == False)  # noqa: E712
            .order_by(Car.id)
            .offset(offset)
            .limit(batch_size)
        )
        cars = (await session.execute(stmt)).scalars().all()
        if not cars:
            break

        now = datetime.now(timezone.utc)
        for car in cars:
            result = await _valuate_one(session, car)

            await session.execute(
                update(Car)
                .where(Car.id == car.id)
                .values(
                    estimated_price=result.estimated_price,
                    estimated_price_low=result.estimated_price_low,
                    estimated_price_high=result.estimated_price_high,
                    deal_score=result.deal_score,
                    deal_classification=DealClassification(result.classification),
                    valuation_confidence=result.confidence_score,
                    valuation_method=result.method,
                    valuation_updated_at=now,
                )
            )

            stats["valuated"] += 1
            stats[result.method] = stats.get(result.method, 0) + 1
            if result.classification in ("undervalued", "fair", "overpriced"):
                stats[result.classification] += 1

        await session.commit()
        offset += batch_size

    logger.info("Revaluated cars: %s", stats)
    return stats


async def find_hot_deals(
    session: AsyncSession,
    *,
    city: str | None = None,
    brand: str | None = None,
    model: str | None = None,
    min_year: int | None = None,
    max_price: float | None = None,
    min_confidence: float = 0.4,
    limit: int = 30,
) -> list[Car]:
    """Top hot deals — undervalued cars, sorted by deal_score (most savings first)."""
    filters = [
        Car.is_active == True,  # noqa: E712
        Car.is_outlier == False,  # noqa: E712
        Car.deal_classification == DealClassification.UNDERVALUED,
        Car.deal_score.is_not(None),
        Car.condition != Condition.DAMAGED,
        # A "deal" with no recognized brand/model is almost always a junk
        # title (location-only, vague descriptions). The model can still
        # produce a number from year+mileage, but it's noise — we'd be
        # surfacing the model's worst extrapolations as our top deals.
        Car.brand.is_not(None),
        Car.model.is_not(None),
    ]
    if city:
        filters.append(Car.city == city)
    if brand:
        filters.append(Car.brand == brand)
    if model:
        filters.append(Car.model == model)
    if min_year:
        filters.append(Car.year >= min_year)
    if max_price is not None:
        filters.append(Car.price <= max_price)
    if min_confidence is not None:
        filters.append(Car.valuation_confidence >= min_confidence)

    stmt = (
        select(Car)
        .where(*filters)
        .order_by(Car.deal_score.desc())
        .limit(limit)
    )
    return list((await session.execute(stmt)).scalars().all())


async def valuate_one_by_id(session: AsyncSession, car_id: str) -> ValuationResult | None:
    car = (await session.execute(select(Car).where(Car.id == car_id))).scalar_one_or_none()
    if not car:
        return None
    return await _valuate_one(session, car)
