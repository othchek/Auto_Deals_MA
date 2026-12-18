"""Facebook Marketplace car ads, read through the user's own logged-in browser profile.

Data sources inside a page (best knowledge, to verify against a real page):
- `<script type="application/json">` blobs (Relay preloads). Search results are dicts carrying
  `marketplace_listing_title` (+ `custom_title`, `listing_price.amount`,
  `location.reverse_geocode.city_page.display_name`, `custom_sub_titles_with_rendering_flags[].subtitle`
  such as "180K km", `primary_listing_photo.image.uri`, `is_sold`). The item page has
  `marketplace_product_details_page.target` with `redacted_description.text`, `vehicle_odometer_data`
  {value, unit: KILOMETERS|MILES}, `vehicle_transmission_type`, `vehicle_fuel_type`,
  `vehicle_exterior_color`, `vehicle_make_display_name`, `vehicle_model_display_name`, `listing_photos`.
- Results loaded by scrolling arrive as `/api/graphql/` responses. The real page source captures
  them and appends each JSON document to the page as another application/json script, so they
  parse like the preloads.
- DOM cards `<a href="/marketplace/item/<id>/...">` are a last resort. Real vehicle cards (checked
  Dec 2026) carry only `[badge] / price / location`, no title; older layouts had
  `[badge] / price / [old price] / title / location / [mileage]`.
- Checked Dec 2026: the mileage subtitle is usually empty and the item page's vehicle_* fields are
  often null (sellers list cars as general items), so year and mileage often come from the text.

Never automates the login: `login_interactive` opens a visible browser and the user logs in by hand.
"""
from __future__ import annotations

import json
import logging
import random
import re
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Protocol

from .. import config, parsing
from ..models import RawCar, ScrapeResult

log = logging.getLogger(__name__)

HOME_URL = "https://www.facebook.com/"
ITEM_URL = "https://www.facebook.com/marketplace/item/{}/"
SEARCH_SCROLLS = 4
DELAY = (2.0, 6.0)
KM_PER_MILE = 1.609344

_ITEM_ID = re.compile(r"/marketplace/item/(\d+)")
_JSON_BLOB = re.compile(r'<script type="application/json"[^>]*>(.*?)</script>', re.S)
# subtrees holding listings that are not search results
_SKIP_KEYS = ("marketplace_rentals_map_view_stories", "marketplace_home_feed")
_WALL_URL_PARTS = ("/login", "/checkpoint", "two_step_verification", "two_factor", "/recover")
_FINAL_URL = re.compile(r"<!-- autodeals-final-url: (\S*) -->")
_BADGES = {"just listed", "annonce récente", "nouveau", "new", "prix réduit", "price dropped"}
_SOLD_BADGES = {"sold", "vendu", "vendue", "مباع"}
_PRICE_LINE = re.compile(r"^(?:(?:mad|dhs?)\s*)?(\d[\d\s.,  ]*)(?:\s*(?:mad|dhs?))?$", re.I)
_FREE_LINE = re.compile(r"^(?:free|gratuit|gratuite|مجاني|مجانا)$", re.I)
_MILEAGE_LINE = re.compile(r"^\d[\d\s.,]*\s*k?\s*(?:km|miles?|mi)$", re.I)

_FUELS = {"GASOLINE": "gasoline", "PETROL": "gasoline", "DIESEL": "diesel", "HYBRID": "hybrid",
          "PLUGIN_HYBRID": "hybrid", "PLUG_IN_HYBRID": "hybrid", "ELECTRIC": "electric", "LPG": "lpg"}
_TRANSMISSIONS = {"AUTOMATIC": "automatic", "MANUAL": "manual"}


def search_url(city: str) -> str:
    return (
        f"https://www.facebook.com/marketplace/{city}/vehicles?sortBy=creation_time_descend"
        "&topLevelVehicleType=car&minPrice=10000&exact=false"
    )


# ---------- page source ----------

class PageSource(Protocol):
    def get(self, url: str, scrolls: int = 0) -> str: ...
    def close(self) -> None: ...


def _tag_final_url(html: str, url: str) -> str:
    """The real page source prefixes each page with the URL the browser ended on, so a redirect to
    /login or /checkpoint is seen by `is_login_wall` even when the page itself looks harmless."""
    return f"<!-- autodeals-final-url: {url} -->\n{html}"


def _append_xhr(html: str, bodies: list[str]) -> str:
    """Append each JSON document of the captured GraphQL bodies (one per line) as a JSON script."""
    extra = []
    for body in bodies:
        for line in body.splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                doc = json.loads(line)
            except ValueError:
                continue
            text = json.dumps(doc, ensure_ascii=False).replace("</", "<\\/")
            extra.append(f'<script type="application/json" data-autodeals-xhr="1">{text}</script>')
    return html + "\n".join(extra)


def _start_playwright():
    from playwright.sync_api import sync_playwright

    return sync_playwright().start()


class _PlaywrightSource:
    """Headless persistent context on the user's profile, started on first use."""

    def __init__(self, profile_dir: Path, sleep: Callable[[float], None]):
        self.profile_dir = Path(profile_dir)
        self.sleep = sleep
        self._pw = None
        self._ctx = None
        self._page = None
        self._responses: list = []

    def _on_response(self, response) -> None:
        if "/api/graphql" in (response.url or ""):
            self._responses.append(response)

    def _start(self) -> None:
        self._pw = _start_playwright()
        try:
            self._ctx = self._pw.chromium.launch_persistent_context(
                str(self.profile_dir), headless=True, locale="fr-FR", viewport={"width": 1366, "height": 900}
            )
        except Exception:
            self._pw.stop()
            self._pw = None
            raise
        self._page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
        self._page.on("response", self._on_response)

    def get(self, url: str, scrolls: int = 0) -> str:
        if self._page is None:
            self._start()
        self._responses = []
        self._page.goto(url, wait_until="domcontentloaded", timeout=45_000)
        self.sleep(random.uniform(3, 5))
        for _ in range(scrolls):
            self._page.mouse.wheel(0, random.randint(1800, 3000))
            self.sleep(random.uniform(2, 4))
        bodies = []
        for r in self._responses:  # read after scrolling, not inside the event handler
            try:
                bodies.append(r.text())
            except Exception as e:
                log.debug("could not read a GraphQL response: %s", e)
        self._responses = []
        return _tag_final_url(_append_xhr(self._page.content(), bodies), self._page.url)

    def close(self) -> None:
        ctx, pw = self._ctx, self._pw
        self._ctx = self._pw = self._page = None
        if ctx is not None:
            try:
                ctx.close()
            except Exception as e:
                log.warning("closing the Facebook browser failed: %s", e)
        if pw is not None:
            try:
                pw.stop()
            except Exception as e:
                log.warning("stopping Playwright failed: %s", e)


def login_interactive(profile_dir: Path = config.PROFILE_DIR) -> None:
    """Open a visible browser on the profile at facebook.com; the user logs in by hand and closes it."""
    profile_dir = Path(profile_dir)
    profile_dir.mkdir(parents=True, exist_ok=True)
    pw = _start_playwright()
    try:
        ctx = pw.chromium.launch_persistent_context(str(profile_dir), headless=False)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(HOME_URL)
            print("Log in to Facebook in the browser window, then close the window. The session stays in",
                  profile_dir)
            while ctx.pages:
                try:
                    ctx.pages[0].wait_for_event("close", timeout=0)
                except Exception:  # the whole browser went away
                    break
        finally:
            try:
                ctx.close()
            except Exception:
                pass
    finally:
        pw.stop()


# ---------- parsing ----------

def is_login_wall(html: str) -> bool:
    m = _FINAL_URL.search(html[:500])
    if m and any(p in m.group(1) for p in _WALL_URL_PARTS):
        return True
    return '"USER_ID":"0"' in html or 'name="pass"' in html


def _blobs(html: str) -> Iterator[object]:
    for b in _JSON_BLOB.findall(html):
        if "marketplace" not in b:
            continue
        try:
            yield json.loads(b)
        except ValueError:
            continue


def _listing_dicts(o, skip: tuple[str, ...] = _SKIP_KEYS) -> Iterator[dict]:
    if isinstance(o, dict):
        if "marketplace_listing_title" in o and o.get("id"):
            yield o
            return
        for k, v in o.items():
            if k not in skip:
                yield from _listing_dicts(v, skip)
    elif isinstance(o, list):
        for v in o:
            yield from _listing_dicts(v, skip)


def _detail_targets(o) -> Iterator[dict]:
    if isinstance(o, dict):
        pdp = o.get("marketplace_product_details_page")
        if isinstance(pdp, dict) and isinstance(pdp.get("target"), dict):
            yield pdp["target"]
        for v in o.values():
            yield from _detail_targets(v)
    elif isinstance(o, list):
        for v in o:
            yield from _detail_targets(v)


def _is_price_line(s: str) -> bool:
    s = s.strip()
    return bool(_FREE_LINE.match(s)) or (bool(_PRICE_LINE.match(s)) and bool(re.search(r"mad|dh", s, re.I)))


def _price_text(s: str | None) -> int | None:
    if not s or not _is_price_line(s) or _FREE_LINE.match(s.strip()):
        return None
    v = re.sub(r"[.,]\d{2}$", "", _PRICE_LINE.match(s.strip()).group(1).strip())
    digits = re.sub(r"\D", "", v)
    return (int(digits) or None) if digits else None


def _price(d: dict) -> int | None:
    amount = (d.get("listing_price") or {}).get("amount")
    if amount is None:
        amount = _price_text((d.get("listing_price") or {}).get("formatted_amount"))
    try:
        v = int(float(amount))
    except (TypeError, ValueError):
        return None
    return v or None  # MAD0 = price on request


def _city(d: dict) -> str | None:
    rg = (d.get("location") or {}).get("reverse_geocode") or {}
    name = (rg.get("city_page") or {}).get("display_name") or rg.get("city")
    return parsing.normalize_city(name.split(",")[0]) if name else None


def _photos(d: dict) -> list[str]:
    out = []
    p = ((d.get("primary_listing_photo") or {}).get("image") or {}).get("uri")
    if p:
        out.append(p)
    for ph in d.get("listing_photos") or []:
        uri = ((ph or {}).get("image") or {}).get("uri")
        if uri and uri not in out:
            out.append(uri)
    return out


def _subtitle_mileage(d: dict) -> int | None:
    for s in d.get("custom_sub_titles_with_rendering_flags") or []:
        km = _mileage_text((s or {}).get("subtitle"))
        if km is not None:
            return km
    return None


def _mileage_text(text: str | None) -> int | None:
    if not text:
        return None
    m = re.match(r"^\s*(\d[\d\s.,]*)\s*(k)?\s*(miles?|mi)\s*$", text, re.I)
    if m:  # "120K miles"
        n = int(re.sub(r"\D", "", m.group(1))) * (1000 if m.group(2) else 1)
        return round(n * KM_PER_MILE)
    return parsing.parse_mileage(text)


def _with_text_hints(car: RawCar, extra_title: str | None = None) -> RawCar:
    """Fill what the title / description say about values still unknown."""
    title_blob = " ".join(x for x in (extra_title, car.title) if x)
    blob = " ".join(x for x in (title_blob, car.description) if x)
    brand, model = car.brand, car.model
    if brand is None:
        brand, m = parsing.parse_brand_and_model(extra_title) if extra_title else (None, None)
        if brand is None:
            brand, m = parsing.parse_brand_and_model(car.title)
        model = model or m
    return replace(
        car,
        year=car.year or parsing.parse_year(title_blob) or parsing.parse_year(car.description),
        mileage_km=car.mileage_km if car.mileage_km is not None else parsing.parse_mileage(blob),
        brand=brand,
        model=model,
        fuel=car.fuel or parsing.parse_fuel(blob),
        transmission=car.transmission or parsing.parse_transmission(blob),
        body_type=car.body_type or parsing.parse_body_type(title_blob),
    )


def _one_line(text: str | None) -> str:
    return " ".join((text or "").split())


def _from_json(d: dict, city_slug: str) -> RawCar:
    ts = d.get("creation_time")
    car = RawCar(
        source="facebook",
        source_id=str(d["id"]),
        city_slug=city_slug,
        url=ITEM_URL.format(d["id"]),
        title=_one_line(d.get("marketplace_listing_title") or d.get("custom_title")),
        price_mad=_price(d),
        mileage_km=_subtitle_mileage(d),
        city=_city(d),
        photos=_photos(d),
        posted_at=datetime.fromtimestamp(ts) if isinstance(ts, (int, float)) else None,
    )
    return _with_text_hints(car, d.get("custom_title"))


def _from_card(item_id: str, lines: list[str], img: str | None, city_slug: str) -> RawCar | None:
    if any(x.strip().lower() in _SOLD_BADGES for x in lines):
        return None
    lines = [x for x in lines if x.strip().lower() not in _BADGES]
    price = None
    i = next((i for i, x in enumerate(lines[:2]) if _is_price_line(x)), None)
    if i is not None:
        lines = lines[i:]
        price = _price_text(lines.pop(0))
        if lines and _is_price_line(lines[0]):  # struck-through old price; "Free" then a real figure
            old = _price_text(lines.pop(0))
            price = price or old
    mileage = None
    if len(lines) > 1 and _MILEAGE_LINE.match(lines[-1].strip()):
        mileage = _mileage_text(lines.pop())
    if not lines:
        return None
    if len(lines) == 1 and price is not None:  # real vehicle cards: price then location, no title
        title, location = "", lines[0]
    else:
        title = " ".join(lines[:-1]) if len(lines) > 1 else lines[0]
        location = lines[-1] if len(lines) > 1 else None
    city = parsing.normalize_city(location.split(",")[0]) if location else None
    car = RawCar(
        source="facebook",
        source_id=item_id,
        city_slug=city_slug,
        url=ITEM_URL.format(item_id),
        title=title,
        price_mad=price,
        mileage_km=mileage,
        city=city,
        photos=[img] if img else [],
    )
    return _with_text_hints(car)


def parse_search(html: str, city: str) -> list[RawCar] | None:
    """Unsold cars on a search page; [] when the page holds marketplace data but no listing;
    None when it is not a marketplace page at all."""
    out: dict[str, RawCar] = {}
    sold: set[str] = set()
    has_marketplace_json = False
    for blob in _blobs(html):
        has_marketplace_json = True
        for d in _listing_dicts(blob):
            sid = str(d["id"])
            if d.get("is_sold"):
                sold.add(sid)
            elif sid not in out and sid not in sold:
                out[sid] = _from_json(d, city)
    from selectolax.lexbor import LexborHTMLParser

    anchors = LexborHTMLParser(html).css('a[href*="/marketplace/item/"]')
    for a in anchors:
        m = _ITEM_ID.search(a.attributes.get("href") or "")
        if not m or m.group(1) in out or m.group(1) in sold:
            continue
        img = a.css_first("img")
        lines = [x.strip() for x in a.text(separator="\n", strip=True).split("\n") if x.strip()]
        card = _from_card(m.group(1), lines, img.attributes.get("src") if img else None, city)
        if card:
            out[card.source_id] = card
        else:
            sold.add(m.group(1))
    if not out and not has_marketplace_json and not anchors:
        return None
    return list(out.values())


def _odometer_km(d: dict) -> int | None:
    odo = d.get("vehicle_odometer_data") or {}
    try:
        value = float(odo.get("value"))
    except (TypeError, ValueError):
        return None
    unit = str(odo.get("unit") or "KILOMETERS").upper()
    return round(value * KM_PER_MILE) if unit.startswith("MILE") else round(value)


def _item_fields(html: str, source_id: str) -> dict:
    merged: dict = {}
    for blob in _blobs(html):
        for d in _listing_dicts(blob):
            if str(d.get("id")) == source_id:
                merged.update({k: v for k, v in d.items() if v not in (None, [], {})})
    for blob in _blobs(html):  # photos/description may sit in a sibling blob that has no title key
        for t in _detail_targets(blob):
            if str(t.get("id")) == source_id:
                for k, v in t.items():
                    if v not in (None, [], {}) and k not in merged:
                        merged[k] = v
    return merged


def parse_item(html: str, car: RawCar) -> RawCar:
    """`car` completed with its item page; unknown values keep the search card's."""
    d = _item_fields(html, car.source_id)
    if not d:
        return car
    make = d.get("vehicle_make_display_name")
    brand = (parsing.parse_brand_and_model(f" {make} ")[0] or str(make).strip()) if make else None
    color = d.get("vehicle_exterior_color")
    photos = [u for ph in d.get("listing_photos") or [] if (u := ((ph or {}).get("image") or {}).get("uri"))]
    updated = replace(
        car,
        title=_one_line(d.get("marketplace_listing_title")) or car.title,
        description=((d.get("redacted_description") or {}).get("text") or car.description),
        price_mad=_price(d) or car.price_mad,
        mileage_km=_odometer_km(d) if _odometer_km(d) is not None else car.mileage_km,
        brand=brand or car.brand,
        model=(d.get("vehicle_model_display_name") or "").strip() or car.model,
        fuel=_FUELS.get(str(d.get("vehicle_fuel_type") or "").upper()) or car.fuel,
        transmission=(
            _TRANSMISSIONS.get(str(d.get("vehicle_transmission_type") or "").upper()) or car.transmission
        ),
        color=str(color).strip().capitalize() if color else car.color,
        city=_city(d) or car.city,
        photos=photos or car.photos,
    )
    if d.get("vehicle_fuel_type") and updated.fuel is None:
        updated = replace(updated, fuel="other")
    return _with_text_hints(updated)


def _is_sold_on_item(html: str, source_id: str) -> bool:
    return bool(_item_fields(html, source_id).get("is_sold"))


# ---------- scraper ----------

class FacebookScraper:
    source = "facebook"

    def __init__(
        self,
        *,
        known_ids: set[str] | frozenset[str] = frozenset(),
        max_details: int = config.FACEBOOK_MAX_DETAILS,
        per_area: int | None = None,
        profile_dir: Path = config.PROFILE_DIR,
        browser: PageSource | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.known_ids = frozenset(known_ids)
        self.max_details = max_details
        self.per_area = per_area
        self.profile_dir = Path(profile_dir)
        self.browser = browser
        self.sleep = sleep
        self.details_used = 0
        self._requests = 0
        self._closed = False

    def _get(self, url: str, scrolls: int = 0) -> str:
        if self._requests:
            self.sleep(random.uniform(*DELAY))
        self._requests += 1
        if self.browser is None:
            self.browser = _PlaywrightSource(self.profile_dir, self.sleep)
        return self.browser.get(url, scrolls)

    def scrape(self, city: str) -> ScrapeResult:
        if self.browser is None and not self.profile_dir.exists():
            hint = f'no browser profile at {self.profile_dir}: run "uv run autodeals login-facebook"'
            return ScrapeResult([], "login_required", hint)
        found: dict[str, RawCar] = {}
        try:
            url = search_url(city)
            html = self._get(url, SEARCH_SCROLLS)
            if is_login_wall(html):
                return ScrapeResult([], "login_required", f"Facebook login wall on {url}")
            cars = parse_search(html, city)
            if not cars:
                what = "not recognised" if cars is None else "had no listings"
                return ScrapeResult([], "error", f"Facebook search page {what} ({url})")
            found = {c.source_id: c for c in cars}
            share = min(self.per_area or self.max_details, self.max_details - self.details_used)
            new = [c for c in found.values() if c.source_id not in self.known_ids]
            # cards with no title (real vehicle cards) or no mileage gain most from their item page
            new.sort(key=lambda c: (bool(c.title), c.mileage_km is not None))
            todo = new[: max(0, share)]
            for c in todo:
                self.details_used += 1
                html = self._get(c.url)
                if is_login_wall(html):
                    msg = f"Facebook login wall on {c.url}"
                    return ScrapeResult(list(found.values()), "login_required", msg)
                if _is_sold_on_item(html, c.source_id):
                    del found[c.source_id]
                    continue
                found[c.source_id] = parse_item(html, c)
        except Exception as e:
            return ScrapeResult(list(found.values()), "error", f"{type(e).__name__}: {e}")
        return ScrapeResult(list(found.values()), "ok")

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self.browser is not None:
            self.browser.close()
