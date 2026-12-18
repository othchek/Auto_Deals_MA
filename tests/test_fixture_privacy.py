"""Committed fixtures must hold no session data and no personal data (Law 09-08)."""
import importlib.util
import json
import re
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"
FACEBOOK = sorted(p for p in (FIXTURES / "facebook").glob("*.html") if not p.name.startswith("raw_"))
AVITO = sorted(p for p in (FIXTURES / "avito").glob("*.html") if not p.name.startswith("raw_"))
ALL = sorted(p for p in FIXTURES.rglob("*.html") if not p.name.startswith("raw_"))

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE = re.compile(r"(?<![\d+])(?:(?:\+|00)[ .\-]?212[ .\-]?|0)[5-7](?:[ .\-]?\d){8}(?!\d)")
PLACEHOLDER_PHONE = "0600000000"


@pytest.mark.parametrize("path", FACEBOOK, ids=lambda p: p.name)
def test_facebook_fixtures_hold_no_session_data(path):
    s = path.read_text(encoding="utf-8")
    for marker in ("c_user", "xs=", "fb_dtsg", "DTSGInitialData", "access_token", '"lsd"', "jazoest", "datr"):
        assert marker not in s, marker
    assert "@" not in s and not _EMAIL.search(s)


@pytest.mark.parametrize("path", FACEBOOK, ids=lambda p: p.name)
def test_facebook_actor_ids_are_placeholders(path):
    s = path.read_text(encoding="utf-8")
    ids = re.findall(r'"__typename":\s*"(?:User|Page|Actor)"[^{}]*?"(?:id|user_id)":\s*"(\d+)"', s)
    names = re.findall(r'"__typename":\s*"(?:User|Page|Actor)"[^{}]*?"name":\s*"([^"]*)"', s)
    assert set(ids) <= {"1"} and set(names) <= {"Seller"}


def test_facebook_fixtures_exist():
    names = {p.name for p in FACEBOOK}
    assert {"search_casablanca.html", "logged_out.html", "empty_search.html"} <= names
    assert any(n.startswith("item_") for n in names)


@pytest.mark.parametrize("path", ALL, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_fixture_has_no_phone_numbers(path):
    found = {re.sub(r"\D", "", m)[-9:] for m in _PHONE.findall(path.read_text(encoding="utf-8"))}
    assert found <= {PLACEHOLDER_PHONE[1:]}


# Avito: seller names, ids, logos, profile links are scrubbed by tests/fixtures/avito/make_fixtures.py

_SPEC = importlib.util.spec_from_file_location("avito_make_fixtures", FIXTURES / "avito" / "make_fixtures.py")
avito_sanitizer = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(avito_sanitizer)


def _planted(seller: dict, outside: str = "") -> str:
    data = {"props": {"pageProps": {"componentProps": {"adInfo": {"ad": {"listId": "1", "seller": seller}}}}}}
    script = f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script>'
    return f"<html>{outside}{script}</html>"


@pytest.mark.parametrize(
    "page",
    [
        _planted({"accountId": "6332477", "name": "nadia"}),
        _planted({"storeId": "6809", "name": "Vendeur", "website": "https://instagram.com/x"}),
        _planted({"name": "Vendeur", "img": "https://content.avito.ma/stores/c1/abc.jpg"}),
        _planted({"name": "Vendeur"}, '<a href="/fr/profil/garage-x-9434893">Voir</a>'),
        _planted({"name": "Vendeur"}, '<img src="https://content.avito.ma/stores/1e/abc.jpg">'),
        _planted({"name": "Vendeur"}, "<p>appelez le 0612345678</p>"),
        _planted({"name": "Vendeur"}, r'<script>x="{\"seller_name\":\"Garage X\"}"</script>'),
    ],
)
def test_avito_leak_detector_catches_planted_values(page):
    assert avito_sanitizer.seller_leaks(page)


def test_avito_scrub_output_passes_detector():
    page = _planted(
        {"id": "6332477", "name": "Garage Nadia", "img": "https://x/y.jpg",
         "phone": {"number": "0661234567"}},
        '<p>Garage Nadia</p><a href="/fr/profil/nadia-6332477">Voir</a>'
        '<img src="https://content.avito.ma/stores/aa/logo.jpg">',
    )
    clean = avito_sanitizer.scrub(page)
    assert avito_sanitizer.seller_leaks(clean) == []
    assert "Garage Nadia" not in clean and "6332477" not in clean and "0661234567" not in clean


@pytest.mark.parametrize("path", AVITO, ids=lambda p: p.name)
def test_avito_fixture_has_no_seller_personal_data(path):
    assert avito_sanitizer.seller_leaks(path.read_text(encoding="utf-8")) == []
