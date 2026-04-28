"""Celery tasks: scrape Avito → ingest → analytics → train → revaluate."""
from __future__ import annotations

import asyncio
import logging

from workers.celery_app import celery_app

logger = logging.getLogger(__name__)


def _run_async(coro):
    """Run a coroutine in a fresh event loop, then dispose the SQLAlchemy
    engine on that loop before closing it.

    Without the dispose step, the next Celery task in the same worker
    process inherits an engine whose connection pool is bound to a
    now-closed loop, and asyncpg raises "Future attached to a different
    loop" on the very first query."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        try:
            from db.session import engine
            loop.run_until_complete(engine.dispose())
        except Exception:
            pass
        loop.close()


async def _scrape_avito(max_pages: int | None = None, crawl_all: bool = False):
    from db.session import async_session_factory
    from scraper.spiders.avito_cars import AvitoCarsScraper
    from services.ingestion import ingest_listings

    totals = {
        "created": 0, "updated": 0, "price_changed": 0,
        "duplicates_skipped": 0, "skipped_rentals": 0,
        "skipped_no_price": 0, "errors": 0, "flushes": 0,
    }

    async def flush_route(route_label: str, new_listings):
        async with async_session_factory() as session:
            stats = await ingest_listings(session, new_listings)
        for k in (
            "created", "updated", "price_changed", "duplicates_skipped",
            "skipped_rentals", "skipped_no_price", "errors",
        ):
            totals[k] += stats.get(k, 0)
        totals["flushes"] += 1
        logger.info(
            "[avito/%s] ingested %d (totals: %s)",
            route_label, len(new_listings), totals,
        )

    scraper = AvitoCarsScraper()
    await scraper.run(
        max_pages=max_pages,
        crawl_all=crawl_all,
        on_route_complete=flush_route,
    )
    return totals


@celery_app.task(name="workers.tasks.scrape_avito_cars", bind=True, max_retries=3)
def scrape_avito_cars(self, max_pages: int | None = None):
    try:
        stats = _run_async(_scrape_avito(max_pages=max_pages, crawl_all=False))
        logger.info("Avito cars scrape complete: %s", stats)
        return stats
    except Exception as exc:
        logger.error("Avito cars scrape failed", exc_info=True)
        self.retry(exc=exc, countdown=300)


async def _run_data_pipeline():
    from db.session import async_session_factory
    from services.aggregates import update_brand_model_stats
    from services.analytics import detect_outliers, recompute_age_years
    from services.price_model import train_price_model
    from services.valuation import revaluate_all

    async with async_session_factory() as session:
        await recompute_age_years(session)
        await detect_outliers(session)
        await update_brand_model_stats(session)
        meta = await train_price_model(session)

    # Revaluation needs the freshly-trained model loaded from disk.
    async with async_session_factory() as session:
        valuation_stats = await revaluate_all(session)

    return {
        "model_trained_rows": meta.trained_rows if meta else 0,
        "model_mape": round(meta.cv_mape, 2) if meta else None,
        **valuation_stats,
    }


@celery_app.task(name="workers.tasks.process_data_pipeline")
def process_data_pipeline():
    try:
        result = _run_async(_run_data_pipeline())
        logger.info("Data pipeline complete: %s", result)
        return result
    except Exception:
        logger.error("Data pipeline failed", exc_info=True)
        raise


@celery_app.task(name="workers.tasks.mark_stale")
def mark_stale(days: int = 21):
    async def _mark():
        from db.session import async_session_factory
        from services.analytics import mark_stale_listings
        async with async_session_factory() as session:
            return await mark_stale_listings(session, days)
    return _run_async(_mark())


@celery_app.task(name="workers.tasks.train_model")
def train_model():
    async def _train():
        from db.session import async_session_factory
        from services.price_model import train_price_model
        async with async_session_factory() as session:
            meta = await train_price_model(session)
            if not meta:
                return {"status": "skipped", "reason": "not_enough_rows"}
            return {
                "status": "trained",
                "rows": meta.trained_rows,
                "mape": meta.cv_mape,
            }
    return _run_async(_train())


@celery_app.task(name="workers.tasks.revaluate")
def revaluate():
    async def _re():
        from db.session import async_session_factory
        from services.valuation import revaluate_all
        async with async_session_factory() as session:
            return await revaluate_all(session)
    return _run_async(_re())


@celery_app.task(name="workers.tasks.verify_listings")
def verify_listings(delete_dead: bool = True, concurrency: int = 8):
    """Hit every active listing's URL and remove the ones Avito has taken
    down (i.e. sold)."""
    async def _verify():
        from db.session import async_session_factory
        from services.listing_verifier import verify_active_listings
        async with async_session_factory() as session:
            return await verify_active_listings(
                session, concurrency=concurrency, delete_dead=delete_dead,
            )
    return _run_async(_verify())
