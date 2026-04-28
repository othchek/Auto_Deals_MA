"""Per-car analytics: outlier detection, age recompute, stale marking.

These run periodically (every 6 hours) to keep computed columns current.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, case, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from models.car import Car, Condition

logger = logging.getLogger(__name__)

IQR_MULTIPLIER = 1.5


async def recompute_age_years(session: AsyncSession) -> int:
    """Refresh `age_years` so the ML model always trains on current depreciation."""
    current_year = datetime.now().year
    stmt = (
        update(Car)
        .where(Car.year.is_not(None))
        .values(age_years=current_year - Car.year)
    )
    res = await session.execute(stmt)
    await session.commit()
    return res.rowcount or 0


async def detect_outliers(session: AsyncSession) -> int:
    """Flag obvious outliers per (brand, model, year-bucket) using IQR on price.

    A bucket needs at least 8 observations to bother — anything sparser is
    too noisy and the IQR is meaningless. We also force-flag damaged-car
    ads (condition='damaged') so they never train the price model.
    """
    # Reset
    await session.execute(update(Car).values(is_outlier=False))

    # Always flag damaged listings — wrecked cars sell at a fraction of book value.
    await session.execute(
        update(Car)
        .where(Car.condition == Condition.DAMAGED)
        .values(is_outlier=True)
    )

    # IQR per (brand, model, year)
    bucket_stmt = (
        select(
            Car.brand,
            Car.model,
            Car.year,
            func.percentile_cont(0.25).within_group(Car.price),
            func.percentile_cont(0.75).within_group(Car.price),
            func.count(Car.id),
        )
        .where(
            Car.price.is_not(None),
            Car.brand.is_not(None),
            Car.model.is_not(None),
            Car.year.is_not(None),
            Car.condition != Condition.DAMAGED,
        )
        .group_by(Car.brand, Car.model, Car.year)
    )
    rows = (await session.execute(bucket_stmt)).all()

    total_flagged = 0
    for brand, model, year, q1, q3, count in rows:
        if not q1 or not q3 or count < 8:
            continue
        iqr = q3 - q1
        lower = max(0, q1 - IQR_MULTIPLIER * iqr)
        upper = q3 + IQR_MULTIPLIER * iqr
        flag = (
            update(Car)
            .where(
                Car.brand == brand,
                Car.model == model,
                Car.year == year,
                Car.price.is_not(None),
                (Car.price < lower) | (Car.price > upper),
            )
            .values(is_outlier=True)
        )
        res = await session.execute(flag)
        total_flagged += res.rowcount or 0

    await session.commit()
    logger.info("Flagged %d outlier cars", total_flagged)
    return total_flagged


async def mark_stale_listings(session: AsyncSession, days: int = 21) -> int:
    """Cars churn faster than houses. 21 days without a re-sighting is stale."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    stmt = (
        update(Car)
        .where(
            and_(
                Car.last_seen_at < cutoff,
                Car.is_active == True,  # noqa: E712
            )
        )
        .values(is_active=False)
    )
    res = await session.execute(stmt)
    await session.commit()
    return res.rowcount or 0


async def coverage_summary(session: AsyncSession) -> dict:
    """How clean is the dataset right now? Used for the dashboard health card."""
    total = (await session.execute(select(func.count(Car.id)))).scalar() or 0
    if not total:
        return {"total": 0}
    counts = await session.execute(
        select(
            func.sum(case((Car.is_active == True, 1), else_=0)),  # noqa: E712
            func.sum(case((Car.year.is_not(None), 1), else_=0)),
            func.sum(case((Car.mileage_km.is_not(None), 1), else_=0)),
            func.sum(case((Car.brand.is_not(None), 1), else_=0)),
            func.sum(case((Car.fuel.is_not(None), 1), else_=0)),
            func.sum(case((Car.transmission.is_not(None), 1), else_=0)),
            func.sum(case((Car.is_outlier == True, 1), else_=0)),  # noqa: E712
        )
    )
    active, with_year, with_mileage, with_brand, with_fuel, with_trans, outliers = counts.one()
    return {
        "total": total,
        "active": int(active or 0),
        "with_year": int(with_year or 0),
        "with_mileage": int(with_mileage or 0),
        "with_brand": int(with_brand or 0),
        "with_fuel": int(with_fuel or 0),
        "with_transmission": int(with_trans or 0),
        "outliers": int(outliers or 0),
    }
