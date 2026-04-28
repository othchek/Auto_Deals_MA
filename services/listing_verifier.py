"""Verify whether each `is_active` car listing is still live on Avito.

Avito's sold/removed-listing behavior is to redirect the URL to the
category root (e.g. `/fr/maroc/voitures-à_vendre`) instead of returning
a 404. So our liveness check is: after following redirects, does the
final URL still point to the original `.htm` listing? If not, the
listing is gone — mark it inactive (and optionally hard-delete it).
"""
from __future__ import annotations

import asyncio
import logging

import httpx
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from models.car import Car

logger = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)


async def _check_one(client: httpx.AsyncClient, url: str) -> bool | None:
    """Return True if the listing is still live, False if gone, None if unknown.

    Liveness rule: follow redirects, accept only when the final URL still
    ends in `.htm` and contains the listing-id path segment we started with.
    Errors return None so we don't accidentally wipe rows on transient
    network/CDN hiccups.
    """
    try:
        r = await client.get(url, follow_redirects=True)
    except Exception:
        return None

    if r.status_code in (404, 410):
        return False
    if r.status_code >= 500:
        return None  # don't penalize on server errors

    final = str(r.url).rstrip("/")
    if not final.endswith(".htm"):
        return False  # bounced to a non-listing page

    # Sanity: the original listing id (`<digits>.htm`) should still be in
    # the final URL. If not, we landed on a different listing somehow.
    import re
    m = re.search(r"(\d{7,})\.htm$", url)
    if m and m.group(1) not in final:
        return False

    return True


async def verify_active_listings(
    session: AsyncSession,
    *,
    concurrency: int = 8,
    delete_dead: bool = True,
) -> dict:
    """Visit every `is_active=True` car URL; mark or delete the dead ones.

    `delete_dead=True` hard-deletes rows where the URL no longer resolves to
    a live listing — desired when we want the dashboard to be a strictly
    "for sale right now" view.
    """
    stmt = select(Car).where(Car.is_active == True, Car.url.is_not(None))  # noqa: E712
    cars = (await session.execute(stmt)).scalars().all()
    total = len(cars)
    if not total:
        return {"checked": 0, "alive": 0, "dead": 0, "unknown": 0, "deleted": 0}

    sem = asyncio.Semaphore(concurrency)
    results: dict[str, bool | None] = {}

    async with httpx.AsyncClient(
        headers={
            "User-Agent": USER_AGENT,
            "Accept-Language": "fr-FR,fr;q=0.9",
        },
        timeout=20.0,
    ) as client:
        async def task(car: Car) -> None:
            async with sem:
                alive = await _check_one(client, car.url)
                results[str(car.id)] = alive

        await asyncio.gather(*(task(c) for c in cars))

    alive = sum(1 for v in results.values() if v is True)
    dead = sum(1 for v in results.values() if v is False)
    unknown = sum(1 for v in results.values() if v is None)

    dead_ids = [cid for cid, v in results.items() if v is False]
    if dead_ids:
        if delete_dead:
            # Wipe price history first to satisfy the FK.
            from models.car import CarPriceHistory
            await session.execute(
                delete(CarPriceHistory).where(CarPriceHistory.car_id.in_(dead_ids))
            )
            await session.execute(delete(Car).where(Car.id.in_(dead_ids)))
        else:
            await session.execute(
                update(Car).where(Car.id.in_(dead_ids)).values(is_active=False)
            )
        await session.commit()

    logger.info(
        "Listing verifier: checked=%d alive=%d dead=%d unknown=%d delete=%s",
        total, alive, dead, unknown, delete_dead,
    )
    return {
        "checked": total,
        "alive": alive,
        "dead": dead,
        "unknown": unknown,
        "deleted": len(dead_ids) if delete_dead else 0,
    }
