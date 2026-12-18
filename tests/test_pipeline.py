import subprocess
import sys
import threading
from datetime import datetime, timedelta

import pytest

from autodeals import config, pipeline, storage
from autodeals.models import CarFilter, RawCar, ScrapeResult

NOW = datetime(2026, 12, 18, 10, 0)


def car(sid, source="avito", city_slug="casablanca", **kw) -> RawCar:
    kw.setdefault("title", f"Dacia Logan {sid}")
    return RawCar(source=source, source_id=sid, city_slug=city_slug, url=f"https://ex.test/{sid}", **kw)


class FakeScraper:
    """Returns canned results per city; a result may be an exception to raise."""

    def __init__(self, source, results=None, default=None):
        self.source = source
        self.results = results or {}
        self.default = default or ScrapeResult([], "ok")
        self.cities: list[str] = []
        self.closed = 0

    def scrape(self, city):
        self.cities.append(city)
        r = self.results.get(city, self.default)
        if isinstance(r, Exception):
            raise r
        return r

    def close(self):
        self.closed += 1


class Factory:
    def __init__(self, **scrapers):
        self.scrapers = scrapers
        self.calls: list[tuple] = []

    def __call__(self, source, known_ids, per_area):
        self.calls.append((source, set(known_ids), per_area))
        return self.scrapers[source]


class Clock:
    def __init__(self, t=NOW):
        self.t = t

    def __call__(self):
        return self.t


@pytest.fixture
def conn(tmp_path):
    c = storage.connect(tmp_path / "db.sqlite")
    yield c
    c.close()


@pytest.fixture
def profile(tmp_path, monkeypatch):
    d = tmp_path / "browser-profile"
    d.mkdir()
    (d / "Default").mkdir()
    monkeypatch.setattr(config, "PROFILE_DIR", d)
    return d


@pytest.fixture
def no_profile(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PROFILE_DIR", tmp_path / "missing-profile")


def record(conn, source, at, status="ok", city="casablanca"):
    storage.record_run(conn, source=source, city_slug=city, started_at=at, finished_at=at, status=status,
                       error=None, seen_ids=[])


def test_importing_pipeline_and_cli_does_not_load_scrapers():
    code = (
        "import sys, autodeals.pipeline, autodeals.cli, autodeals.web.app; "
        "assert 'autodeals.scrapers.avito' not in sys.modules; "
        "assert 'autodeals.scrapers.facebook' not in sys.modules; "
        "assert 'playwright' not in sys.modules"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_default_factory_builds_the_real_scrapers():
    avito = pipeline.default_factory("avito", {"a1"}, None)
    facebook = pipeline.default_factory("facebook", {"f1"}, 5)
    assert (avito.source, facebook.source) == ("avito", "facebook")
    assert callable(avito.scrape) and callable(facebook.scrape) and callable(facebook.close)
    facebook.close()  # never started a browser; must be a no-op


def test_run_scrape_stores_cars_and_records_runs(conn):
    fake = FakeScraper("avito", {
        "casablanca": ScrapeResult([car("1"), car("2")], "ok"),
        "rabat": ScrapeResult([car("3", city_slug="rabat")], "ok"),
    })
    out = pipeline.run_scrape(conn, "avito", ["casablanca", "rabat"], factory=Factory(avito=fake),
                              now=Clock())
    assert out == [
        pipeline.RunSummary("avito", "casablanca", "ok", 2, None),
        pipeline.RunSummary("avito", "rabat", "ok", 1, None),
    ]
    assert fake.cities == ["casablanca", "rabat"] and fake.closed == 1
    assert sorted(r.source_id for r in storage.query(conn, CarFilter())) == ["1", "2", "3"]
    runs = {r["city_slug"]: r for r in storage.last_runs(conn)}
    assert runs["casablanca"]["n_seen"] == 2 and runs["rabat"]["status"] == "ok"
    assert runs["casablanca"]["finished_at"] == NOW
    assert storage.query(conn, CarFilter())[0].first_seen == NOW


def test_run_scrape_defaults_to_configured_cities(conn):
    fake = FakeScraper("avito")
    pipeline.run_scrape(conn, "avito", factory=Factory(avito=fake), now=Clock())
    assert fake.cities == list(config.AVITO_CITIES)


def test_error_result_keeps_its_message(conn):
    fake = FakeScraper("avito", default=ScrapeResult([], "error", "page not recognised"))
    (s,) = pipeline.run_scrape(conn, "avito", ["casablanca"], factory=Factory(avito=fake), now=Clock())
    assert s.status == "error" and s.error == "page not recognised"
    assert storage.last_runs(conn)[0]["error"] == "page not recognised"


def test_login_required_stops_remaining_facebook_cities(conn, profile):
    wall = ScrapeResult([car("f1", "facebook")], "login_required", "login wall")
    fake = FakeScraper("facebook", default=wall)
    out = pipeline.run_scrape(conn, "facebook", factory=Factory(facebook=fake), now=Clock())
    assert fake.cities == [config.FACEBOOK_CITIES[0]]
    assert fake.closed == 1
    assert [s.city_slug for s in out] == list(config.FACEBOOK_CITIES)
    assert all(s.status == "login_required" for s in out)
    runs = storage.last_runs(conn)
    assert {r["city_slug"] for r in runs} == set(config.FACEBOOK_CITIES)
    assert all(r["status"] == "login_required" for r in runs)
    # what the first city returned before the wall is kept
    assert [r.source_id for r in storage.query(conn, CarFilter())] == ["f1"]


def test_scraper_exception_is_recorded_and_loop_continues(conn):
    fake = FakeScraper("avito", {"casablanca": RuntimeError("kaput"),
                                 "rabat": ScrapeResult([car("3", city_slug="rabat")], "ok")})
    out = pipeline.run_scrape(conn, "avito", ["casablanca", "rabat"], factory=Factory(avito=fake),
                              now=Clock())
    assert [s.status for s in out] == ["error", "ok"]
    assert "kaput" in out[0].error and "RuntimeError" in out[0].error
    runs = {r["city_slug"]: r for r in storage.last_runs(conn)}
    assert runs["casablanca"]["status"] == "error" and "kaput" in runs["casablanca"]["error"]
    assert fake.closed == 1


def test_factory_failure_records_an_error_per_city(conn):
    def broken(source, known_ids, per_area):
        raise ImportError("playwright missing")

    out = pipeline.run_scrape(conn, "avito", ["casablanca", "rabat"], factory=broken, now=Clock())
    assert [s.status for s in out] == ["error", "error"]
    assert all("playwright missing" in r["error"] for r in storage.last_runs(conn))


def test_facebook_skipped_without_profile_dir(conn, no_profile):
    ok, reason = pipeline.facebook_allowed(conn, NOW)
    assert not ok and "login-facebook" in reason
    factory = Factory(facebook=FakeScraper("facebook"))
    assert pipeline.run_scrape(conn, "facebook", factory=factory, now=Clock()) == []
    assert factory.calls == [] and storage.last_runs(conn) == []


def test_empty_profile_dir_counts_as_missing(conn, tmp_path, monkeypatch):
    (tmp_path / "empty").mkdir()
    monkeypatch.setattr(config, "PROFILE_DIR", tmp_path / "empty")
    assert pipeline.facebook_allowed(conn, NOW)[0] is False


def test_facebook_min_gap(conn, profile):
    assert pipeline.facebook_allowed(conn, NOW) == (True, None)
    record(conn, "facebook", NOW - timedelta(minutes=30), status="error")
    ok, reason = pipeline.facebook_allowed(conn, NOW)
    assert not ok and "10:30" in reason
    assert pipeline.facebook_allowed(conn, NOW + timedelta(minutes=30))[0] is True
    factory = Factory(facebook=FakeScraper("facebook"))
    assert pipeline.run_scrape(conn, "facebook", factory=factory, now=Clock()) == []
    assert factory.calls == []


def test_per_area_split_and_known_ids_passed_to_factory(conn, profile):
    storage.upsert_cars(conn, [car("d", "facebook", description="full text"), car("s", "facebook"),
                               car("a", "avito", description="x")], NOW - timedelta(days=1))
    factory = Factory(facebook=FakeScraper("facebook"), avito=FakeScraper("avito"))
    pipeline.run_scrape(conn, "facebook", factory=factory, now=Clock())
    pipeline.run_scrape(conn, "facebook", ["casablanca", "rabat", "fes", "agadir"], factory=factory,
                        now=Clock(NOW + timedelta(hours=2)))
    pipeline.run_scrape(conn, "avito", ["casablanca"], factory=factory, now=Clock())
    n = len(config.FACEBOOK_CITIES)
    assert factory.calls == [
        ("facebook", {"d"}, -(-config.FACEBOOK_MAX_DETAILS // n)),
        ("facebook", {"d"}, 8),
        ("avito", {"a"}, None),
    ]


# ---- Scheduler ----

def make_scheduler(tmp_path, clock, **scrapers):
    factory = Factory(**{s: scrapers.get(s, FakeScraper(s)) for s in ("avito", "facebook")})
    return pipeline.Scheduler(tmp_path / "db.sqlite", factory=factory, now=clock, poll_seconds=0.01), factory


def test_scheduler_uses_db_times_after_restart(tmp_path, conn, profile):
    record(conn, "avito", NOW - timedelta(hours=1))
    record(conn, "facebook", NOW - timedelta(hours=13))
    sched, _ = make_scheduler(tmp_path, Clock())
    assert sched.due(NOW) == ["facebook"]
    assert sched.due(NOW + timedelta(hours=5)) == ["avito", "facebook"]


def test_scheduler_first_start_runs_everything_but_facebook_without_profile(tmp_path, no_profile):
    sched, _ = make_scheduler(tmp_path, Clock())
    assert sched.due(NOW) == ["avito"]


def test_tick_runs_due_sources_and_records_them(tmp_path, conn, profile):
    clock = Clock()
    sched, factory = make_scheduler(tmp_path, clock)
    out = sched.tick()
    assert {s.source for s in out} == {"avito", "facebook"}
    assert [c[0] for c in factory.calls] == ["avito", "facebook"]
    assert sched.tick() == []  # nothing due any more
    clock.t = NOW + config.INTERVALS["avito"]
    assert {s.source for s in sched.tick()} == {"avito"}


def test_refresh_now_runs_in_background(tmp_path, conn, profile):
    sched, factory = make_scheduler(tmp_path, Clock())
    assert sched.refresh_now() == {"avito": "started", "facebook": "started"}
    sched.join(5)
    assert [c[0] for c in factory.calls] == ["avito", "facebook"]
    assert storage.last_attempt(conn, "avito") == NOW


def test_facebook_min_gap_blocks_refresh_now(tmp_path, conn, profile):
    record(conn, "facebook", NOW - timedelta(minutes=30))
    sched, factory = make_scheduler(tmp_path, Clock())
    res = sched.refresh_now()
    assert res["avito"] == "started"
    assert res["facebook"] not in ("started", "busy") and "10:30" in res["facebook"]
    sched.join(5)
    assert [c[0] for c in factory.calls] == ["avito"]


def test_refresh_now_while_running_is_busy(tmp_path, profile):
    gate, entered = threading.Event(), threading.Event()

    class Slow(FakeScraper):
        def scrape(self, city):
            entered.set()
            gate.wait(5)
            return super().scrape(city)

    sched, _ = make_scheduler(tmp_path, Clock(), avito=Slow("avito"))
    assert sched.running is False
    assert sched.refresh_now()["avito"] == "started"
    assert entered.wait(5)
    assert sched.running is True
    assert sched.refresh_now() == {"avito": "busy", "facebook": "busy"}
    assert sched.tick() == []
    gate.set()
    sched.join(5)
    assert sched.running is False


def test_start_and_stop(tmp_path, no_profile):
    sched, factory = make_scheduler(tmp_path, Clock())
    sched.start()
    try:
        for _ in range(500):
            if factory.calls:
                break
            threading.Event().wait(0.01)
    finally:
        sched.stop()
    assert [c[0] for c in factory.calls] == ["avito"]


def test_run_scrape_reclassifies_stored_cars_first(conn, monkeypatch):
    calls = []
    monkeypatch.setattr(storage, "reclassify", lambda c: calls.append(c) or 0)
    fake = FakeScraper("avito", default=ScrapeResult([car("1")], "ok"))
    pipeline.run_scrape(conn, "avito", ["casablanca"], factory=Factory(avito=fake), now=Clock())
    assert calls == [conn]
