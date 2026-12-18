"""Avito.ma car ads.

Data sources inside a page:
- `<script id="__NEXT_DATA__">` (Next.js). Search: `componentProps.facetedSearchResponse.ads.details[]`
  (title, price.withoutCurrency, params.secondary [regdate, mileage_exact, bv, fuel], media, location,
  listTime) plus `componentProps.ads.ads[]` for each ad's link. Detail: `componentProps.adInfo.ad`
  (subject, params.primary [brand, model, first_owner, ...] / secondary, images, location, listTime).
- Fallback when that JSON is missing: the rendered result cards, `<a href="..._<id>.htm">` whose text
  lines are `title / [badges] / year / "60,000 km" / gearbox / fuel / price ("285 000" "DH" or
  "Prix non spécifié") / [monthly payment] / city / "il y a ..." / seller`.
"""
from __future__ import annotations

import json
import logging
import random
import re
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from urllib.parse import urlsplit

import httpx

from .. import config, parsing
from ..models import RawCar, ScrapeResult

log = logging.getLogger(__name__)

BASE = "https://www.avito.ma"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
)
MAX_DETAILS_PER_CITY = 40
DELAY = (1.0, 3.0)

_NEXT_DATA = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)
_AD_ID = re.compile(r"_(\d{6,})\.htm")
_NOSCRIPT = re.compile(r"<noscript>.*?</noscript>", re.S | re.I)
_YEAR_LINE = re.compile(r"^(19[7-9]\d|20[0-4]\d)$")
_NO_PRICE = re.compile(r"prix non sp[ée]cifi[ée]|demander le prix|prix [àa] d[ée]battre", re.I)

# Avito's "Type de motorisation" values -> models.FUELS
_FUELS = {"diesel": "diesel", "essence": "gasoline", "hybride": "hybrid", "electrique": "electric",
          "électrique": "electric", "lpg": "lpg", "gpl": "lpg"}


def search_url(city: str, page: int) -> str:
    url = f"{BASE}/fr/{city}/voitures-à_vendre"
    return url if page <= 1 else f"{url}?o={page}"


# ---------- small helpers ----------

def _next_data(html: str) -> dict | None:
    m = _NEXT_DATA.search(html)
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except ValueError:
        return None


def _component_props(html: str) -> dict | None:
    data = _next_data(html)
    try:
        cp = data["props"]["pageProps"]["componentProps"]  # type: ignore[index]
    except (TypeError, KeyError):
        return None
    return cp if isinstance(cp, dict) else None


def _int(v) -> int | None:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def _local_naive(iso: str | None) -> datetime | None:
    if not iso:
        return None
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone().replace(tzinfo=None)


def _params(ad: dict) -> dict[str, object]:
    """Every param of an ad as {key: value}. Search JSON uses id/textValue/numericValue,
    detail JSON uses key/value."""
    out: dict[str, object] = {}
    params = ad.get("params") or {}
    groups = params.values() if isinstance(params, dict) else [params]
    for group in groups:
        for p in group or []:
            if not isinstance(p, dict):
                continue
            key = p.get("id", p.get("key"))
            for k in ("numericValue", "textValue", "booleanValue", "value"):
                if k in p and p[k] is not None:
                    out[str(key)] = p[k]
                    break
    return out


def _fuel(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    key = text.lower()
    return _FUELS.get(key) or parsing.parse_fuel(text) or "other"


def _first_owner(value) -> bool | None:
    if value is None:
        return None
    v = str(value).strip().lower()
    if v in ("oui", "yes", "true", "1"):
        return True
    if v in ("non", "no", "false", "0"):
        return False
    return None


def _brand_model(title: str, brand_param, model_param) -> tuple[str | None, str | None]:
    title_brand, title_model = parsing.parse_brand_and_model(title)
    brand = None
    if brand_param:
        brand = parsing.parse_brand_and_model(f" {brand_param} ")[0] or str(brand_param).strip()
    return brand or title_brand, (str(model_param).strip() if model_param else None) or title_model


def _photos(ad: dict) -> list[str]:
    media = ad.get("media") or {}
    out: list[str] = []
    raw = (media.get("media") or {}).get("images") if isinstance(media, dict) else None
    for img in raw or ad.get("images") or []:
        uri = img if isinstance(img, str) else ((img or {}).get("paths") or {}).get("standard")
        if uri and uri not in out:
            out.append(uri)
    if not out:
        default = media.get("defaultImage") if isinstance(media, dict) else None
        default = default or ad.get("defaultImage")
        uri = default if isinstance(default, str) else ((default or {}).get("paths") or {}).get("standard")
        if uri:
            out.append(uri)
    return out


def _city(ad: dict) -> str | None:
    """City as the ad states it, spelled like the Facebook scraper spells it (parsing.normalize_city)."""
    loc = ad.get("location")
    name = loc if isinstance(loc, str) else ((loc or {}).get("city") or {}).get("name")
    return parsing.normalize_city(name) if name else None


def _price(ad: dict) -> int | None:
    price = ad.get("price") or {}
    v = _int(price.get("withoutCurrency", price.get("value")))
    return v or None  # 0 / missing = "Prix non spécifié"


def _from_json(ad: dict, city_slug: str, href: str | None) -> RawCar:
    list_id = str(ad["listId"])
    title = (ad.get("title") or ad.get("subject") or "").strip()
    description = ad.get("description") or None
    p = _params(ad)
    brand, model = _brand_model(title, p.get("brand"), p.get("model"))
    mileage = _int(p.get("mileage_exact"))
    if mileage is None and p.get("mileage") is not None:
        mileage = parsing.parse_mileage(f"{p['mileage']} km")
    color = p.get("color") or p.get("couleur")
    return RawCar(
        source="avito",
        source_id=list_id,
        city_slug=city_slug,
        url=href or ((ad.get("friendlyUrl") or {}).get("url")) or f"{BASE}/vi/{list_id}.htm",
        title=title,
        description=description,
        price_mad=_price(ad),
        year=_int(p.get("regdate")) or parsing.parse_year(title),
        mileage_km=mileage,
        brand=brand,
        model=model,
        fuel=_fuel(p.get("fuel")) or parsing.parse_fuel(title),
        transmission=parsing.parse_transmission(str(p.get("bv") or "")) or parsing.parse_transmission(title),
        body_type=parsing.parse_body_type(title),
        color=str(color).strip() if color else None,
        first_owner=_first_owner(p.get("first_owner")),
        city=_city(ad),
        photos=_photos(ad),
        posted_at=_local_naive(ad.get("listTime")),
    )


# ---------- DOM fallback ----------

_NUMBER = r"[\d\s  .,]+"


def _price_from_lines(lines: list[str]) -> int | None:
    """'285 000' 'DH' (or '285 000 DH'), skipping a '5 910' 'DH' '/' 'mois' monthly payment."""
    if any(_NO_PRICE.search(x) for x in lines):
        return None
    for i, x in enumerate(lines):
        if re.fullmatch(_NUMBER + r"dh", x, re.I):
            after = lines[i + 1:i + 2]
        elif re.fullmatch(_NUMBER, x) and lines[i + 1:i + 2] and lines[i + 1].lower() == "dh":
            after = lines[i + 2:i + 3]
        else:
            continue
        if after == ["/"]:
            continue
        v = parsing.parse_price(x)
        return int(v) if v else None
    return None


def _from_card(item_id: str, href: str, lines: list[str], img: str | None, city_slug: str) -> RawCar | None:
    if not lines:
        return None
    title = lines[0]
    year = next((int(x) for x in lines[1:] if _YEAR_LINE.match(x)), None)
    mileage = next((parsing.parse_mileage(x) for x in lines[1:] if re.search(r"\d\s*km$", x, re.I)), None)
    if mileage is None and any(re.fullmatch(r"0\s*km", x, re.I) for x in lines):
        mileage = 0
    rest = " ".join(lines[1:])
    ago = next((i for i, x in enumerate(lines) if x.lower().startswith("il y a")), None)
    city = parsing.normalize_city(lines[ago - 1]) if ago and ago >= 2 else None
    brand, model = parsing.parse_brand_and_model(title)
    return RawCar(
        source="avito",
        source_id=item_id,
        city_slug=city_slug,
        url=href if href.startswith("http") else BASE + href,
        title=title,
        price_mad=_price_from_lines(lines[1:]),
        year=year or parsing.parse_year(title),
        mileage_km=mileage,
        brand=brand,
        model=model,
        fuel=next((f for x in lines[1:] if (f := _FUELS.get(x.lower()))), None) or parsing.parse_fuel(rest),
        transmission=parsing.parse_transmission(rest),
        body_type=parsing.parse_body_type(title),
        city=city,
        photos=[img] if img else [],
    )


def _parse_cards(html: str, city_slug: str) -> list[RawCar]:
    from selectolax.lexbor import LexborHTMLParser

    # Avito's `<noscript><iframe .../></noscript>` makes the parser swallow the rest of the page
    tree = LexborHTMLParser(_NOSCRIPT.sub("", html))
    out: dict[str, RawCar] = {}
    for a in tree.css("a[href]"):
        href = a.attributes.get("href") or ""
        m = _AD_ID.search(href)
        if not m or m.group(1) in out:
            continue
        lines = [x.strip() for x in a.text(separator="\n", strip=True).split("\n") if x.strip()]
        imgs = [i.attributes.get("src") for i in a.css("img")]
        img = next((s for s in imgs if s and "/classifieds/" in s), None)
        car = _from_card(m.group(1), href, lines, img, city_slug)
        if car:
            out[car.source_id] = car
    return list(out.values())


# ---------- public parsers ----------

def parse_search(html: str, city: str) -> list[RawCar] | None:
    """Cars on a search page; [] for a recognised page with no results; None if the page is not
    recognised (layout change, block page, maintenance)."""
    cp = _component_props(html)
    if cp is not None:
        ads_list = (cp.get("ads") or {}).get("ads") if isinstance(cp.get("ads"), dict) else None
        details = ((cp.get("facetedSearchResponse") or {}).get("ads") or {}).get("details")
        if isinstance(details, list) or isinstance(ads_list, list):
            hrefs = {str(a.get("listId")): a.get("href") for a in ads_list or [] if isinstance(a, dict)}
            source = details if details else (ads_list or [])
            out: dict[str, RawCar] = {}
            for ad in source:
                if isinstance(ad, dict) and ad.get("listId"):
                    car = _from_json(ad, city, hrefs.get(str(ad["listId"])) or ad.get("href"))
                    out.setdefault(car.source_id, car)
            return list(out.values())
    cards = _parse_cards(html, city)
    return cards or None


def parse_detail(html: str, car: RawCar) -> RawCar:
    """`car` with the detail page's values filled in; values the page lacks keep the car's."""
    cp = _component_props(html)
    ad = ((cp or {}).get("adInfo") or {}).get("ad")
    if not isinstance(ad, dict) or str(ad.get("listId")) != car.source_id:
        return car
    d = _from_json(ad, car.city_slug, car.url)
    merged = {
        f: getattr(d, f)
        for f in ("title", "description", "price_mad", "year", "mileage_km", "brand", "model", "fuel",
                  "transmission", "body_type", "color", "first_owner", "city", "posted_at")
        if getattr(d, f) not in (None, "")
    }
    if d.photos:
        merged["photos"] = d.photos
    return replace(car, **merged)


# ---------- scraper ----------

def _check_same_city(asked: str, final: str) -> None:
    """Avito answers an unknown city slug with a redirect to /fr/maroc/... (ads from everywhere).
    Raise instead of storing those under the wrong city."""
    if "/voitures" not in asked:
        return
    want = urlsplit(asked).path.split("/")[2:3]
    got = urlsplit(final).path.split("/")[2:3]
    if want != got:
        raise ValueError(f"Avito redirected city {want[0] if want else '?'!r} to {got[0] if got else '?'!r}: "
                         "check the slug in config.AVITO_CITIES")


def _client() -> httpx.Client:
    return httpx.Client(
        headers={"User-Agent": USER_AGENT, "Accept-Language": "fr-FR,fr;q=0.9"},
        follow_redirects=True,
        timeout=30,
    )


class AvitoScraper:
    source = "avito"

    def __init__(
        self,
        *,
        known_ids: set[str] | frozenset[str] = frozenset(),
        fetch: Callable[[str], str] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        max_pages: int = config.AVITO_MAX_PAGES,
    ):
        self.known_ids = frozenset(known_ids)
        self._fetch = fetch
        self.sleep = sleep
        self.max_pages = max_pages
        self._http: httpx.Client | None = None
        self._requests = 0

    def _get(self, url: str) -> str:
        if self._requests:
            self.sleep(random.uniform(*DELAY))
        self._requests += 1
        if self._fetch is not None:
            return self._fetch(url)
        if self._http is None:
            self._http = _client()
        r = self._http.get(url)
        r.raise_for_status()
        _check_same_city(url, str(r.url))
        return r.text

    def scrape(self, city: str) -> ScrapeResult:
        found: dict[str, RawCar] = {}
        try:
            for page in range(1, self.max_pages + 1):
                url = search_url(city, page)
                cars = parse_search(self._get(url), city)
                if cars is None:
                    msg = f"Avito search page not recognised (layout changed or blocked?): {url}"
                    return ScrapeResult(list(found.values()), "error", msg)
                new = [c for c in cars if c.source_id not in found]
                if not new:
                    break
                for c in new:
                    found[c.source_id] = c
            if not found:
                return ScrapeResult([], "error", f"Avito search page had no listings: {search_url(city, 1)}")
            todo = [
                c for c in found.values()
                if c.source_id not in self.known_ids and (c.year is None or c.mileage_km is None)
            ]
            for c in todo[:MAX_DETAILS_PER_CITY]:
                try:
                    found[c.source_id] = parse_detail(self._get(c.url), c)
                except Exception as e:  # one missing ad page must not fail the whole city
                    log.warning("Avito detail %s failed: %s", c.url, e)
        except Exception as e:
            return ScrapeResult(list(found.values()), "error", f"{type(e).__name__}: {e}")
        finally:
            if self._http is not None:
                self._http.close()
                self._http = None
        return ScrapeResult(list(found.values()), "ok")
