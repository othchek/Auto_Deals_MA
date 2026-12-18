"""The local page (http://127.0.0.1:8766) and its JSON API."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from .. import config, pipeline, storage
from ..models import FUELS, HIDDEN_KINDS, SORTS, SOURCES, TRANSMISSIONS, USER_STATUSES, CarFilter, CarRow

WEB_DIR = Path(__file__).parent
NEW_WITHIN = timedelta(hours=24)
NOTE_MAX = 1000


class StatusBody(BaseModel):
    status: str | None = None


class NoteBody(BaseModel):
    note: str | None = None


def _http_url_or_none(url: str | None) -> str | None:
    return url if url and urlsplit(url).scheme in ("http", "https") else None


def car_json(r: CarRow, now: datetime) -> dict[str, Any]:
    d = asdict(r)
    for k, v in d.items():
        if isinstance(v, datetime):
            d[k] = v.isoformat()
    d["photos"] = [p for p in r.photos if _http_url_or_none(p)]
    d["http_url"] = _http_url_or_none(r.url)
    d["price_drop"] = r.price_drop
    d["hidden_kind"] = r.hidden_kind
    d["is_new"] = r.first_seen >= now - NEW_WITHIN
    d["low_price"] = r.price_mad is None or r.price_mad < config.PRICE_FLOOR_MAD
    return d


def run_json(r: dict) -> dict:
    return {k: v.isoformat() if isinstance(v, datetime) else v for k, v in r.items()}


def _blank(v: str | None) -> str | None:
    return v.strip() if v and v.strip() else None


def _int(name: str, v: str | None) -> int | None:
    v = _blank(v)
    if v is None:
        return None
    try:
        return int(v.replace(" ", ""))
    except ValueError:
        raise HTTPException(422, f"{name} must be a whole number, got {v!r}") from None


def _choice(name: str, v: str | None, allowed: tuple[str, ...]) -> str | None:
    v = _blank(v)
    if v is not None and v not in allowed:
        raise HTTPException(422, f"{name} must be one of {allowed}")
    return v


def _bool(v: str | None) -> bool:
    return (_blank(v) or "").lower() in ("1", "true", "yes", "on")


def create_app(db_path: Path = config.DB_PATH, scheduler: pipeline.Scheduler | None = None) -> FastAPI:
    app = FastAPI(title="Auto Deals MA")
    db_path = Path(db_path)

    @contextmanager
    def db() -> Iterator:
        conn = storage.connect(db_path)
        try:
            yield conn
        finally:
            conn.close()

    app.mount("/static", StaticFiles(directory=WEB_DIR / "static"), name="static")
    templates = Jinja2Templates(directory=WEB_DIR / "templates")

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request):
        version = int(max(p.stat().st_mtime for p in (WEB_DIR / "static").iterdir()))
        return templates.TemplateResponse(request, "index.html", {
            "version": version, "hidden_kinds": HIDDEN_KINDS, "sorts": SORTS, "fuels": FUELS,
            "boot": {"priceFloor": config.PRICE_FLOOR_MAD, "hiddenKinds": list(HIDDEN_KINDS),
                     "sorts": list(SORTS)},
        })

    @app.get("/api/cars")
    def cars(
        brand: str | None = None,
        model: str | None = None,
        min_year: str | None = None,
        max_year: str | None = None,
        min_price: str | None = None,
        max_price: str | None = None,
        max_mileage: str | None = None,
        city: str | None = None,
        source: list[str] | None = Query(None),
        fuel: str | None = None,
        transmission: str | None = None,
        favourites: str | None = None,
        show: str | None = None,
        sort: str | None = None,
    ):
        srcs = tuple(s for s in (source or []) if s) or SOURCES
        if any(s not in SOURCES for s in srcs):
            raise HTTPException(422, f"source must be among {SOURCES}")
        f = CarFilter(
            brand=_blank(brand), model=_blank(model),
            min_year=_int("min_year", min_year), max_year=_int("max_year", max_year),
            min_price=_int("min_price", min_price), max_price=_int("max_price", max_price),
            max_mileage=_int("max_mileage", max_mileage), city=_blank(city), sources=srcs,
            fuel=_choice("fuel", fuel, FUELS),
            transmission=_choice("transmission", transmission, TRANSMISSIONS),
            favourites_only=_bool(favourites),
            show=_choice("show", show, ("visible", *HIDDEN_KINDS)) or "visible",
            sort=_choice("sort", sort, SORTS) or "newest",
        )
        now = datetime.now()
        with db() as conn:
            rows = storage.query(conn, f)
        return {"cars": [car_json(r, now) for r in rows], "count": len(rows)}

    @app.get("/api/facets")
    def facets():
        with db() as conn:
            return storage.facets(conn)

    def _car_or_404(conn, car_id: int) -> CarRow:
        row = storage.get_car(conn, car_id)
        if row is None:
            raise HTTPException(404, "car not found")
        return row

    @app.post("/api/cars/{car_id}/status")
    def set_status(car_id: int, body: StatusBody):
        if body.status is not None and body.status not in USER_STATUSES:
            raise HTTPException(422, f"status must be one of {USER_STATUSES} or null")
        with db() as conn:
            _car_or_404(conn, car_id)
            storage.set_user_status(conn, car_id, body.status)
            return car_json(_car_or_404(conn, car_id), datetime.now())

    @app.post("/api/cars/{car_id}/note")
    def set_note(car_id: int, body: NoteBody):
        if body.note is not None and len(body.note.strip()) > NOTE_MAX:
            raise HTTPException(422, f"a note is limited to {NOTE_MAX} characters")
        with db() as conn:
            _car_or_404(conn, car_id)
            storage.set_note(conn, car_id, body.note)
            return car_json(_car_or_404(conn, car_id), datetime.now())

    @app.post("/api/refresh")
    def refresh():
        if scheduler is None:
            raise HTTPException(503, "no scheduler: start the page with `uv run autodeals serve`")
        return scheduler.refresh_now()

    @app.get("/api/status")
    def status():
        with db() as conn:
            runs = storage.last_runs(conn)
            fb_ok, fb_reason = pipeline.facebook_allowed(conn, datetime.now())
        fb = [r for r in runs if r["source"] == "facebook"]
        latest_fb = max(fb, key=lambda r: r["finished_at"]) if fb else None
        return {
            "runs": [run_json(r) for r in runs],
            "facebook_login_required": bool(latest_fb and latest_fb["status"] == "login_required"),
            "facebook_blocked": None if fb_ok else fb_reason,
            "running": bool(scheduler is not None and scheduler.running),
        }

    return app
