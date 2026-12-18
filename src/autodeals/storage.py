"""SQLite storage: listings, price history, scrape runs and the stale rule."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, fields
from datetime import datetime
from pathlib import Path

from . import config
from .classify import hidden_reason
from .models import HIDDEN_KINDS, SORTS, USER_STATUSES, CarFilter, CarRow, RawCar

RAW_FIELDS = [f.name for f in fields(RawCar)]
ROW_FIELDS = [f.name for f in fields(CarRow)]
_KEY = ("source", "source_id")
_DT_FIELDS = {"posted_at", "first_seen", "last_seen", "price_changed_at"}
_BOOL_FIELDS = {"first_owner", "stale"}
STALE_AFTER_RUNS = 3

SCHEMA = """
CREATE TABLE IF NOT EXISTS cars (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    source_id TEXT NOT NULL,
    city_slug TEXT NOT NULL,
    url TEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT,
    price_mad INTEGER,
    year INTEGER,
    mileage_km INTEGER,
    brand TEXT,
    model TEXT,
    fuel TEXT,
    transmission TEXT,
    body_type TEXT,
    color TEXT,
    first_owner INTEGER,
    city TEXT,
    photos TEXT NOT NULL DEFAULT '[]',
    posted_at TEXT,
    hidden_reason TEXT,
    stale INTEGER NOT NULL DEFAULT 0,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    user_status TEXT,
    note TEXT,
    prev_price INTEGER,
    price_changed_at TEXT,
    UNIQUE(source, source_id)
);
CREATE INDEX IF NOT EXISTS cars_source_city ON cars(source, city_slug);
CREATE TABLE IF NOT EXISTS price_history (
    car_id INTEGER NOT NULL,
    price INTEGER NOT NULL,
    seen_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS price_history_car ON price_history(car_id);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    city_slug TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    status TEXT NOT NULL,
    error TEXT,
    n_seen INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS runs_source_city ON runs(source, city_slug);
CREATE TABLE IF NOT EXISTS run_seen (
    run_id INTEGER NOT NULL,
    source_id TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS run_seen_run ON run_seen(run_id);
"""

# Mirrors CarRow.hidden_kind so filtering and sorting can stay in SQL.
_HIDDEN_KIND_SQL = (
    "CASE WHEN user_status = 'not_interested' THEN 'not_interested' "
    f"WHEN hidden_reason IN ({','.join(repr(k) for k in HIDDEN_KINDS)}) THEN hidden_reason "
    "WHEN stale = 1 THEN 'stale' ELSE NULL END"
)

_CHEAP = f"(price_mad IS NULL OR price_mad < {int(config.PRICE_FLOOR_MAD)})"
_ORDER_BY = {
    "newest": "first_seen DESC, id DESC",
    "price_asc": f"{_CHEAP}, price_mad ASC, id DESC",
    "price_desc": f"{_CHEAP}, price_mad DESC, id DESC",
    "mileage_asc": "mileage_km IS NULL, mileage_km ASC, id DESC",
    "year_desc": "year IS NULL, year DESC, first_seen DESC, id DESC",
}
assert set(_ORDER_BY) == set(SORTS)


@dataclass
class UpsertStats:
    new: int = 0
    updated: int = 0
    price_changes: int = 0


def connect(path: Path = config.DB_PATH) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=10000")
    conn.executescript(SCHEMA)
    return conn


def _enc(name: str, value):
    if value is None:
        return None
    if name == "photos":
        return json.dumps(value)
    if name in _DT_FIELDS:
        return value.isoformat()
    if name in _BOOL_FIELDS:
        return int(value)
    return value


def _row(r: sqlite3.Row) -> CarRow:
    d = {k: r[k] for k in ROW_FIELDS}
    d["photos"] = json.loads(d["photos"] or "[]")
    for k in _DT_FIELDS:
        if d[k]:
            d[k] = datetime.fromisoformat(d[k])
    for k in _BOOL_FIELDS:
        if d[k] is not None:
            d[k] = bool(d[k])
    return CarRow(**d)


def _is_empty(name: str, value) -> bool:
    return value is None or (name == "photos" and not value) or (isinstance(value, str) and not value.strip())


def upsert_cars(conn: sqlite3.Connection, cars: list[RawCar], now: datetime) -> UpsertStats:
    """Insert or merge cars. A known value is never overwritten with None/empty (search cards carry
    less than detail pages); `hidden_reason` is recomputed on the merged row, never taken from the scraper."""
    stats = UpsertStats()
    ts = now.isoformat()
    with conn:
        for car in cars:
            existing = conn.execute(
                "SELECT * FROM cars WHERE source=? AND source_id=?", (car.source, car.source_id)
            ).fetchone()
            if existing is None:
                merged = RawCar(**{n: getattr(car, n) for n in RAW_FIELDS})
                merged.hidden_reason = hidden_reason(merged)
                cols = RAW_FIELDS + ["first_seen", "last_seen"]
                vals = [_enc(n, getattr(merged, n)) for n in RAW_FIELDS] + [ts, ts]
                vals[cols.index("photos")] = vals[cols.index("photos")] or "[]"
                cur = conn.execute(
                    f"INSERT INTO cars ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", vals
                )
                if car.price_mad is not None:
                    conn.execute("INSERT INTO price_history VALUES (?,?,?)",
                                 (cur.lastrowid, car.price_mad, ts))
                stats.new += 1
                continue

            stats.updated += 1
            old = _row(existing)
            merged_vals = {n: getattr(old, n) for n in RAW_FIELDS}
            for n in RAW_FIELDS:
                if n in _KEY or n == "hidden_reason":
                    continue
                v = getattr(car, n)
                if not _is_empty(n, v):
                    merged_vals[n] = v
            merged = RawCar(**merged_vals)
            merged.hidden_reason = hidden_reason(merged)
            sets = [f"{n}=?" for n in RAW_FIELDS if n not in _KEY]
            vals = [_enc(n, getattr(merged, n)) for n in RAW_FIELDS if n not in _KEY]
            old_price, new_price = old.price_mad, car.price_mad
            if new_price is not None and new_price != old_price:
                conn.execute("INSERT INTO price_history VALUES (?,?,?)", (old.id, new_price, ts))
                if old_price is not None:
                    sets += ["prev_price=?", "price_changed_at=?"]
                    vals += [old_price, ts]
                    stats.price_changes += 1
            sets.append("last_seen=?")
            vals.append(ts)
            conn.execute(f"UPDATE cars SET {','.join(sets)} WHERE id=?", vals + [old.id])
    return stats


def reclassify(conn: sqlite3.Connection) -> int:
    """Recompute `hidden_reason` for every stored car (the rules may have changed since it was last seen).
    Returns how many labels changed."""
    changed = []
    for r in conn.execute("SELECT * FROM cars").fetchall():
        old = _row(r)
        new = hidden_reason(RawCar(**{n: getattr(old, n) for n in RAW_FIELDS}))
        if new != old.hidden_reason:
            changed.append((new, old.id))
    with conn:
        conn.executemany("UPDATE cars SET hidden_reason=? WHERE id=?", changed)
    return len(changed)


def record_run(conn: sqlite3.Connection, *, source: str, city_slug: str, started_at: datetime,
               finished_at: datetime, status: str, error: str | None, seen_ids: list[str]) -> None:
    """Store a run of one (source, city). After an "ok" run, a car of that (source, city) is stale iff it
    is absent from all of the last STALE_AFTER_RUNS ok runs. Non-ok runs change nothing."""
    seen = sorted(set(seen_ids))
    with conn:
        cur = conn.execute(
            "INSERT INTO runs (source, city_slug, started_at, finished_at, status, error, n_seen)"
            " VALUES (?,?,?,?,?,?,?)",
            (source, city_slug, started_at.isoformat(), finished_at.isoformat(), status, error, len(seen)),
        )
        run_id = cur.lastrowid
        conn.executemany("INSERT INTO run_seen VALUES (?,?)", [(run_id, s) for s in seen])
        if status != "ok":
            return
        recent = [r[0] for r in conn.execute(
            "SELECT id FROM runs WHERE source=? AND city_slug=? AND status='ok' ORDER BY id DESC LIMIT ?",
            (source, city_slug, STALE_AFTER_RUNS),
        )]
        if len(recent) < STALE_AFTER_RUNS:
            conn.execute(
                "UPDATE cars SET stale=0 WHERE source=? AND city_slug=?"
                " AND source_id IN (SELECT source_id FROM run_seen WHERE run_id=?)",
                (source, city_slug, run_id),
            )
            return
        marks = ",".join("?" * len(recent))
        conn.execute(
            "UPDATE cars SET stale = (source_id NOT IN"
            f" (SELECT source_id FROM run_seen WHERE run_id IN ({marks})))"
            " WHERE source=? AND city_slug=?",
            (*recent, source, city_slug),
        )


def known_detail_ids(conn: sqlite3.Connection, source: str) -> set[str]:
    """Source ids that already have detail data (a description): scrapers skip their detail page."""
    rows = conn.execute(
        "SELECT source_id FROM cars WHERE source=? AND description IS NOT NULL AND description != ''",
        (source,),
    )
    return {r[0] for r in rows}


def _latest_start(conn: sqlite3.Connection, source: str, ok_only: bool) -> datetime | None:
    sql = "SELECT MAX(started_at) FROM runs WHERE source=?" + (" AND status='ok'" if ok_only else "")
    (v,) = conn.execute(sql, (source,)).fetchone()
    return datetime.fromisoformat(v) if v else None


def last_attempt(conn: sqlite3.Connection, source: str) -> datetime | None:
    """Start time of the latest run of `source`, whatever its status."""
    return _latest_start(conn, source, ok_only=False)


def last_success(conn: sqlite3.Connection, source: str) -> datetime | None:
    """Start time of the latest "ok" run of `source`."""
    return _latest_start(conn, source, ok_only=True)


def last_runs(conn: sqlite3.Connection) -> list[dict]:
    """The latest run per (source, city_slug)."""
    rows = conn.execute(
        "SELECT * FROM runs WHERE id IN (SELECT MAX(id) FROM runs GROUP BY source, city_slug)"
        " ORDER BY source, city_slug"
    ).fetchall()
    return [
        {"source": r["source"], "city_slug": r["city_slug"],
         "started_at": datetime.fromisoformat(r["started_at"]),
         "finished_at": datetime.fromisoformat(r["finished_at"]),
         "status": r["status"], "error": r["error"], "n_seen": r["n_seen"]}
        for r in rows
    ]


def query(conn: sqlite3.Connection, f: CarFilter, limit: int | None = None) -> list[CarRow]:
    """Cars matching `f`. Unknown year / mileage never exclude a car; a price filter excludes unknown prices.
    Raises ValueError on an unknown `sort` or `show`."""
    if f.sort not in _ORDER_BY:
        raise ValueError(f"sort must be one of {SORTS}")
    if f.show != "visible" and f.show not in HIDDEN_KINDS:
        raise ValueError(f"show must be 'visible' or one of {HIDDEN_KINDS}")
    where: list[str] = []
    args: list = []
    if f.show == "visible":
        where.append(f"({_HIDDEN_KIND_SQL}) IS NULL")
    else:
        where.append(f"({_HIDDEN_KIND_SQL}) = ?")
        args.append(f.show)
    for col, val in (("brand", f.brand), ("model", f.model), ("city", f.city)):
        if val:
            where.append(f"{col} = ? COLLATE NOCASE")
            args.append(val)
    for col, val in (("fuel", f.fuel), ("transmission", f.transmission)):
        if val:
            where.append(f"{col} = ?")
            args.append(val)
    if f.min_year is not None:
        where.append("(year IS NULL OR year >= ?)")
        args.append(f.min_year)
    if f.max_year is not None:
        where.append("(year IS NULL OR year <= ?)")
        args.append(f.max_year)
    if f.max_mileage is not None:
        where.append("(mileage_km IS NULL OR mileage_km <= ?)")
        args.append(f.max_mileage)
    if f.min_price is not None:
        where.append("price_mad >= ?")
        args.append(f.min_price)
    if f.max_price is not None:
        where.append("price_mad <= ?")
        args.append(f.max_price)
    where.append(f"source IN ({','.join('?' * len(f.sources))})" if f.sources else "0")
    args.extend(f.sources)
    if f.favourites_only:
        where.append("user_status = 'favourite'")
    sql = f"SELECT * FROM cars WHERE {' AND '.join(where)} ORDER BY {_ORDER_BY[f.sort]} LIMIT ?"
    return [_row(r) for r in conn.execute(sql, (*args, -1 if limit is None else limit))]  # -1: no limit


def facets(conn: sqlite3.Connection) -> dict:
    """Choices for the page's selects, from visible cars, plus how many cars each hidden kind holds."""
    visible = f"({_HIDDEN_KIND_SQL}) IS NULL"
    brands = {r[0]: r[1] for r in conn.execute(
        f"SELECT brand, COUNT(*) FROM cars WHERE {visible} AND brand IS NOT NULL"
        " GROUP BY brand ORDER BY brand"
    )}
    models: dict[str, list[str]] = {}
    for b, m in conn.execute(
        f"SELECT DISTINCT brand, model FROM cars WHERE {visible} AND brand IS NOT NULL AND model IS NOT NULL"
        " ORDER BY brand, model"
    ):
        models.setdefault(b, []).append(m)
    cities = [r[0] for r in conn.execute(
        f"SELECT DISTINCT city FROM cars WHERE {visible} AND city IS NOT NULL ORDER BY city"
    )]
    hidden = {k: 0 for k in HIDDEN_KINDS}
    for kind, n in conn.execute(f"SELECT {_HIDDEN_KIND_SQL} AS k, COUNT(*) FROM cars GROUP BY k"):
        if kind is not None:
            hidden[kind] = n
    (total,) = conn.execute(f"SELECT COUNT(*) FROM cars WHERE {visible}").fetchone()
    (favs,) = conn.execute(
        f"SELECT COUNT(*) FROM cars WHERE {visible} AND user_status='favourite'"
    ).fetchone()
    return {"brands": brands, "models": models, "cities": cities, "hidden": hidden, "total": total,
            "favourites": favs}


def get_car(conn: sqlite3.Connection, car_id: int) -> CarRow | None:
    r = conn.execute("SELECT * FROM cars WHERE id=?", (car_id,)).fetchone()
    return _row(r) if r else None


def set_user_status(conn: sqlite3.Connection, car_id: int, status: str | None) -> None:
    """`status` is one of USER_STATUSES, or None to clear it."""
    if status is not None and status not in USER_STATUSES:
        raise ValueError(f"status must be one of {USER_STATUSES} or None")
    with conn:
        conn.execute("UPDATE cars SET user_status=? WHERE id=?", (status, car_id))


def set_note(conn: sqlite3.Connection, car_id: int, note: str | None) -> None:
    """Blank or None clears the note."""
    note = (note or "").strip() or None
    with conn:
        conn.execute("UPDATE cars SET note=? WHERE id=?", (note, car_id))


def price_history(conn: sqlite3.Connection, car_id: int) -> list[tuple[datetime, int]]:
    rows = conn.execute(
        "SELECT seen_at, price FROM price_history WHERE car_id=? ORDER BY seen_at, rowid", (car_id,)
    )
    return [(datetime.fromisoformat(r[0]), r[1]) for r in rows]
