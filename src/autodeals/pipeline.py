"""Run scrapers city by city into storage, and the background scheduler.

The real scrapers are imported lazily inside `default_factory`, so importing this module (and the tests)
never loads httpx-scraping or Playwright code.
"""
from __future__ import annotations

import logging
import math
import threading
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from . import config, storage
from .models import ScrapeResult

log = logging.getLogger("autodeals.pipeline")

LOGIN_HINT = 'run "uv run autodeals login-facebook"'


@dataclass
class RunSummary:
    source: str
    city_slug: str
    status: str
    n_cars: int
    error: str | None


ScraperFactory = Callable[[str, set[str], int | None], Any]  # (source, known_ids, per_area) -> scraper


def default_factory(source: str, known_ids: set[str], per_area: int | None) -> Any:
    """The real scraper for `source`."""
    if source == "avito":
        from .scrapers.avito import AvitoScraper

        return AvitoScraper(known_ids=known_ids)
    if source == "facebook":
        from .scrapers.facebook import FacebookScraper

        return FacebookScraper(known_ids=known_ids, per_area=per_area)
    raise ValueError(f"unknown source {source!r}")


def cities_for(source: str) -> list[str]:
    return list(config.AVITO_CITIES if source == "avito" else config.FACEBOOK_CITIES)


def facebook_profile_ready(profile_dir: Path | None = None) -> bool:
    profile_dir = Path(profile_dir or config.PROFILE_DIR)
    return profile_dir.is_dir() and any(profile_dir.iterdir())


def facebook_allowed(conn, now: datetime, profile_dir: Path | None = None) -> tuple[bool, str | None]:
    """Whether Facebook may be scraped now: a logged-in profile exists and the last attempt (any status)
    was at least FACEBOOK_MIN_GAP ago. Returns (ok, reason it is not)."""
    if not facebook_profile_ready(profile_dir):
        return False, f"no Facebook session yet: {LOGIN_HINT}"
    last = storage.last_attempt(conn, "facebook")
    if last is not None and now - last < config.FACEBOOK_MIN_GAP:
        again = last + config.FACEBOOK_MIN_GAP
        return False, (f"Facebook last ran at {last:%H:%M}. To keep traffic low, the next run is allowed at "
                       f"{again:%H:%M}")
    return True, None


def run_scrape(conn, source: str, cities: list[str] | None = None, *,
               factory: ScraperFactory = default_factory,
               now: Callable[[], datetime] = datetime.now) -> list[RunSummary]:
    """Scrape `cities` (default: every configured city of `source`) with one scraper instance, storing cars
    and one run per city. Facebook is skipped entirely (returns []) unless `facebook_allowed`; after a
    `login_required` the remaining Facebook cities are recorded as login_required without scraping."""
    cities = list(cities) if cities is not None else cities_for(source)
    if not cities:
        return []
    per_area = None
    if source == "facebook":
        ok, reason = facebook_allowed(conn, now())
        if not ok:
            log.info("facebook skipped: %s", reason)
            return []
        per_area = math.ceil(config.FACEBOOK_MAX_DETAILS / len(cities))

    storage.reclassify(conn)
    summaries: list[RunSummary] = []
    try:
        scraper = factory(source, storage.known_detail_ids(conn, source), per_area)
    except Exception as e:
        log.exception("could not create the %s scraper", source)
        msg = f"could not start the scraper: {type(e).__name__}: {e}"
        for city in cities:
            summaries.append(_store(conn, source, city, now(), ScrapeResult([], "error", msg), now))
        return summaries

    login_wall = False
    try:
        for city in cities:
            started = now()
            if login_wall:
                result = ScrapeResult([], "login_required",
                                      f"skipped: Facebook login required ({LOGIN_HINT})")
            else:
                try:
                    result = scraper.scrape(city)
                except Exception as e:
                    log.exception("%s scrape of %s crashed", source, city)
                    result = ScrapeResult([], "error", f"{type(e).__name__}: {e}")
            summaries.append(_store(conn, source, city, started, result, now))
            if source == "facebook" and result.status == "login_required":
                login_wall = True
    finally:
        close = getattr(scraper, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                log.exception("closing the %s scraper failed", source)
    return summaries


def _store(conn, source: str, city: str, started: datetime, result: ScrapeResult,
           now: Callable[[], datetime]) -> RunSummary:
    finished = now()
    stats = storage.upsert_cars(conn, result.cars, finished)
    storage.record_run(conn, source=source, city_slug=city, started_at=started, finished_at=finished,
                       status=result.status, error=result.error, seen_ids=[c.source_id for c in result.cars])
    log.info("%s/%s: %d cars (%d new, %d price changes), status=%s", source, city, len(result.cars),
             stats.new, stats.price_changes, result.status)
    return RunSummary(source, city, result.status, len(result.cars), result.error)


class Scheduler:
    """Runs each source when its INTERVALS has elapsed since its last attempt, as recorded in the DB
    (so a restart does not rescrape). One run at a time; each operation opens its own connection."""

    def __init__(self, db_path: Path = config.DB_PATH, *, factory: ScraperFactory = default_factory,
                 now: Callable[[], datetime] = datetime.now, poll_seconds: float = 60):
        self.db_path = Path(db_path)
        self.factory = factory
        self.now = now
        self.poll_seconds = poll_seconds
        self._run_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._manual: threading.Thread | None = None

    @property
    def running(self) -> bool:
        """True while a scheduled or "Refresh now" run is in progress."""
        return self._run_lock.locked()

    def _connect(self):
        return closing(storage.connect(self.db_path))

    def due(self, now: datetime) -> list[str]:
        out = []
        with self._connect() as conn:
            for source, every in config.INTERVALS.items():
                if source == "facebook" and not facebook_allowed(conn, now)[0]:
                    continue
                last = storage.last_attempt(conn, source)
                if last is None or now - last >= every:
                    out.append(source)
        return out

    def _run(self, sources: list[str]) -> list[RunSummary]:
        out: list[RunSummary] = []
        with self._connect() as conn:
            for source in sources:
                try:
                    out += run_scrape(conn, source, factory=self.factory, now=self.now)
                except Exception:
                    log.exception("scheduled %s scrape failed", source)
        return out

    def tick(self) -> list[RunSummary]:
        """Run every due source, one at a time. Returns [] at once if a run is already going."""
        if not self._run_lock.acquire(blocking=False):
            return []
        try:
            return self._run(self.due(self.now()))
        finally:
            self._run_lock.release()

    def refresh_now(self) -> dict:
        """Start Avito, and Facebook if allowed, in a background thread.
        Returns {"avito": "started"|"busy", "facebook": "started"|"busy"|<reason it is not allowed>}."""
        if not self._run_lock.acquire(blocking=False):
            return {"avito": "busy", "facebook": "busy"}
        try:
            with self._connect() as conn:
                fb_ok, reason = facebook_allowed(conn, self.now())
            sources = ["avito"] + (["facebook"] if fb_ok else [])

            def work():
                try:
                    self._run(sources)
                finally:
                    self._run_lock.release()

            self._manual = threading.Thread(target=work, name="autodeals-refresh", daemon=True)
            self._manual.start()
        except BaseException:
            self._run_lock.release()
            raise
        return {"avito": "started", "facebook": "started" if fb_ok else reason}

    def join(self, timeout: float | None = None) -> None:
        """Wait for a run started by refresh_now (tests, shutdown)."""
        if self._manual is not None:
            self._manual.join(timeout)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                log.exception("scheduler tick failed")
            self._stop.wait(self.poll_seconds)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="autodeals-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(5)
