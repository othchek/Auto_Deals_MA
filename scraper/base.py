"""Base scraper — Playwright + per-route pagination + retries + dedup + flush hook.

Same shape as the real-estate scraper: each spider owns one or more
ScrapeRoute entries (e.g. one per city slug). Routes share a single browser
context and a single dedup set so a listing that appears in multiple feeds
is only emitted once.
"""
from __future__ import annotations

import asyncio
import logging
import random
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from playwright.async_api import Page, async_playwright

from config.settings import get_settings

logger = logging.getLogger(__name__)
settings = get_settings()

RouteFlushCb = Callable[[str, list["RawCarListing"]], Awaitable[None]]


USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:124.0) Gecko/20100101 Firefox/124.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:124.0) Gecko/20100101 Firefox/124.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.3 Safari/605.1.15",
]

VIEWPORTS = [
    {"width": 1280, "height": 720},
    {"width": 1366, "height": 768},
    {"width": 1440, "height": 900},
    {"width": 1536, "height": 864},
    {"width": 1920, "height": 1080},
]


@dataclass
class RawCarListing:
    """Intermediate representation of a scraped car listing.

    The scraper only fills the *_text fields and any structured values it
    can read directly off the card or detail page; ingestion handles the
    parsing/normalization into typed columns.
    """

    external_id: str
    source: str
    url: str
    title: str
    price_text: str | None = None

    # Most of these come from the detail page; the listing card rarely
    # exposes year/mileage on Avito's voitures section.
    year_text: str | None = None
    mileage_text: str | None = None
    fuel_text: str | None = None
    transmission_text: str | None = None
    body_text: str | None = None
    doors_text: str | None = None
    power_text: str | None = None
    color: str | None = None
    first_owner: bool | None = None
    condition_text: str | None = None

    location_text: str | None = None
    city: str | None = None
    region: str | None = None

    description: str | None = None
    image_count: int = 0
    extra: dict = field(default_factory=dict)


@dataclass
class ScrapeRoute:
    label: str
    base_url: str

    def page_url(self, page_num: int) -> str:
        if page_num == 1:
            return self.base_url
        return f"{self.base_url}?o={page_num}"


class BaseScraper(ABC):
    def __init__(self) -> None:
        self.listings: list[RawCarListing] = []

    async def _human_delay(self) -> None:
        delay_ms = random.randint(settings.scraper_min_delay_ms, settings.scraper_max_delay_ms)
        await asyncio.sleep(delay_ms / 1000.0)

    def get_routes(self) -> list[ScrapeRoute]:
        return [ScrapeRoute(label="default", base_url=self.get_page_url(1))]

    async def run(
        self,
        max_pages: int | None = None,
        crawl_all: bool = False,
        on_route_complete: RouteFlushCb | None = None,
    ) -> list[RawCarListing]:
        if not crawl_all:
            max_pages = max_pages or settings.scraper_max_pages
        self.listings = []
        seen_ids: set[str] = set()
        routes = self.get_routes()

        async with async_playwright() as pw:
            browser = await pw.chromium.launch(
                headless=settings.scraper_headless,
                args=[
                    "--disable-blink-features=AutomationControlled",
                    "--disable-dev-shm-usage",
                    "--no-sandbox",
                ],
            )
            try:
                context = await browser.new_context(
                    user_agent=random.choice(USER_AGENTS),
                    viewport=random.choice(VIEWPORTS),
                    locale="fr-FR",
                    timezone_id="Africa/Casablanca",
                    extra_http_headers={
                        "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8,ar;q=0.7",
                        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
                    },
                )
                await context.add_init_script(
                    "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
                )
                list_page = await context.new_page()
                # Detail enrichment uses a second page so the listing page state
                # isn't disturbed mid-pagination.
                detail_page = await context.new_page() if settings.scraper_enrich_details else None

                for route_idx, route in enumerate(routes, start=1):
                    logger.info(
                        "[%s] Route %d/%d: %s (%s)",
                        self.source_name, route_idx, len(routes), route.label, route.base_url,
                    )
                    await self._crawl_route(
                        list_page, detail_page, route, seen_ids, max_pages, crawl_all,
                        on_route_complete,
                    )
                    if route_idx < len(routes):
                        await asyncio.sleep(random.uniform(2.0, 5.0))
            finally:
                await browser.close()

        logger.info(
            "Total listings scraped from %s: %d (across %d routes)",
            self.source_name, len(self.listings), len(routes),
        )
        return self.listings

    async def _crawl_route(
        self,
        list_page: Page,
        detail_page: Page | None,
        route: ScrapeRoute,
        seen_ids: set[str],
        max_pages: int | None,
        crawl_all: bool,
        on_flush: RouteFlushCb | None,
    ) -> None:
        consecutive_empty = 0
        max_consecutive_empty = 3
        page_num = 0
        route_new = 0
        pending_flush: list[RawCarListing] = []
        flush_every = max(1, settings.scraper_flush_every_pages)

        async def do_flush(reason: str) -> None:
            if on_flush and pending_flush:
                try:
                    await on_flush(f"{route.label}/{reason}", list(pending_flush))
                except Exception:
                    logger.error(
                        "[%s/%s] flush hook failed", self.source_name, route.label, exc_info=True,
                    )
                pending_flush.clear()

        while True:
            page_num += 1
            if not crawl_all and max_pages and page_num > max_pages:
                break

            url = route.page_url(page_num)
            page_listings = await self._fetch_page_with_retry(list_page, url, route.label, page_num)

            if page_listings is None:
                consecutive_empty += 1
                if consecutive_empty >= max_consecutive_empty:
                    logger.info(
                        "[%s/%s] stopping after %d consecutive failures",
                        self.source_name, route.label, consecutive_empty,
                    )
                    break
                continue

            if not page_listings:
                consecutive_empty += 1
                if consecutive_empty >= max_consecutive_empty:
                    break
                await self._human_delay()
                continue

            consecutive_empty = 0
            new_listings: list[RawCarListing] = []
            for listing in page_listings:
                if listing.external_id in seen_ids:
                    continue
                seen_ids.add(listing.external_id)
                new_listings.append(listing)

            # Detail-page enrichment: visit each new listing, harvest year /
            # mileage / fuel / transmission. Capped per page so a city with
            # 50 listings doesn't blow the run budget.
            if detail_page is not None and new_listings:
                budget = settings.scraper_enrich_limit_per_page
                for listing in new_listings[:budget]:
                    try:
                        await self.enrich_detail(detail_page, listing)
                        await asyncio.sleep(random.uniform(0.4, 1.1))
                    except Exception:
                        logger.debug(
                            "[%s/%s] detail enrich failed for %s",
                            self.source_name, route.label, listing.external_id, exc_info=True,
                        )

            self.listings.extend(new_listings)
            pending_flush.extend(new_listings)
            route_new += len(new_listings)
            logger.info(
                "[%s/%s] page %d: %d scraped, %d new (route total: %d)",
                self.source_name, route.label, page_num,
                len(page_listings), len(new_listings), route_new,
            )

            if on_flush and page_num % flush_every == 0:
                await do_flush(f"pages-{page_num-flush_every+1}-{page_num}")

            await self._human_delay()

        await do_flush("final")

    async def _fetch_page_with_retry(
        self, page: Page, url: str, route_label: str, page_num: int
    ) -> list[RawCarListing] | None:
        last_err: Exception | None = None
        for attempt in range(1, settings.scraper_page_retries + 1):
            try:
                logger.info(
                    "[%s/%s] GET page %d (attempt %d): %s",
                    self.source_name, route_label, page_num, attempt, url,
                )
                await page.goto(url, wait_until="domcontentloaded", timeout=45000)
                await page.wait_for_timeout(random.randint(1500, 3000))
                return await self.extract_listings(page)
            except Exception as exc:
                last_err = exc
                backoff = (settings.scraper_retry_backoff_ms / 1000.0) * attempt
                jitter = random.uniform(0, backoff / 2)
                logger.warning(
                    "[%s/%s] page %d attempt %d/%d failed: %s — backoff %.1fs",
                    self.source_name, route_label, page_num, attempt,
                    settings.scraper_page_retries, exc, backoff + jitter,
                )
                await asyncio.sleep(backoff + jitter)
        logger.error(
            "[%s/%s] giving up on page %d after %d attempts: %s",
            self.source_name, route_label, page_num, settings.scraper_page_retries, last_err,
        )
        return None

    async def enrich_detail(self, page: Page, listing: RawCarListing) -> None:
        """Default no-op. Spiders override this to visit each listing's
        detail page and fill structured spec fields."""
        return None

    @property
    @abstractmethod
    def source_name(self) -> str: ...

    @abstractmethod
    def get_page_url(self, page_num: int) -> str: ...

    @abstractmethod
    async def extract_listings(self, page: Page) -> list[RawCarListing]: ...
