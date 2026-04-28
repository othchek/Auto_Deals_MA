"""Brand/model market aggregates.

Recomputes the BrandModelStat table — used both as a heuristic fallback
when the ML model has no coverage for a (brand, model, year) bucket and
to power dashboard summary cards.
"""
from __future__ import annotations

import logging

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from models.car import BrandModelStat, Car

logger = logging.getLogger(__name__)


async def update_brand_model_stats(session: AsyncSession) -> int:
    """Recompute BrandModelStat from active, non-outlier cars."""
    stmt = (
        select(
            Car.brand,
            Car.model,
            Car.year,
            func.count(Car.id),
            func.percentile_cont(0.50).within_group(Car.price),
            func.percentile_cont(0.25).within_group(Car.price),
            func.percentile_cont(0.75).within_group(Car.price),
            func.percentile_cont(0.50).within_group(Car.mileage_km),
        )
        .where(
            Car.price.is_not(None),
            Car.brand.is_not(None),
            Car.model.is_not(None),
            Car.year.is_not(None),
            Car.is_outlier == False,  # noqa: E712
            Car.is_active == True,  # noqa: E712
        )
        .group_by(Car.brand, Car.model, Car.year)
        .having(func.count(Car.id) >= 3)
    )
    rows = (await session.execute(stmt)).all()

    # Wipe-and-replace is fine here — table is small (typically <5k rows)
    # and only consulted by reads.
    await session.execute(delete(BrandModelStat))

    for brand, model, year, count, p50, p25, p75, p50_mileage in rows:
        session.add(BrandModelStat(
            brand=brand,
            model=model,
            year_bucket=int(year),
            listing_count=int(count),
            median_price=float(p50) if p50 is not None else None,
            p25_price=float(p25) if p25 is not None else None,
            p75_price=float(p75) if p75 is not None else None,
            median_mileage=float(p50_mileage) if p50_mileage is not None else None,
        ))

    await session.commit()
    logger.info("Updated brand_model_stats: %d (brand, model, year) buckets", len(rows))
    return len(rows)
