import sys
import types
from datetime import datetime, timedelta

import pytest

from autodeals import cli, config, pipeline, storage

T = datetime(2026, 12, 18, 9, 30)


@pytest.fixture
def db(tmp_path):
    return tmp_path / "autodeals.db"


@pytest.fixture
def calls(monkeypatch):
    got = []

    def fake_run_scrape(conn, source, cities=None, **kw):
        got.append((source, cities))
        cs = cities or pipeline.cities_for(source)
        return [pipeline.RunSummary(source, c, "ok", 3, None) for c in cs]

    monkeypatch.setattr(pipeline, "run_scrape", fake_run_scrape)
    return got


@pytest.fixture
def profile(tmp_path, monkeypatch):
    d = tmp_path / "browser-profile"
    (d / "Default").mkdir(parents=True)
    monkeypatch.setattr(config, "PROFILE_DIR", d)
    return d


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(cli, "_service_reachable", lambda port: False)


def test_scrape_runs_requested_source_and_city(db, calls, capsys):
    assert cli.main(["--db", str(db), "scrape", "--source", "avito", "--city", "rabat"]) == 0
    assert calls == [("avito", ["rabat"])]
    assert "avito/rabat: 3 cars, status=ok" in capsys.readouterr().out


def test_scrape_without_source_does_avito_then_facebook(db, calls, profile):
    assert cli.main(["--db", str(db), "scrape"]) == 0
    assert calls == [("avito", None), ("facebook", None)]


def test_scrape_without_source_skips_facebook_and_says_why(db, calls, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(config, "PROFILE_DIR", tmp_path / "nope")
    assert cli.main(["--db", str(db), "scrape"]) == 0
    assert calls == [("avito", None)]
    out = capsys.readouterr().out
    assert "facebook: skipped" in out and "login-facebook" in out


def test_scrape_facebook_respects_min_gap(db, calls, profile, capsys):
    conn = storage.connect(db)
    now = datetime.now()
    storage.record_run(conn, source="facebook", city_slug="casablanca", started_at=now - timedelta(minutes=5),
                       finished_at=now, status="ok", error=None, seen_ids=[])
    assert cli.main(["--db", str(db), "scrape", "--source", "facebook"]) == 1
    assert calls == []
    assert "facebook: skipped" in capsys.readouterr().out


def test_scrape_city_without_source_picks_sources_that_have_it(db, calls, profile):
    assert cli.main(["--db", str(db), "scrape", "--city", "tanger"]) == 0
    assert calls == [("avito", ["tanger"])]


def test_unknown_city_exits_2(db, calls, capsys):
    assert cli.main(["--db", str(db), "scrape", "--source", "facebook", "--city", "tanger"]) == 2
    err = capsys.readouterr().err
    assert "tangier" in err and "casablanca" in err
    assert cli.main(["--db", str(db), "scrape", "--city", "atlantis"]) == 2
    assert calls == []


def test_scrape_failure_exit_code_and_login_hint(db, monkeypatch, profile, capsys):
    monkeypatch.setattr(pipeline, "run_scrape", lambda conn, source, cities=None, **kw: [
        pipeline.RunSummary(source, "casablanca", "login_required", 0, "login wall")])
    assert cli.main(["--db", str(db), "scrape", "--source", "facebook"]) == 1
    out = capsys.readouterr().out
    assert "status=login_required" in out and "login wall" in out and "login-facebook" in out


def test_scrape_really_stores_with_fake_factory(db, monkeypatch, capsys):
    from autodeals.models import RawCar, ScrapeResult

    class Fake:
        def scrape(self, city):
            return ScrapeResult([RawCar("avito", "1", city, "https://ex.test/1", "Clio 4")], "ok")

    monkeypatch.setattr(pipeline, "default_factory", lambda s, k, p: Fake())
    assert cli.main(["--db", str(db), "scrape", "--source", "avito", "--city", "rabat"]) == 0
    assert storage.last_runs(storage.connect(db))[0]["n_seen"] == 1


def test_status_shows_login_hint(db, capsys):
    conn = storage.connect(db)
    storage.record_run(conn, source="avito", city_slug="casablanca", started_at=T, finished_at=T,
                       status="ok", error=None, seen_ids=["1", "2", "3"])
    storage.record_run(conn, source="facebook", city_slug="rabat", started_at=T,
                       finished_at=T + timedelta(minutes=45),
                       status="login_required", error="login wall", seen_ids=[])
    assert cli.main(["--db", str(db), "status"]) == 0
    lines = capsys.readouterr().out.splitlines()
    avito = next(x for x in lines if x.startswith("avito"))
    fb = next(x for x in lines if x.startswith("facebook"))
    assert "casablanca" in avito and "2026-12-18 09:30" in avito and "ok" in avito and "3 cars" in avito
    assert "rabat" in fb and "10:15" in fb and "login_required" in fb and "login wall" in fb
    assert 'Facebook session expired: run "uv run autodeals login-facebook".' in lines
    assert any("not reachable" in x and "8766" in x for x in lines)


def test_status_without_runs(db, capsys):
    assert cli.main(["--db", str(db), "status"]) == 0
    out = capsys.readouterr().out
    assert "no scrapes yet" in out and "Facebook session expired" not in out


def test_status_no_hint_once_facebook_recovers(db, capsys):
    conn = storage.connect(db)
    for i, st in enumerate(("login_required", "ok")):
        storage.record_run(conn, source="facebook", city_slug="rabat", started_at=T + timedelta(hours=i),
                           finished_at=T + timedelta(hours=i), status=st, error=None, seen_ids=[])
    cli.main(["--db", str(db), "status"])
    assert "Facebook session expired" not in capsys.readouterr().out


def test_login_facebook_calls_login_interactive(monkeypatch, tmp_path):
    got = []
    fake = types.ModuleType("autodeals.scrapers.facebook")
    fake.login_interactive = lambda profile_dir: got.append(profile_dir)
    monkeypatch.setitem(sys.modules, "autodeals.scrapers.facebook", fake)
    assert cli.main(["login-facebook"]) == 0
    assert cli.main(["login-facebook", "--profile-dir", str(tmp_path / "p")]) == 0
    assert got == [config.PROFILE_DIR, tmp_path / "p"]


def test_serve_starts_scheduler_and_binds_localhost(db, monkeypatch):
    started, ran = [], {}

    class FakeScheduler:
        def __init__(self, db_path, **kw):
            self.db_path = db_path

        def start(self):
            started.append(self.db_path)

        def stop(self):
            started.append("stopped")

    fake_app = types.ModuleType("autodeals.web.app")
    fake_app.create_app = lambda db_path, scheduler=None: ("app", db_path, scheduler)
    monkeypatch.setitem(sys.modules, "autodeals.web.app", fake_app)
    monkeypatch.setattr(pipeline, "Scheduler", FakeScheduler)
    import uvicorn

    monkeypatch.setattr(uvicorn, "run", lambda app, host, port: ran.update(app=app, host=host, port=port))
    assert cli.main(["--db", str(db), "serve"]) == 0
    assert ran["host"] == "127.0.0.1" and ran["port"] == 8766 and ran["app"][1] == db
    assert started == [db, "stopped"]
