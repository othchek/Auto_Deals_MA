from pathlib import Path

import pytest

import autodeals.scrapers.facebook as fbmod
from autodeals.models import RawCar
from autodeals.scrapers.facebook import (
    FacebookScraper,
    is_login_wall,
    parse_item,
    parse_search,
    search_url,
)

FIX = Path(__file__).parent / "fixtures" / "facebook"
SEARCH = (FIX / "search_casablanca.html").read_text(encoding="utf-8")
ITEM = (FIX / "item_1000000000000001.html").read_text(encoding="utf-8")
LOGGED_OUT = (FIX / "logged_out.html").read_text(encoding="utf-8")
EMPTY = (FIX / "empty_search.html").read_text(encoding="utf-8")
VISIBLE_IDS = {"1000000000000001", "1000000000000002", "1000000000000003", "1000000000000005",
               "1000000000000006", "1000000000000007"}


def test_fixtures_are_marked_synthetic():
    for p in FIX.glob("*.html"):
        assert p.read_text(encoding="utf-8").startswith("<!-- synthetic: verify against a real page -->")


def test_search_url():
    assert search_url("casablanca") == (
        "https://www.facebook.com/marketplace/casablanca/vehicles?sortBy=creation_time_descend"
        "&topLevelVehicleType=car&minPrice=10000&exact=false"
    )


# ---------- parsing ----------

def test_parse_search_reads_vehicle_cards():
    cars = {c.source_id: c for c in parse_search(SEARCH, "casablanca")}
    assert set(cars) == VISIBLE_IDS
    for c in cars.values():
        assert c.source == "facebook" and c.city_slug == "casablanca" and c.title
        assert c.url == f"https://www.facebook.com/marketplace/item/{c.source_id}/"
        assert c.hidden_reason is None
    a = cars["1000000000000001"]
    assert a.title == "Dacia Logan 2016 diesel"
    assert a.price_mad == 85000
    assert a.mileage_km == 180000  # "180K km"
    assert a.year == 2016
    assert a.brand == "Dacia" and a.model == "Logan"
    assert a.fuel == "diesel"
    assert a.city == "Casablanca"  # from reverse_geocode.city_page.display_name
    assert a.photos == ["https://scontent.example.invalid/v/synthetic/1001.jpg"]
    assert cars["1000000000000002"].city == "Mohammedia"
    assert cars["1000000000000005"].price_mad == 285000  # current price, not the struck-through one
    assert cars["1000000000000005"].transmission == "automatic"
    assert cars["1000000000000006"].mileage_km is None


def test_price_zero_means_no_price():
    cars = {c.source_id: c for c in parse_search(SEARCH, "casablanca")}
    assert cars["1000000000000003"].price_mad is None


def test_dom_only_card_is_parsed():
    cars = {c.source_id: c for c in parse_search(SEARCH, "casablanca")}
    k = cars["1000000000000007"]  # "Just listed" / price / old price / title / location / mileage
    assert k.title == "2018 Kia Picanto"
    assert k.price_mad == 98000
    assert k.city == "Casablanca"
    assert k.mileage_km == 88000
    assert k.year == 2018 and k.brand == "Kia"
    assert k.photos == ["https://scontent.example.invalid/v/synthetic/1007.jpg"]


def test_sold_items_are_dropped():
    ids = {c.source_id for c in parse_search(SEARCH, "casablanca")}
    assert "1000000000000004" not in ids  # is_sold in the JSON
    assert "1000000000000008" not in ids  # "Sold" badge on a DOM card


def test_parse_search_without_marketplace_data_is_none():
    assert parse_search("<html><body>hello</body></html>", "casablanca") is None
    assert parse_search(EMPTY, "casablanca") == []


@pytest.mark.parametrize(
    "lines,title,price,city,km",
    [
        (["MAD95,000", "2015 Renault Clio", "Rabat, Morocco", "150K km"],
         "2015 Renault Clio", 95000, "Rabat", 150000),
        (["MAD95,000", "2015 Renault Clio", "Rabat, Morocco"], "2015 Renault Clio", 95000, "Rabat", None),
        (["Free", "MAD70,000", "Logan", "Casablanca, Morocco"], "Logan", 70000, "Casablanca", None),
        (["70 000 DH", "Golf 5", "Fès"], "Golf 5", 70000, "Fès", None),
        # real vehicle cards (Dec 2026) carry no title at all: badge / price / location
        (["Just listed", "MAD183,000", "Casablanca, Morocco"], "", 183000, "Casablanca", None),
        (["MAD49,000", "Dar Ben Abdallah Ben Dehbi, Casablanca, Morocco"], "", 49000,
         "Dar Ben Abdallah Ben Dehbi", None),
    ],
)
def test_dom_card_lines(lines, title, price, city, km):
    car = fbmod._from_card("9", lines, None, "x")
    assert (car.title, car.price_mad, car.city, car.mileage_km) == (title, price, city, km)


def _base(source_id="1000000000000001") -> RawCar:
    return next(c for c in parse_search(SEARCH, "casablanca") if c.source_id == source_id)


def test_parse_item_fills_description_odometer_transmission_fuel_make_model():
    car = parse_item(ITEM, _base())
    assert car.description.startswith("Dacia Logan 1.5 dCi")
    assert car.mileage_km == 180500  # odometer beats the rounded "180K km"
    assert car.transmission == "manual"
    assert car.fuel == "diesel"
    assert car.color == "White"
    assert car.brand == "Dacia" and car.model == "Logan"
    assert len(car.photos) == 3
    assert car.price_mad == 85000 and car.city == "Casablanca" and car.year == 2016
    assert car.url == "https://www.facebook.com/marketplace/item/1000000000000001/"


def test_odometer_in_miles_is_converted():
    html = ITEM.replace('{"value":180500,"unit":"KILOMETERS"}', '{"value":100000,"unit":"MILES"}')
    assert parse_item(html, _base()).mileage_km == 160934


def test_parse_item_for_another_listing_changes_nothing():
    other = _base("1000000000000002")
    assert parse_item(ITEM, other) == other


def test_login_wall_detection():
    assert is_login_wall(LOGGED_OUT)
    assert not is_login_wall(SEARCH)
    assert not is_login_wall(ITEM)
    assert not is_login_wall(EMPTY)
    # the real page source tags each page with the URL it ended on
    assert is_login_wall(fbmod._tag_final_url("<html></html>", "https://www.facebook.com/checkpoint/1/"))
    assert is_login_wall(fbmod._tag_final_url("<html></html>", "https://www.facebook.com/login/?next=x"))
    assert not is_login_wall(fbmod._tag_final_url(SEARCH, search_url("casablanca")))


# ---------- scraping with a fake page source ----------

class FakeBrowser:
    def __init__(self, pages: dict[str, str] | None = None, item: str = ITEM, fail: set[str] = frozenset()):
        self.pages = pages or {}
        self.item = item
        self.fail = fail
        self.calls: list[tuple[str, int]] = []
        self.closed = 0

    def get(self, url: str, scrolls: int = 0) -> str:
        self.calls.append((url, scrolls))
        if url in self.fail:
            raise RuntimeError("net down")
        if url in self.pages:
            return self.pages[url]
        if "/marketplace/item/" in url:
            return self.item
        return SEARCH

    def close(self) -> None:
        self.closed += 1

    @property
    def detail_urls(self) -> list[str]:
        return [u for u, _ in self.calls if "/marketplace/item/" in u]


def _scraper(browser, **kw):
    sleeps: list[float] = []
    return FacebookScraper(browser=browser, sleep=sleeps.append, **kw), sleeps


def test_scrape_ok_visits_new_items_with_pauses():
    fb = FakeBrowser()
    s, sleeps = _scraper(fb, max_details=30)
    result = s.scrape("casablanca")
    assert result.status == "ok" and result.error is None
    assert {c.source_id for c in result.cars} == VISIBLE_IDS
    assert fb.calls[0][0] == search_url("casablanca") and fb.calls[0][1] >= 2  # scrolled
    assert len(fb.detail_urls) == len(VISIBLE_IDS) == s.details_used
    assert len(sleeps) == len(fb.calls) - 1 and all(2 <= d <= 6 for d in sleeps)
    logan = next(c for c in result.cars if c.source_id == "1000000000000001")
    assert logan.description and logan.transmission == "manual"


def test_login_wall_is_login_required():
    fb = FakeBrowser(pages={search_url("casablanca"): LOGGED_OUT})
    s, _ = _scraper(fb)
    result = s.scrape("casablanca")
    assert result.status == "login_required" and result.cars == [] and result.error
    assert fb.detail_urls == []


def test_login_wall_mid_run_keeps_cards_and_stops():
    fb = FakeBrowser(item=LOGGED_OUT)
    s, _ = _scraper(fb)
    result = s.scrape("casablanca")
    assert result.status == "login_required"
    assert {c.source_id for c in result.cars} == VISIBLE_IDS
    assert len(fb.detail_urls) == 1


def test_facebook_empty_search_is_error():
    s, _ = _scraper(FakeBrowser(pages={search_url("casablanca"): EMPTY}))
    result = s.scrape("casablanca")
    assert result.status == "error" and result.cars == [] and result.error


def test_unrecognised_search_page_is_error():
    s, _ = _scraper(FakeBrowser(pages={search_url("casablanca"): "<html><body>?</body></html>"}))
    result = s.scrape("casablanca")
    assert result.status == "error" and result.cars == []


def test_detail_budget_is_shared_across_cities():
    fb = FakeBrowser()
    s, _ = _scraper(fb, max_details=3, per_area=2)
    s.scrape("casablanca")
    assert len(fb.detail_urls) == 2 and s.details_used == 2
    s.scrape("rabat")
    assert len(fb.detail_urls) == 3 and s.details_used == 3
    s.scrape("marrakech")
    assert len(fb.detail_urls) == 3


def test_known_ids_get_no_detail_visit():
    known = {"1000000000000001", "1000000000000002"}
    fb = FakeBrowser()
    s, _ = _scraper(fb, known_ids=known)
    assert s.scrape("casablanca").status == "ok"
    visited = {u.rstrip("/").split("/")[-1] for u in fb.detail_urls}
    assert visited == VISIBLE_IDS - known


def test_detail_failure_is_error_with_partial_cars():
    first = "https://www.facebook.com/marketplace/item/1000000000000001/"
    s, _ = _scraper(FakeBrowser(fail={first}))
    result = s.scrape("casablanca")
    assert result.status == "error" and "net down" in result.error
    assert {c.source_id for c in result.cars} == VISIBLE_IDS


def test_sold_on_item_page_is_dropped():
    sold_item = ITEM.replace('"is_sold":false', '"is_sold":true')
    s, _ = _scraper(FakeBrowser(item=sold_item), known_ids=VISIBLE_IDS - {"1000000000000001"})
    result = s.scrape("casablanca")
    assert "1000000000000001" not in {c.source_id for c in result.cars}


def test_close_closes_the_page_source_once():
    fb = FakeBrowser()
    s, _ = _scraper(fb)
    s.scrape("casablanca")
    s.close()
    s.close()
    assert fb.closed == 1


def test_missing_profile_is_login_required_without_starting_a_browser(tmp_path, monkeypatch):
    monkeypatch.setattr(fbmod, "_start_playwright", lambda: pytest.fail("must not start Playwright"))
    s = FacebookScraper(profile_dir=tmp_path / "nope", sleep=lambda s: None)
    result = s.scrape("casablanca")
    assert result.status == "login_required" and "login-facebook" in result.error


# ---------- the real (Playwright) page source, with Playwright faked ----------

class _FakeResponse:
    def __init__(self, url, body):
        self.url, self._body = url, body

    def text(self):
        return self._body


class _FakePage:
    def __init__(self, log, html=SEARCH, fail_goto=False, xhr=()):
        self.log, self.html, self.fail_goto, self.url = log, html, fail_goto, ""
        self.mouse = self
        self.xhr = list(xhr)  # responses "arriving" on the first scroll
        self.handlers = []

    def on(self, event, fn):
        assert event == "response"
        self.handlers.append(fn)

    def goto(self, url, **kw):
        self.log.append(("goto", url))
        if self.fail_goto:
            raise RuntimeError("net::ERR_TIMED_OUT")
        self.url = url

    def wheel(self, *a):
        self.log.append("wheel")
        for r in self.xhr:
            for fn in self.handlers:
                fn(r)
        self.xhr = []

    def content(self):
        return self.html

    def wait_for_event(self, name, timeout=None):
        self.log.append(("wait", name, timeout))


class _FakeCtx:
    def __init__(self, log, page):
        self.log, self.pages = log, [page]

    def new_page(self):
        return self.pages[0]

    def close(self):
        self.log.append("ctx.close")


class _FakePW:
    def __init__(self, log, page):
        self.log = log
        self.ctx = _FakeCtx(log, page)
        self.chromium = self

    def launch_persistent_context(self, profile, **kw):
        self.log.append(("launch", profile, kw.get("headless")))
        return self.ctx

    def stop(self):
        self.log.append("pw.stop")


def _fake_playwright(monkeypatch, **page_kw):
    log: list = []
    page = _FakePage(log, **page_kw)
    monkeypatch.setattr(fbmod, "_start_playwright", lambda: (log.append("pw.start"), _FakePW(log, page))[1])
    return log, page


def test_browser_is_lazy_headless_reused_and_closed(monkeypatch, tmp_path):
    log, _ = _fake_playwright(monkeypatch)
    s = FacebookScraper(profile_dir=tmp_path, max_details=0, sleep=lambda s: None)
    assert log == []  # nothing started before the first scrape
    assert s.scrape("casablanca").status == "ok"
    assert s.scrape("rabat").status == "ok"
    assert log.count("pw.start") == 1
    assert ("launch", str(tmp_path), True) in log
    assert "wheel" in log
    s.close()
    s.close()
    assert log[-2:] == ["ctx.close", "pw.stop"] and log.count("pw.stop") == 1


def test_real_source_detects_redirect_to_login(monkeypatch, tmp_path):
    log, page = _fake_playwright(monkeypatch, html="<html><body>checkpoint</body></html>")
    orig_goto = page.goto
    page.goto = lambda url, **kw: (orig_goto(url, **kw), setattr(page, "url", "https://www.facebook.com/checkpoint/9/"))
    s = FacebookScraper(profile_dir=tmp_path, sleep=lambda s: None)
    assert s.scrape("casablanca").status == "login_required"
    s.close()


def test_page_load_failure_is_error(monkeypatch, tmp_path):
    _fake_playwright(monkeypatch, fail_goto=True)
    s = FacebookScraper(profile_dir=tmp_path, sleep=lambda s: None)
    result = s.scrape("casablanca")
    assert result.status == "error" and "ERR_TIMED_OUT" in result.error
    s.close()


def test_login_interactive_opens_visible_browser_and_waits_for_close(monkeypatch, tmp_path):
    log, page = _fake_playwright(monkeypatch)
    page.wait_for_event = lambda name, timeout=None: (log.append(("wait", name, timeout)), page_closed())

    def page_closed():
        ctx.pages.clear()

    profile = tmp_path / "profile"
    ctx = None

    orig = fbmod._start_playwright

    def start():
        nonlocal ctx
        pw = orig()
        ctx = pw.ctx
        return pw

    monkeypatch.setattr(fbmod, "_start_playwright", start)
    fbmod.login_interactive(profile)
    assert profile.is_dir()
    assert ("launch", str(profile), False) in log
    assert ("goto", "https://www.facebook.com/") in log
    assert ("wait", "close", 0) in log
    assert log[-1] == "pw.stop"


# ---------- real-page behaviour (checked against live pages, Dec 2026) ----------

_XHR_LISTING = (
    '{"data":{"marketplace_search":{"feed_units":{"edges":[{"node":{"listing":{'
    '"id":"1000000000000099","marketplace_listing_title":"Peugeot 208 2019 diesel",'
    '"listing_price":{"amount":"115000.00","formatted_amount":"MAD115,000"},'
    '"location":{"reverse_geocode":{"city_page":{"display_name":"Casablanca, Morocco"}}},'
    '"is_sold":false,"custom_sub_titles_with_rendering_flags":[{"subtitle":""}]}}}]}}}}'
)


def test_listings_loaded_while_scrolling_are_read_from_graphql_responses(monkeypatch, tmp_path):
    xhr = [
        _FakeResponse("https://www.facebook.com/api/graphql/", _XHR_LISTING + "\r\n" + '{"extensions":{}}'),
        _FakeResponse("https://www.facebook.com/ajax/bz", '{"marketplace": "ignored, not graphql"}'),
        _FakeResponse("https://www.facebook.com/api/graphql/", "for (;;);not json"),
    ]
    _fake_playwright(monkeypatch, xhr=xhr)
    s = FacebookScraper(profile_dir=tmp_path, max_details=0, sleep=lambda s: None)
    cars = {c.source_id: c for c in s.scrape("casablanca").cars}
    s.close()
    assert VISIBLE_IDS <= set(cars)
    p = cars["1000000000000099"]
    assert (p.title, p.price_mad, p.year, p.brand, p.city) == (
        "Peugeot 208 2019 diesel", 115000, 2019, "Peugeot", "Casablanca")


def test_detail_visits_go_first_to_cars_missing_title_or_mileage():
    search = SEARCH.replace(
        "</body>",
        '<a href="/marketplace/item/1000000000000098/"><span>Just listed</span><span>MAD60,000</span>'
        "<span>Casablanca, Morocco</span></a></body>",
    )
    fb = FakeBrowser(pages={search_url("casablanca"): search})
    s, _ = _scraper(fb, max_details=1)
    s.scrape("casablanca")
    assert [u.rstrip("/").split("/")[-1] for u in fb.detail_urls] == ["1000000000000098"]


def test_item_text_fills_year_and_mileage_when_vehicle_fields_are_empty():
    car = RawCar(source="facebook", source_id="1", city_slug="casablanca", url="u", title="")
    car = fbmod._with_text_hints(
        fbmod.replace(car, title="206 plus mazot", description="model 2013, 180 000 km, mazot")
    )
    assert (car.year, car.mileage_km, car.brand) == (2013, 180000, "Peugeot")


def test_titles_are_one_line():
    item = ITEM.replace("Dacia Logan 2016 diesel", "Dacia Logan 2016\\nkyna f casa")
    car = parse_item(item, _base())
    assert car.title == "Dacia Logan 2016 kyna f casa"
