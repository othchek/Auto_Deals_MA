from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from autodeals import storage
from autodeals.models import RawCar
from autodeals.web.app import create_app

NOW = datetime.now().replace(microsecond=0)
OLD = NOW - timedelta(days=3)


def car(sid, title, price, *, source="avito", **kw) -> RawCar:
    kw.setdefault("photos", ["https://img.test/a.jpg"])
    return RawCar(source=source, source_id=sid, city_slug="casablanca", url=f"https://ex.test/{sid}",
                  title=title, price_mad=price, **kw)


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "autodeals.db"
    conn = storage.connect(path)
    storage.upsert_cars(conn, [
        car("logan", "Dacia Logan 2016", 80000, brand="Dacia", model="Logan", year=2016, mileage_km=150000,
            city="Casablanca", fuel="diesel", transmission="manual"),
        car("sandero", "Dacia Sandero 2019", 110000, brand="Dacia", model="Sandero", year=2019,
            mileage_km=60000, city="Rabat", fuel="gasoline", transmission="manual"),
        car("208", "Peugeot 208 2020", 150000, source="facebook", brand="Peugeot", model="208", year=2020,
            mileage_km=40000, city="Casablanca", fuel="diesel", transmission="automatic"),
        car("cheap", "Renault Clio", 1, brand="Renault", model="Clio", city="Casablanca"),
        car("rent", "Location voiture Casablanca", 300, city="Casablanca"),
        car("wreck", "Golf 7 accidentée", 40000, brand="Volkswagen", photos=["javascript:alert(1)"]),
    ], OLD)
    storage.upsert_cars(conn, [car("logan", "Dacia Logan 2016", 75000)], NOW)  # price drop, last_seen now
    ids = {r["source_id"]: r["id"] for r in conn.execute("SELECT id, source_id FROM cars")}
    conn.close()
    return path, ids


@pytest.fixture
def client(db):
    return TestClient(create_app(db[0]))


def sids(resp):
    assert resp.status_code == 200, resp.text
    return [c["source_id"] for c in resp.json()["cars"]]


def test_index_renders(client):
    r = client.get("/")
    assert r.status_code == 200
    html = r.text
    assert "Auto Deals" in html and "/static/app.js" in html and "/static/style.css" in html
    for el in ('id="brand"', 'id="model"', 'id="min_year"', 'id="max_price"', 'id="max_mileage"', 'id="city"',
               'id="fuel"', 'id="sort"', 'id="refresh"', 'id="banner"', 'id="hidden-counts"'):
        assert el in html
    assert 'rel="noopener' in html and 'target="_blank"' in html
    assert "login-facebook" in html


def test_static_files_are_served(client):
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/style.css").status_code == 200


def test_api_cars_default_view(client):
    r = client.get("/api/cars")
    assert set(sids(r)) == {"logan", "sandero", "208", "cheap"}
    assert r.json()["count"] == 4


def test_api_cars_filters_and_sorts(client):
    assert sids(client.get("/api/cars", params={"sort": "price_asc"})) == ["logan", "sandero", "208", "cheap"]
    desc = sids(client.get("/api/cars", params={"sort": "price_desc"}))
    assert desc == ["208", "sandero", "logan", "cheap"]
    assert sids(client.get("/api/cars", params={"sort": "mileage_asc"}))[:3] == ["208", "sandero", "logan"]
    assert sids(client.get("/api/cars", params={"sort": "year_desc"}))[:3] == ["208", "sandero", "logan"]
    assert set(sids(client.get("/api/cars", params={"brand": "Dacia"}))) == {"logan", "sandero"}
    assert sids(client.get("/api/cars", params={"brand": "Dacia", "model": "Sandero"})) == ["sandero"]
    y2019 = sids(client.get("/api/cars", params={"min_year": 2019, "max_year": 2019}))
    assert set(y2019) == {"sandero", "cheap"}
    assert sids(client.get("/api/cars", params={"min_price": 100000, "max_price": 120000})) == ["sandero"]
    assert set(sids(client.get("/api/cars", params={"max_mileage": 70000}))) == {"sandero", "208", "cheap"}
    assert set(sids(client.get("/api/cars", params={"city": "casablanca"}))) == {"logan", "208", "cheap"}
    assert sids(client.get("/api/cars", params={"source": "facebook"})) == ["208"]
    assert set(sids(client.get("/api/cars", params=[("source", "avito"), ("source", "facebook")]))) == {
        "logan", "sandero", "208", "cheap"}
    assert set(sids(client.get("/api/cars", params={"fuel": "diesel"}))) == {"logan", "208"}
    assert sids(client.get("/api/cars", params={"transmission": "automatic"})) == ["208"]


def test_empty_query_values_are_ignored(client):
    r = client.get("/api/cars?brand=&model=&min_year=&max_price=&city=&fuel=&transmission=&sort=&show=")
    assert set(sids(r)) == {"logan", "sandero", "208", "cheap"}


def test_api_rejects_unknown_sort(client):
    assert client.get("/api/cars", params={"sort": "cheapest"}).status_code == 422
    assert client.get("/api/cars", params={"show": "everything"}).status_code == 422
    assert client.get("/api/cars", params={"source": "leboncoin"}).status_code == 422
    assert client.get("/api/cars", params={"fuel": "steam"}).status_code == 422
    assert client.get("/api/cars", params={"transmission": "cvt"}).status_code == 422
    assert client.get("/api/cars", params={"min_year": "new"}).status_code == 422


def test_car_payload_shape(client):
    cars = {c["source_id"]: c for c in client.get("/api/cars").json()["cars"]}
    logan = cars["logan"]
    assert logan["price_mad"] == 75000 and logan["prev_price"] == 80000 and logan["price_drop"] == 5000
    assert logan["hidden_kind"] is None and logan["http_url"] == "https://ex.test/logan"
    assert logan["first_seen"] == OLD.isoformat() and logan["last_seen"] == NOW.isoformat()
    for k in ("id", "title", "year", "mileage_km", "brand", "model", "fuel", "transmission", "city", "source",
              "photos", "user_status", "note", "price_changed_at", "is_new", "low_price"):
        assert k in logan
    assert logan["is_new"] is False and logan["low_price"] is False
    assert cars["cheap"]["low_price"] is True


def test_show_hidden_kind(client):
    r = client.get("/api/cars", params={"show": "damaged"})
    (wreck,) = r.json()["cars"]
    assert wreck["hidden_kind"] == "damaged" and wreck["photos"] == []  # non-http photo dropped
    assert sids(client.get("/api/cars", params={"show": "rental"})) == ["rent"]


def test_favourites_filter(client, db):
    _, ids = db
    client.post(f"/api/cars/{ids['208']}/status", json={"status": "favourite"})
    assert sids(client.get("/api/cars", params={"favourites": "true"})) == ["208"]
    assert len(sids(client.get("/api/cars", params={"favourites": "false"}))) == 4


def test_status_and_note_endpoints_roundtrip(client, db):
    _, ids = db
    r = client.post(f"/api/cars/{ids['logan']}/status", json={"status": "not_interested"})
    assert r.status_code == 200 and r.json()["hidden_kind"] == "not_interested"
    assert "logan" not in sids(client.get("/api/cars"))
    assert sids(client.get("/api/cars", params={"show": "not_interested"})) == ["logan"]
    r = client.post(f"/api/cars/{ids['logan']}/status", json={"status": None})
    assert r.json()["user_status"] is None
    assert "logan" in sids(client.get("/api/cars"))
    assert client.post(f"/api/cars/{ids['logan']}/status", json={"status": "bought"}).status_code == 422
    assert client.post("/api/cars/99999/status", json={"status": "favourite"}).status_code == 404

    r = client.post(f"/api/cars/{ids['logan']}/note", json={"note": "  Call Hassan after 18h "})
    assert r.status_code == 200 and r.json()["note"] == "Call Hassan after 18h"
    assert client.post(f"/api/cars/{ids['logan']}/note", json={"note": None}).json()["note"] is None
    assert client.post(f"/api/cars/{ids['logan']}/note", json={"note": "x" * 1001}).status_code == 422
    assert client.post("/api/cars/99999/note", json={"note": "x"}).status_code == 404


def test_hidden_counts_in_facets(client):
    f = client.get("/api/facets").json()
    assert f["hidden"] == {"not_interested": 0, "rental": 1, "not_a_car": 0, "damaged": 1, "stale": 0}
    assert f["total"] == 4
    assert f["brands"] == {"Dacia": 2, "Peugeot": 1, "Renault": 1}
    assert f["models"]["Dacia"] == ["Logan", "Sandero"]
    assert f["cities"] == ["Casablanca", "Rabat"]


def test_refresh_without_scheduler_is_503(client):
    assert client.post("/api/refresh").status_code == 503


def test_refresh_calls_scheduler(db):
    class FakeScheduler:
        running = True

        def refresh_now(self):
            return {"avito": "started", "facebook": "Facebook last ran at 09:30"}

    c = TestClient(create_app(db[0], scheduler=FakeScheduler()))
    r = c.post("/api/refresh")
    assert r.status_code == 200 and r.json() == {"avito": "started", "facebook": "Facebook last ran at 09:30"}
    assert c.get("/api/status").json()["running"] is True


def test_api_status(client, db):
    path, _ = db
    assert client.get("/api/status").json()["runs"] == []
    conn = storage.connect(path)
    t = datetime(2026, 12, 18, 9, 0)
    storage.record_run(conn, source="avito", city_slug="casablanca", started_at=t, finished_at=t, status="ok",
                       error=None, seen_ids=["a", "b"])
    storage.record_run(conn, source="facebook", city_slug="rabat", started_at=t, finished_at=t,
                       status="login_required", error="login wall", seen_ids=[])
    conn.close()
    s = client.get("/api/status").json()
    assert s["facebook_login_required"] is True
    run = next(r for r in s["runs"] if r["source"] == "avito")
    assert run == {"source": "avito", "city_slug": "casablanca", "started_at": t.isoformat(),
                   "finished_at": t.isoformat(), "status": "ok", "error": None, "n_seen": 2}
    assert "facebook_blocked" in s


def test_api_returns_every_matching_car_not_just_500(tmp_path):
    path = tmp_path / "many.db"
    conn = storage.connect(path)
    storage.upsert_cars(conn, [car(f"c{i}", f"Dacia Logan {i}", 50000 + i) for i in range(1200)], NOW)
    conn.close()
    r = TestClient(create_app(path)).get("/api/cars")
    assert r.status_code == 200
    assert r.json()["count"] == 1200 and len(r.json()["cars"]) == 1200
