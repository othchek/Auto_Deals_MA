"""Capture, trim and scrub the Avito fixtures.

This is the only code in the repo allowed to touch the network (the tests never do).

    uv run python tests/fixtures/avito/make_fixtures.py fetch   # 1 search + 2 detail pages -> raw_*.html
    uv run python tests/fixtures/avito/make_fixtures.py build   # raw_*.html -> search_casablanca.html,
                                                                #               detail_<id>.html

`raw_*` files are git-ignored. `build` keeps only what the parser reads (the
`__NEXT_DATA__` JSON and the `<link rel="next">`), drops the Next.js bulk the
parser ignores, and scrubs sellers' personal data (Law 09-08): name, account /
store ids, logo, website, address, profile links and phone numbers.
Tests import `scrub` and `seller_leaks` from this file.
"""
from __future__ import annotations

import json
import random
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
SEARCH_URL = "https://www.avito.ma/fr/casablanca/voitures-%C3%A0_vendre"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
)
N_DETAILS = 2
N_SEARCH_ADS = 30  # ads kept in the trimmed search fixture
N_DOM_CARDS = 8  # rendered cards kept for the DOM fallback

FAKE_NAME = "Vendeur"
FAKE_ID = "1"
PLACEHOLDER_PHONE = "06" + "0" * 8

SELLER_KEYS = {"seller", "userProfile", "owner", "user", "store", "shop"}
ID_KEYS = {"id", "uuid", "accountId", "storeId", "userId", "sellerId", "ownerId"}
DROP_KEYS = {
    "img", "logo", "avatar", "image", "website", "address", "profileUrl", "slug",
    "email", "description", "registrationDay", "regTime", "lastActivityAt",
}

_NEXT_DATA = re.compile(r'(<script id="__NEXT_DATA__"[^>]*>)(.*?)(</script>)', re.S)
_NEXT_LINK = re.compile(r'<link rel="next" href="[^"]+"\s*/?>')
_PHONE = re.compile(r"(?<!\d)(?:\+212|00212|0)[\s.-]?[5-7](?:[\s.-]?\d){8}(?!\d)")
_PROFILE_LINK = re.compile(r"/fr/profil/[^\"'?#<>\s]+")
_STORE_LINK = re.compile(r"boutique\?id=\d+")
_STORE_IMG = re.compile(r"https://content\.avito\.ma/stores/[^\"'\s<>?]+")
FAKE_STORE_IMG = "https://content.avito.ma/stores/vendeur.jpg"
_FLAT_FIELD = re.compile(
    r'(\\?"(?:seller|user|account|store|owner|profile)_(id|name|email)\\?"\s*:\s*)'
    r'(\\?"(?:[^"\\]|\\[^"])*\\?"|\d+)'
)


# ---------- network (fetch only) ----------

def fetch() -> None:
    import httpx

    client = httpx.Client(
        headers={"User-Agent": USER_AGENT, "Accept-Language": "fr-FR,fr;q=0.9"},
        follow_redirects=True,
        timeout=30,
    )
    r = client.get(SEARCH_URL)
    r.raise_for_status()
    (HERE / "raw_search_casablanca.html").write_text(r.text, encoding="utf-8")
    print(f"search: {len(r.text)} bytes")
    hrefs = re.findall(r'href="(https://www\.avito\.ma/fr/[^"]+_(\d{6,})\.htm)"', r.text)
    seen: dict[str, str] = {}
    for href, ad_id in hrefs:
        seen.setdefault(ad_id, href)
    for ad_id, href in list(seen.items())[:N_DETAILS]:
        time.sleep(random.uniform(2, 4))
        d = client.get(href)
        d.raise_for_status()
        (HERE / f"raw_detail_{ad_id}.html").write_text(d.text, encoding="utf-8")
        print(f"detail {ad_id}: {len(d.text)} bytes")


# ---------- scrub ----------

def _fake_flat(m: re.Match) -> str:
    prefix, kind, value = m.groups()
    if not value.strip('\\"').strip() or value.strip('\\"') in (FAKE_ID, FAKE_NAME):
        return m.group(0)
    q = '\\"' if value.startswith("\\") else '"'
    if kind == "id":
        return prefix + (FAKE_ID if value.isdigit() else f"{q}{FAKE_ID}{q}")
    return prefix + f"{q}{FAKE_NAME if kind == 'name' else ''}{q}"


def _scrub_seller(d: dict, names: set[str]) -> dict:
    out = dict(d)
    if isinstance(out.get("name"), str) and out["name"].strip():
        names.add(out["name"])
        out["name"] = FAKE_NAME
    for k in ID_KEYS & out.keys():
        if out[k] is not None:
            out[k] = FAKE_ID
    for k in DROP_KEYS & out.keys():
        if out[k] is not None:
            out[k] = None
    if isinstance(out.get("phone"), dict) and out["phone"].get("number"):
        out["phone"] = {**out["phone"], "number": PLACEHOLDER_PHONE}
    return out


def _walk(o, names: set[str]):
    if isinstance(o, dict):
        out = {}
        for k, v in o.items():
            if k in SELLER_KEYS and isinstance(v, dict):
                v = _scrub_seller(v, names)
            out[k] = _walk(v, names)
        return out
    if isinstance(o, list):
        return [_walk(v, names) for v in o]
    return o


def scrub(html: str) -> str:
    m = _NEXT_DATA.search(html)
    names: set[str] = set()
    if m:
        data = _walk(json.loads(m.group(2)), names)
        body = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
        html = html[: m.start(2)] + body + html[m.end(2):]
    for n in sorted({n for x in names for n in (x, x.strip())}, key=len, reverse=True):
        if len(n) >= 2 and n != FAKE_NAME:
            html = re.sub(rf"(?<!\w){re.escape(n)}(?!\w)", FAKE_NAME, html)
    html = _FLAT_FIELD.sub(_fake_flat, html)
    html = _PROFILE_LINK.sub("/fr/profil/vendeur-1", html)
    html = _STORE_LINK.sub("boutique?id=1", html)
    html = _STORE_IMG.sub(FAKE_STORE_IMG, html)
    return _PHONE.sub(PLACEHOLDER_PHONE, html)


def seller_leaks(html: str) -> list[str]:
    """Personal seller data still present (empty list = clean)."""
    leaks: list[str] = []

    def check(d: dict, path: str):
        name = d.get("name")
        if isinstance(name, str) and name.strip() not in ("", FAKE_NAME):
            leaks.append(f"{path}.name={name!r}")
        for k in ID_KEYS & d.keys():
            if d[k] not in (None, FAKE_ID):
                leaks.append(f"{path}.{k}={d[k]!r}")
        for k in DROP_KEYS & d.keys():
            if d[k] not in (None, ""):
                leaks.append(f"{path}.{k}={str(d[k])[:40]!r}")
        phone = d.get("phone")
        if isinstance(phone, dict) and phone.get("number") not in (None, PLACEHOLDER_PHONE):
            leaks.append(f"{path}.phone")

    def walk(o, path: str):
        if isinstance(o, dict):
            for k, v in o.items():
                if k in SELLER_KEYS and isinstance(v, dict):
                    check(v, f"{path}.{k}")
                walk(v, f"{path}.{k}")
        elif isinstance(o, list):
            for i, v in enumerate(o):
                walk(v, f"{path}[{i}]")

    m = _NEXT_DATA.search(html)
    if m:
        walk(json.loads(m.group(2)), "")
    leaks += [f"tracking {x.group(0)[:60]}" for x in _FLAT_FIELD.finditer(html)
              if _fake_flat(x) != x.group(0)]
    leaks += [f"link {x}" for x in _PROFILE_LINK.findall(html) if x != "/fr/profil/vendeur-1"]
    leaks += [f"link {x}" for x in _STORE_LINK.findall(html) if x != "boutique?id=1"]
    leaks += [f"logo {x}" for x in _STORE_IMG.findall(html) if x != FAKE_STORE_IMG]
    leaks += [f"phone {x.group(0)}" for x in _PHONE.finditer(html)
              if re.sub(r"\D", "", x.group(0))[-9:] != PLACEHOLDER_PHONE[1:]]
    return leaks


# ---------- trim ----------

def _trim_search(data: dict) -> dict:
    """Keep the first N ads of the result list; drop everything the parser never reads."""
    cp = data["props"]["pageProps"]["componentProps"]
    ads = (cp.get("ads") or {}).get("ads") or []
    details = ((cp.get("facetedSearchResponse") or {}).get("ads") or {}).get("details") or []
    new_cp: dict = {}
    if ads:  # the parser only takes the ad's link from this list
        new_cp["ads"] = {"ads": [{"listId": a.get("listId"), "href": a.get("href")}
                                 for a in ads[:N_SEARCH_ADS]]}
    if details:
        new_cp["facetedSearchResponse"] = {
            "ads": {"details": [{k: v for k, v in d.items() if k != "seller"}
                                for d in details[:N_SEARCH_ADS]]}
        }
    return {"props": {"pageProps": {"componentProps": new_cp}}, "page": data.get("page")}


def _trim_detail(data: dict) -> dict:
    ad = dict(data["props"]["pageProps"]["componentProps"]["adInfo"]["ad"])
    if isinstance(ad.get("seller"), dict):
        ad["seller"] = {k: v for k, v in ad["seller"].items() if k != "activeListings"}
    return {"props": {"pageProps": {"componentProps": {"adInfo": {"ad": ad}}}}, "page": data.get("page")}


def _dom_cards(html: str) -> str:
    """The first few rendered result cards (for the parser's DOM fallback)."""
    from selectolax.lexbor import LexborHTMLParser

    # Avito's <noscript><iframe .../></noscript> makes lexbor swallow the rest of the page
    tree = LexborHTMLParser(re.sub(r"<noscript>.*?</noscript>", "", html, flags=re.S))
    out, seen = [], set()
    for a in tree.css("a[href]"):
        m = re.search(r"_(\d{6,})\.htm", a.attributes.get("href") or "")
        if m and m.group(1) not in seen:
            seen.add(m.group(1))
            out.append(a.html or "")
        if len(out) >= N_DOM_CARDS:
            break
    return "\n".join(out)


def _rebuild(html: str, trim, cards: bool) -> str:
    m = _NEXT_DATA.search(html)
    if not m:
        sys.exit("no __NEXT_DATA__ in raw page")
    data = trim(json.loads(m.group(2)))
    body = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    link = _NEXT_LINK.search(html)
    head = '<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8">'
    head += (link.group(0) if link else "") + "</head><body>"
    dom = f'<div id="__next">\n{_dom_cards(html)}\n</div>\n' if cards else ""
    return f'{head}\n{dom}<script id="__NEXT_DATA__" type="application/json">{body}</script></body></html>\n'


def build() -> None:
    for raw in sorted(HERE.glob("raw_*.html")):
        name = raw.name.removeprefix("raw_")
        search = name.startswith("search_")
        # scrub the whole raw page first: it collects every seller name, then trim
        clean = scrub(raw.read_text(encoding="utf-8"))
        out = scrub(_rebuild(clean, _trim_search if search else _trim_detail, cards=search))
        left = seller_leaks(out)
        if left:
            sys.exit(f"{name} still leaking: {left[:5]}")
        (HERE / name).write_text(out, encoding="utf-8")
        print(f"{name}: {len(out)} bytes")


if __name__ == "__main__":
    {"fetch": fetch, "build": build}[sys.argv[1] if len(sys.argv) > 1 else "build"]()
