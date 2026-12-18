import json
import re
from pathlib import Path

import httpx

from autodeals.models import RawCar
from autodeals.scrapers.avito import AvitoScraper, parse_detail, parse_search, search_url

FIX = Path(__file__).parent / "fixtures" / "avito"
SEARCH = (FIX / "search_casablanca.html").read_text(encoding="utf-8")
DETAIL_GLA = (FIX / "detail_58179935.html").read_text(encoding="utf-8")
DETAIL_RS6 = (FIX / "detail_59111218.html").read_text(encoding="utf-8")
_NEXT_DATA = re.compile(r'(<script id="__NEXT_DATA__"[^>]*>)(.*?)(</script>)', re.S)


def _edit_next_data(html: str, edit) -> str:
    m = _NEXT_DATA.search(html)
    data = json.loads(m.group(2))
    edit(data)
    return html[: m.start(2)] + json.dumps(data, ensure_ascii=False) + html[m.end(2):]


def _details(data: dict) -> list[dict]:
    return data["props"]["pageProps"]["componentProps"]["facetedSearchResponse"]["ads"]["details"]


def _without_year_and_mileage(html: str, ids: set[str]) -> str:
    def edit(data):
        for d in _details(data):
            if d["listId"] in ids:
                d["params"]["secondary"] = [
                    p for p in d["params"]["secondary"] if p["id"] not in ("regdate", "mileage_exact")
                ]

    return _edit_next_data(html, edit)


def _empty_results_page() -> str:
    """Recognised page (JSON present) with no ads in it and no rendered cards."""

    def edit(data):
        cp = data["props"]["pageProps"]["componentProps"]
        cp["facetedSearchResponse"]["ads"]["details"] = []
        cp["ads"]["ads"] = []

    html = _edit_next_data(SEARCH, edit)
    return re.sub(r'<div id="__next">.*?</div>\n(?=<script id="__NEXT_DATA__")', "", html, flags=re.S)


EMPTY = _empty_results_page()


def _other_ads(offset: int) -> str:
    """The search page with every listId shifted: a different page of results."""

    def edit(data):
        cp = data["props"]["pageProps"]["componentProps"]
        for ad in _details(data) + cp["ads"]["ads"]:
            ad["listId"] = str(int(ad["listId"]) + offset)

    return _edit_next_data(SEARCH, edit)


def _base(source_id: str) -> RawCar:
    return RawCar(source="avito", source_id=source_id, city_slug="casablanca", url="u", title="t")


# ---------- URLs ----------

def test_search_url_pages():
    assert search_url("casablanca", 1) == "https://www.avito.ma/fr/casablanca/voitures-à_vendre"
    assert search_url("el_jadida", 2) == "https://www.avito.ma/fr/el_jadida/voitures-à_vendre?o=2"


# ---------- search page ----------

def test_parse_search_reads_cars():
    cars = parse_search(SEARCH, "casablanca")
    assert cars is not None and len(cars) >= 20
    assert len({c.source_id for c in cars}) == len(cars)
    for c in cars:
        assert c.source == "avito" and c.source_id
        assert c.url.startswith("https://www.avito.ma/")
        assert c.city_slug == "casablanca" and c.title
        assert c.hidden_reason is None
    # real page: most dealer ads say "Prix non spécifié", so only some carry a price
    assert sum(c.price_mad is not None for c in cars) >= len(cars) // 4
    assert sum(c.year is not None for c in cars) > len(cars) * 0.8
    assert sum(c.brand is not None for c in cars) > len(cars) * 0.8


def test_parse_search_card_values():
    cars = {c.source_id: c for c in parse_search(SEARCH, "casablanca")}
    a = cars["58614079"]
    assert a.title == "Mercedes-Benz Classe A Diesel Automatique 2019"
    assert a.price_mad == 285000
    assert a.year == 2019 and a.mileage_km == 136000
    assert a.fuel == "diesel" and a.transmission == "automatic"
    assert a.brand == "Mercedes-Benz" and a.model == "Classe A"
    assert a.city == "Casablanca"
    assert a.url.endswith("_58614079.htm")
    assert a.photos and a.photos[0].startswith("https://content.avito.ma/classifieds/images/")
    assert a.description and a.posted_at is not None and a.posted_at.tzinfo is None
    clio = cars["58617521"]
    assert clio.transmission == "manual" and clio.brand == "Renault" and clio.price_mad == 178000
    assert cars["57015624"].fuel == "hybrid"
    assert cars["58981099"].fuel == "electric"
    assert cars["59111218"].fuel == "gasoline"


def test_city_names_are_normalised_like_facebook():
    def edit(data):
        _details(data)[0]["location"]["city"]["name"] = "Temara"

    car = parse_search(_edit_next_data(SEARCH, edit), "temara")[0]
    assert car.city == "Témara"  # Facebook / parsing.normalize_city spelling


def test_avito_price_on_request_is_none():
    cars = {c.source_id: c for c in parse_search(SEARCH, "casablanca")}
    rs6 = cars["59111218"]  # "Prix non spécifié": price is {} in the JSON
    assert rs6.price_mad is None
    assert rs6.year == 2021 and rs6.mileage_km == 60000


def test_parse_search_falls_back_to_dom_cards():
    html = _NEXT_DATA.sub("", SEARCH)
    cars = {c.source_id: c for c in parse_search(html, "casablanca")}
    assert len(cars) >= 5
    a = cars["58614079"]
    assert a.title == "Mercedes-Benz Classe A Diesel Automatique 2019"
    assert a.price_mad == 285000  # not the "5 910 DH / mois" monthly payment
    assert a.year == 2019 and a.mileage_km == 136000
    assert a.fuel == "diesel" and a.transmission == "automatic"
    assert a.city == "Casablanca" and a.photos
    assert cars["59111218"].price_mad is None  # "Prix non spécifié"


def test_parse_search_unrecognised_page_is_none():
    assert parse_search("<html><body>maintenance</body></html>", "casablanca") is None


def test_parse_search_empty_result_list_is_empty_not_none():
    assert "_58614079.htm" not in EMPTY
    assert parse_search(EMPTY, "casablanca") == []


# ---------- detail page ----------

def test_parse_detail_fills_mileage_fuel_transmission():
    car = parse_detail(DETAIL_GLA, _base("58179935"))
    assert car.mileage_km == 0  # a new car: 0 km is a value, not "unknown"
    assert car.year == 2026
    assert car.fuel == "diesel" and car.transmission == "automatic"
    assert car.brand == "Mercedes-Benz" and car.model == "Classe GLA"
    assert car.first_owner is True
    assert car.description and car.description.startswith("Mercedes-Benz GLA 200 d")
    assert car.title == "Mercedes-Benz GLA 200 d AMG Line Premium Plus"
    assert car.city == "Casablanca"
    assert len(car.photos) > 5
    assert car.url == "u" and car.city_slug == "casablanca" and car.source_id == "58179935"


def test_parse_detail_keeps_search_values_it_lacks():
    base = _base("59111218")
    base.price_mad = 123456
    base.color = "Noir"
    car = parse_detail(DETAIL_RS6, base)
    assert car.price_mad == 123456 and car.color == "Noir"
    assert car.mileage_km == 60000 and car.fuel == "gasoline"


def test_parse_detail_unrecognised_page_returns_car_unchanged():
    base = _base("1")
    assert parse_detail("<html>oops</html>", base) == base


# ---------- scrape ----------

class FakeFetch:
    def __init__(self, search_pages: dict[int, str] | None = None, default_search: str = SEARCH,
                 fail: str | None = None):
        self.search_pages = search_pages or {}
        self.default_search = default_search
        self.fail = fail
        self.urls: list[str] = []

    def __call__(self, url: str) -> str:
        self.urls.append(url)
        if self.fail and self.fail in url:
            raise httpx.ConnectError("boom")
        if url.endswith(".htm"):
            return DETAIL_RS6 if "59111218" in url else DETAIL_GLA
        m = re.search(r"\?o=(\d+)", url)
        page = int(m.group(1)) if m else 1
        return self.search_pages.get(page, self.default_search)

    @property
    def search_urls(self):
        return [u for u in self.urls if not u.endswith(".htm")]

    @property
    def detail_urls(self):
        return [u for u in self.urls if u.endswith(".htm")]


def _scraper(fetch, **kw):
    sleeps: list[float] = []
    return AvitoScraper(fetch=fetch, sleep=sleeps.append, **kw), sleeps


def test_scrape_ok_without_detail_visits_when_search_has_year_and_mileage():
    fetch = FakeFetch()
    s, sleeps = _scraper(fetch, max_pages=1)
    result = s.scrape("casablanca")
    assert result.status == "ok" and result.error is None
    assert len(result.cars) == len(parse_search(SEARCH, "casablanca"))
    assert fetch.search_urls == [search_url("casablanca", 1)]
    assert fetch.detail_urls == []


def test_avito_unrecognised_page_is_error():
    s, _ = _scraper(lambda url: "<html><body>maintenance</body></html>")
    result = s.scrape("casablanca")
    assert result.cars == [] and result.status == "error" and result.error


def test_avito_empty_first_page_is_error_not_ok():
    s, _ = _scraper(lambda url: EMPTY)
    result = s.scrape("casablanca")
    assert result.status == "error" and result.cars == []


def test_scrape_stops_paging_on_empty_page_and_respects_max_pages():
    fetch = FakeFetch(search_pages={p: _other_ads(p * 1000) for p in range(2, 10)})
    s, _ = _scraper(fetch)  # default max_pages = config.AVITO_MAX_PAGES = 5
    result = s.scrape("casablanca")
    assert fetch.search_urls == [search_url("casablanca", p) for p in range(1, 6)]
    assert result.status == "ok" and len(result.cars) == 5 * len(parse_search(SEARCH, "casablanca"))

    fetch = FakeFetch(search_pages={2: EMPTY})
    s, _ = _scraper(fetch, max_pages=3)
    result = s.scrape("casablanca")
    assert result.status == "ok" and result.cars
    assert fetch.search_urls == [search_url("casablanca", 1), search_url("casablanca", 2)]


def test_scrape_stops_when_a_page_repeats_the_previous_one():
    fetch = FakeFetch()  # Avito serves page 1 again past the last page
    s, _ = _scraper(fetch, max_pages=3)
    assert s.scrape("casablanca").status == "ok"
    assert fetch.search_urls == [search_url("casablanca", 1), search_url("casablanca", 2)]


def test_scrape_visits_details_only_for_cars_missing_year_or_mileage():
    html = _without_year_and_mileage(SEARCH, {"59111218", "58179935"})
    fetch = FakeFetch(default_search=html)
    s, sleeps = _scraper(fetch, max_pages=1)
    result = s.scrape("casablanca")
    assert result.status == "ok"
    assert sorted(u.split("_")[-1] for u in fetch.detail_urls) == ["58179935.htm", "59111218.htm"]
    cars = {c.source_id: c for c in result.cars}
    assert cars["59111218"].mileage_km == 60000 and cars["58179935"].year == 2026
    assert len(sleeps) == 2 and all(1 <= d <= 3 for d in sleeps)


def test_scrape_skips_detail_for_known_ids():
    html = _without_year_and_mileage(SEARCH, {"59111218", "58179935"})
    fetch = FakeFetch(default_search=html)
    s, _ = _scraper(fetch, max_pages=1, known_ids={"59111218"})
    s.scrape("casablanca")
    assert not any("59111218" in u for u in fetch.detail_urls)
    assert any("58179935" in u for u in fetch.detail_urls)


def test_scrape_caps_detail_visits_per_city():
    from autodeals.scrapers import avito

    ids = {c.source_id for c in parse_search(SEARCH, "casablanca")}
    fetch = FakeFetch(default_search=_without_year_and_mileage(SEARCH, ids))
    s, _ = _scraper(fetch, max_pages=1)
    s.scrape("casablanca")
    assert len(fetch.detail_urls) == min(len(ids), avito.MAX_DETAILS_PER_CITY)


def test_scrape_network_error_is_error_result():
    s, _ = _scraper(FakeFetch(fail="voitures"))
    result = s.scrape("casablanca")
    assert result.status == "error" and "boom" in result.error and result.cars == []


def test_scrape_network_error_on_page_two_keeps_page_one_cars():
    s, _ = _scraper(FakeFetch(fail="?o=2"))
    result = s.scrape("casablanca")
    assert result.status == "error" and "boom" in result.error
    assert len(result.cars) == len(parse_search(SEARCH, "casablanca"))


def test_failed_detail_page_keeps_search_data():
    html = _without_year_and_mileage(SEARCH, {"59111218"})
    s, _ = _scraper(FakeFetch(default_search=html, fail="59111218.htm"), max_pages=1)
    result = s.scrape("casablanca")
    assert result.status == "ok"
    assert "59111218" in {c.source_id for c in result.cars}


def test_scrape_never_raises():
    def explode(url):
        raise RuntimeError("anything")

    result = _scraper(explode)[0].scrape("casablanca")
    assert result.status == "error" and "anything" in result.error


def test_default_fetch_uses_httpx(monkeypatch):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, text=SEARCH)

    from autodeals.scrapers import avito

    monkeypatch.setattr(avito, "_client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    result = AvitoScraper(sleep=lambda s: None, max_pages=1).scrape("casablanca")
    assert result.status == "ok"
    assert seen and seen[0].url.host == "www.avito.ma"


def test_http_error_status_is_error(monkeypatch):
    from autodeals.scrapers import avito

    monkeypatch.setattr(
        avito, "_client",
        lambda: httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503, text="no"))),
    )
    result = AvitoScraper(sleep=lambda s: None, max_pages=1).scrape("casablanca")
    assert result.status == "error" and "503" in result.error


def test_unknown_city_redirected_to_all_of_morocco_is_error(monkeypatch):
    # Avito answers an unknown city slug with a redirect to /fr/maroc/..., i.e. ads from everywhere.
    from autodeals.scrapers import avito

    def handler(request):
        if "/fr/maroc/" in request.url.path:
            return httpx.Response(200, text=SEARCH)
        return httpx.Response(302, headers={"Location": "https://www.avito.ma/fr/maroc/voitures-%C3%A0_vendre"})

    monkeypatch.setattr(
        avito, "_client",
        lambda: httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True),
    )
    result = AvitoScraper(sleep=lambda s: None, max_pages=1).scrape("fkih_ben_salah")
    assert result.status == "error" and result.cars == []
    assert "fkih_ben_salah" in result.error and "maroc" in result.error


def test_new_cities_are_configured():
    from autodeals import config

    assert {"khouribga", "beni_mellal", "fquih_ben_saleh"} <= set(config.AVITO_CITIES)
