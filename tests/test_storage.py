from datetime import datetime, timedelta

import pytest

from autodeals import storage
from autodeals.models import HIDDEN_KINDS, CarFilter, RawCar

T0 = datetime(2026, 12, 1, 9, 0)


def car(sid, *, source="avito", city_slug="casablanca", **kw) -> RawCar:
    kw.setdefault("title", f"Dacia Logan {sid}")
    return RawCar(source=source, source_id=sid, city_slug=city_slug, url=f"https://ex.test/{sid}", **kw)


@pytest.fixture
def conn(tmp_path):
    c = storage.connect(tmp_path / "data" / "autodeals.db")
    yield c
    c.close()


def by_sid(conn, f=None):
    return {r.source_id: r for r in storage.query(conn, f or CarFilter(show="visible"))}


def ok_run(conn, ids, at, *, source="avito", city="casablanca", status="ok"):
    storage.record_run(conn, source=source, city_slug=city, started_at=at,
                       finished_at=at + timedelta(minutes=1), status=status,
                       error=None if status == "ok" else "boom", seen_ids=list(ids))


def test_connect_creates_parent_dirs(tmp_path):
    path = tmp_path / "a" / "b" / "x.db"
    storage.connect(path).close()
    assert path.exists()


def test_upsert_inserts_then_updates(conn):
    s1 = storage.upsert_cars(conn, [car("1", price_mad=80000)], T0)
    assert (s1.new, s1.updated, s1.price_changes) == (1, 0, 0)
    s2 = storage.upsert_cars(conn, [car("1", price_mad=80000, year=2016)], T0 + timedelta(hours=6))
    assert (s2.new, s2.updated, s2.price_changes) == (0, 1, 0)
    r = by_sid(conn)["1"]
    assert r.year == 2016 and r.first_seen == T0 and r.last_seen == T0 + timedelta(hours=6)
    assert r.id > 0 and r.photos == []


def test_upsert_roundtrips_every_field(conn):
    full = car("1", description="Très propre", price_mad=95000, year=2017, mileage_km=120000, brand="Dacia",
               model="Logan", fuel="diesel", transmission="manual", body_type="sedan", color="Blanc",
               first_owner=False, city="Casablanca", photos=["https://img.test/1.jpg"],
               posted_at=datetime(2026, 11, 30, 18, 5))
    storage.upsert_cars(conn, [full], T0)
    r = by_sid(conn)["1"]
    for name in ("description", "price_mad", "year", "mileage_km", "brand", "model", "fuel", "transmission",
                 "body_type", "color", "first_owner", "city", "photos", "posted_at"):
        assert getattr(r, name) == getattr(full, name), name
    assert r.stale is False and r.user_status is None and r.hidden_kind is None


def test_upsert_keeps_known_values_and_hidden_reason(conn):
    detail = car("1", title="Golf 7 2015", description="Voiture accidentée, à réparer", mileage_km=150000,
                 fuel="diesel", photos=["https://img.test/a.jpg", "https://img.test/b.jpg"], price_mad=60000)
    storage.upsert_cars(conn, [detail], T0)
    search = car("1", title="Golf 7 2015", price_mad=60000)  # search card: less data
    storage.upsert_cars(conn, [search], T0 + timedelta(hours=6))
    r = storage.query(conn, CarFilter(show="damaged"))[0]
    assert r.mileage_km == 150000 and r.fuel == "diesel" and r.description.startswith("Voiture accidentée")
    assert r.photos == ["https://img.test/a.jpg", "https://img.test/b.jpg"]
    assert r.hidden_reason == "damaged" and r.hidden_kind == "damaged"
    assert "1" not in by_sid(conn)


def test_hidden_reason_recomputed_on_merged_row_and_scraper_value_ignored(conn):
    storage.upsert_cars(conn, [car("1", title="Clio 4", hidden_reason="rental")], T0)
    assert by_sid(conn)["1"].hidden_reason is None
    storage.upsert_cars(conn, [car("1", title="Clio 4", description="pour pièces")], T0)
    assert storage.query(conn, CarFilter(show="damaged"))[0].source_id == "1"


def test_price_change_records_history_and_drop(conn):
    storage.upsert_cars(conn, [car("1", price_mad=100000)], T0)
    s = storage.upsert_cars(conn, [car("1", price_mad=90000)], T0 + timedelta(days=1))
    assert s.price_changes == 1
    r = by_sid(conn)["1"]
    assert r.price_mad == 90000 and r.prev_price == 100000 and r.price_drop == 10000
    assert r.price_changed_at == T0 + timedelta(days=1)
    assert storage.price_history(conn, r.id) == [(T0, 100000), (T0 + timedelta(days=1), 90000)]
    # unknown price later does not erase it nor count as a change
    s = storage.upsert_cars(conn, [car("1")], T0 + timedelta(days=2))
    assert s.price_changes == 0 and by_sid(conn)["1"].price_mad == 90000


def test_listing_goes_stale_after_three_ok_runs_without_it(conn):
    storage.upsert_cars(conn, [car("a"), car("b"), car("other", city_slug="rabat")], T0)
    ok_run(conn, ["a", "b"], T0)
    ok_run(conn, ["a"], T0 + timedelta(hours=6))
    ok_run(conn, ["a"], T0 + timedelta(hours=12))
    assert by_sid(conn)["b"].stale is False  # still in the last 3 ok runs
    ok_run(conn, ["a"], T0 + timedelta(hours=18))
    assert "b" not in by_sid(conn)
    stale = storage.query(conn, CarFilter(show="stale"))
    assert [r.source_id for r in stale] == ["b"]
    assert by_sid(conn)["other"].stale is False  # another city is untouched
    ok_run(conn, ["a", "b"], T0 + timedelta(hours=24))  # seen again -> back
    assert by_sid(conn)["b"].stale is False


def test_error_run_does_not_stale_anything(conn):
    storage.upsert_cars(conn, [car("a"), car("b")], T0)
    for i in range(3):
        ok_run(conn, ["a", "b"], T0 + timedelta(hours=i))
    for i in range(3, 8):
        ok_run(conn, [], T0 + timedelta(hours=i), status="error")
        ok_run(conn, [], T0 + timedelta(hours=i, minutes=30), status="login_required")
    assert set(by_sid(conn)) == {"a", "b"}


def test_fewer_than_three_ok_runs_never_stales(conn):
    storage.upsert_cars(conn, [car("a"), car("b")], T0)
    ok_run(conn, ["a"], T0)
    ok_run(conn, ["a"], T0 + timedelta(hours=1))
    assert set(by_sid(conn)) == {"a", "b"}


def test_hidden_kind_precedence(conn):
    storage.upsert_cars(conn, [
        car("ni", title="Location voiture pas cher"),     # rental + not_interested -> not_interested
        car("re", title="Location voiture avec chauffeur", description="accidentée"),  # rental beats damaged
        car("da", title="Clio accidentée"),               # damaged (+ stale) -> damaged
        car("mo", title="Moto Yamaha accidentée"),         # not_a_car beats damaged
        car("st", title="Clio 4"),                         # stale
        car("ok", title="Clio 5"),
    ], T0)
    for i in range(3):
        ok_run(conn, ["ni", "re", "mo", "ok"], T0 + timedelta(hours=i))
    ni = storage.query(conn, CarFilter(show="rental"))
    storage.set_user_status(conn, next(r.id for r in ni if r.source_id == "ni"), "not_interested")
    got = {k: [r.source_id for r in storage.query(conn, CarFilter(show=k))] for k in HIDDEN_KINDS}
    assert got == {"not_interested": ["ni"], "rental": ["re"], "not_a_car": ["mo"], "damaged": ["da"],
                   "stale": ["st"]}
    assert list(by_sid(conn)) == ["ok"]
    for k, ids in got.items():
        assert all(r.hidden_kind == k for r in storage.query(conn, CarFilter(show=k)))


def test_filter_by_brand_year_price_mileage_city_source_fuel(conn):
    storage.upsert_cars(conn, [
        car("1", brand="Dacia", model="Logan", year=2016, price_mad=80000, mileage_km=150000,
            city="Casablanca", fuel="diesel", transmission="manual"),
        car("2", brand="Dacia", model="Sandero", year=2019, price_mad=110000, mileage_km=60000, city="Rabat",
            fuel="gasoline", transmission="manual"),
        car("3", brand="Peugeot", model="208", year=2020, price_mad=150000, mileage_km=40000,
            city="Casablanca", fuel="diesel", transmission="automatic", source="facebook"),
        car("4", brand="Dacia", model="Logan", year=None, price_mad=None, mileage_km=None, city="casablanca"),
    ], T0)

    def ids(**kw):
        return sorted(r.source_id for r in storage.query(conn, CarFilter(**kw)))

    assert ids(brand="dacia") == ["1", "2", "4"]
    assert ids(brand="Dacia", model="logan") == ["1", "4"]
    assert ids(min_year=2018) == ["2", "3", "4"]  # unknown year is kept
    assert ids(max_year=2018) == ["1", "4"]
    assert ids(min_price=90000) == ["2", "3"]      # unknown price is excluded by a price filter
    assert ids(max_price=100000) == ["1"]
    assert ids(max_mileage=100000) == ["2", "3", "4"]  # unknown mileage is kept
    assert ids(city="CASABLANCA") == ["1", "3", "4"]
    assert ids(sources=("facebook",)) == ["3"]
    assert ids(fuel="diesel") == ["1", "3"]
    assert ids(transmission="automatic") == ["3"]
    assert ids(brand="Dacia", fuel="diesel", city="Casablanca") == ["1"]


def test_price_sort_puts_missing_and_floor_prices_last(conn):
    storage.upsert_cars(conn, [car("none", price_mad=None), car("one", price_mad=1),
                               car("80", price_mad=80000), car("50", price_mad=50000)], T0)
    asc = [r.source_id for r in storage.query(conn, CarFilter(sort="price_asc"))]
    assert asc[:2] == ["50", "80"] and set(asc[2:]) == {"none", "one"}
    desc = [r.source_id for r in storage.query(conn, CarFilter(sort="price_desc"))]
    assert desc[:2] == ["80", "50"] and set(desc[2:]) == {"none", "one"}


def test_other_sorts(conn):
    storage.upsert_cars(conn, [car("old", year=2010, mileage_km=200000)], T0)
    storage.upsert_cars(conn, [car("new", year=2021, mileage_km=30000)], T0 + timedelta(hours=1))
    storage.upsert_cars(conn, [car("unk")], T0 + timedelta(hours=2))

    def order(sort):
        return [r.source_id for r in storage.query(conn, CarFilter(sort=sort))]

    assert order("newest") == ["unk", "new", "old"]
    assert order("mileage_asc") == ["new", "old", "unk"]
    assert order("year_desc") == ["new", "old", "unk"]


def test_query_rejects_unknown_sort_and_show(conn):
    with pytest.raises(ValueError):
        storage.query(conn, CarFilter(sort="cheapest"))
    with pytest.raises(ValueError):
        storage.query(conn, CarFilter(show="everything"))


def test_query_limit(conn):
    storage.upsert_cars(conn, [car(str(i)) for i in range(5)], T0)
    assert len(storage.query(conn, CarFilter(), limit=3)) == 3


def test_favourites_only_and_note_roundtrip(conn):
    storage.upsert_cars(conn, [car("1"), car("2")], T0)
    rows = by_sid(conn)
    storage.set_user_status(conn, rows["1"].id, "favourite")
    assert [r.source_id for r in storage.query(conn, CarFilter(favourites_only=True))] == ["1"]
    storage.set_user_status(conn, rows["1"].id, None)
    assert storage.query(conn, CarFilter(favourites_only=True)) == []
    with pytest.raises(ValueError):
        storage.set_user_status(conn, rows["1"].id, "contacted")
    storage.set_note(conn, rows["2"].id, "  Call Thursday  ")
    assert storage.get_car(conn, rows["2"].id).note == "Call Thursday"
    storage.set_note(conn, rows["2"].id, "   ")
    assert storage.get_car(conn, rows["2"].id).note is None
    assert storage.get_car(conn, 99999) is None


def test_user_marks_survive_upsert(conn):
    storage.upsert_cars(conn, [car("1")], T0)
    cid = by_sid(conn)["1"].id
    storage.set_user_status(conn, cid, "favourite")
    storage.set_note(conn, cid, "nice")
    storage.upsert_cars(conn, [car("1", price_mad=70000)], T0 + timedelta(hours=1))
    r = storage.get_car(conn, cid)
    assert r.user_status == "favourite" and r.note == "nice"


def test_facets_counts_hidden_kinds(conn):
    storage.upsert_cars(conn, [
        car("1", brand="Dacia", model="Logan", city="Casablanca"),
        car("2", brand="Dacia", model="Sandero", city="Rabat"),
        car("3", brand="Peugeot", model="208", city="Casablanca"),
        car("4", brand="Dacia", model="Duster", title="Location voiture Dacia Duster", city="Fès"),
        car("5", brand="Renault", title="Clio pour pièces"),
    ], T0)
    storage.set_user_status(conn, storage.query(conn, CarFilter(brand="Peugeot"))[0].id, "favourite")
    f = storage.facets(conn)
    assert f["favourites"] == 1
    assert f["hidden"] == {"not_interested": 0, "rental": 1, "not_a_car": 0, "damaged": 1, "stale": 0}
    assert f["total"] == 3
    assert f["brands"] == {"Dacia": 2, "Peugeot": 1}
    assert f["models"] == {"Dacia": ["Logan", "Sandero"], "Peugeot": ["208"]}
    assert f["cities"] == ["Casablanca", "Rabat"]


def test_known_detail_ids_and_last_runs(conn):
    storage.upsert_cars(conn, [car("d", description="full text"), car("s"),
                               car("fb", source="facebook", description="x")], T0)
    assert storage.known_detail_ids(conn, "avito") == {"d"}
    assert storage.known_detail_ids(conn, "facebook") == {"fb"}
    assert storage.last_attempt(conn, "avito") is None and storage.last_success(conn, "avito") is None

    ok_run(conn, ["d", "s"], T0)
    ok_run(conn, ["d"], T0 + timedelta(hours=6), status="error")
    ok_run(conn, ["x"], T0 + timedelta(hours=1), city="rabat")
    ok_run(conn, [], T0 + timedelta(hours=2), source="facebook", status="login_required")
    assert storage.last_attempt(conn, "avito") == T0 + timedelta(hours=6)
    assert storage.last_success(conn, "avito") == T0 + timedelta(hours=1)
    assert storage.last_success(conn, "facebook") is None

    runs = {(r["source"], r["city_slug"]): r for r in storage.last_runs(conn)}
    assert set(runs) == {("avito", "casablanca"), ("avito", "rabat"), ("facebook", "casablanca")}
    cas = runs[("avito", "casablanca")]
    assert cas["status"] == "error" and cas["error"] == "boom" and cas["n_seen"] == 1
    assert cas["finished_at"] == T0 + timedelta(hours=6, minutes=1)
    assert runs[("avito", "rabat")]["n_seen"] == 1 and runs[("avito", "rabat")]["error"] is None


def test_reclassify_updates_labels_of_cars_not_seen_again(conn):
    storage.upsert_cars(conn, [car("1", description="jamais accidentée"), car("2", description="épave")], T0)
    with conn:  # labels written by older classification rules
        conn.execute("UPDATE cars SET hidden_reason='damaged' WHERE source_id='1'")
        conn.execute("UPDATE cars SET hidden_reason=NULL WHERE source_id='2'")
    assert storage.reclassify(conn) == 2
    got = {c.source_id: c.hidden_kind for c in storage.query(conn, CarFilter(show="visible"))}
    assert got == {"1": None}
    assert [c.source_id for c in storage.query(conn, CarFilter(show="damaged"))] == ["2"]
    assert storage.reclassify(conn) == 0
