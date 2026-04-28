"""Avito.ma cars scraper.

Avito.ma puts the cars-for-sale section behind /<city>/voitures-à_vendre.
Listing cards expose: title, price, location, image count. Year/mileage/fuel
are sometimes shown as small badges on the card; when they are, we capture
them — but we always visit the detail page to harvest the structured spec
table, which has the canonical values plus extras (transmission, body type,
condition, first-owner flag, color).
"""
from __future__ import annotations

import logging
import re

from playwright.async_api import Page

from scraper.base import BaseScraper, RawCarListing, ScrapeRoute

logger = logging.getLogger(__name__)


# Avito's geo slugs — we crawl the major Moroccan cities plus the catch-all
# /maroc/ feed to reach smaller cities.
AVITO_CITIES = [
    "maroc",
    "casablanca",
    "rabat",
    "marrakech",
    "tanger",
    "agadir",
    "fes",
    "meknes",
    "kenitra",
    "tetouan",
    "oujda",
    "mohammedia",
    "sale",
    "temara",
    "el_jadida",
    "berrechid",
    "settat",
    "nador",
    "beni_mellal",
    "khouribga",
    "safi",
    "essaouira",
]


class AvitoCarsScraper(BaseScraper):
    """Scraper for Avito.ma /voitures-à_vendre across Moroccan cities."""

    @property
    def source_name(self) -> str:
        return "avito"

    def get_page_url(self, page_num: int) -> str:
        base = "https://www.avito.ma/fr/maroc/voitures-à_vendre"
        return base if page_num == 1 else f"{base}?o={page_num}"

    def get_routes(self) -> list[ScrapeRoute]:
        routes: list[ScrapeRoute] = []
        for city in AVITO_CITIES:
            routes.append(ScrapeRoute(
                label=f"{city}/voitures-à_vendre",
                base_url=f"https://www.avito.ma/fr/{city}/voitures-à_vendre",
            ))
        return routes

    async def extract_listings(self, page: Page) -> list[RawCarListing]:
        listings: list[RawCarListing] = []

        # Force lazy-loaded cards into the DOM.
        for _ in range(3):
            await page.evaluate("window.scrollBy(0, 1000)")
            await page.wait_for_timeout(700)

        data = await page.evaluate('''() => {
            const cards = document.querySelectorAll('a[href*=".htm"]');
            return Array.from(cards).map(card => {
                const href = card.getAttribute('href') || '';
                const idMatch = href.match(/(\\d{7,})\\.htm/);
                if (!idMatch) return null;
                if (!/voitures/i.test(href)) return null;

                const ptags = Array.from(card.querySelectorAll('p')).map(p => p.innerText.trim());
                const seen = new Set();
                const spans = [];
                card.querySelectorAll('span').forEach(s => {
                    const t = s.innerText.trim();
                    if (t && !seen.has(t) && t.length > 1) {
                        seen.add(t);
                        spans.push(t);
                    }
                });
                const imgs = card.querySelectorAll('img').length;

                return {
                    externalId: idMatch[1],
                    href: href.startsWith('http') ? href : 'https://www.avito.ma' + href,
                    ptags,
                    spans,
                    imgCount: imgs,
                };
            }).filter(x => x !== null);
        }''')

        for item in data:
            try:
                listing = self._parse_card(item)
                if listing:
                    listings.append(listing)
            except Exception:
                logger.debug("Failed to parse Avito car card", exc_info=True)
                continue

        # Dedup within the page (Avito sometimes renders the same card twice
        # because of "ad de la semaine" promo blocks).
        seen: set[str] = set()
        unique: list[RawCarListing] = []
        for listing in listings:
            if listing.external_id in seen:
                continue
            seen.add(listing.external_id)
            unique.append(listing)
        return unique

    def _parse_card(self, item: dict) -> RawCarListing | None:
        ptags: list[str] = item["ptags"]
        spans: list[str] = item["spans"]

        title = None
        price_text = None
        location_text = None
        city = None
        region = None

        for i, p in enumerate(ptags):
            if " dans " in p:
                location_text = p
                # Title typically follows the location ptag, price follows title
                if i + 1 < len(ptags):
                    title = ptags[i + 1]
                if i + 2 < len(ptags):
                    price_text = ptags[i + 2]
                break

        if not title:
            candidates = [
                p for p in ptags
                if "il y a" not in p and " dans " not in p and len(p) > 5
            ]
            if candidates:
                title = max(candidates, key=len)
        if not title:
            return None

        # "Voitures dans Casablanca, Maarif" — for cars the second part is
        # typically a neighbourhood, but treat it as 'region' since it isn't
        # a meaningful pricing dimension here (cars travel).
        if location_text:
            m = re.search(r"dans\s+(.+)", location_text)
            if m:
                parts = [p.strip() for p in m.group(1).split(",")]
                if parts:
                    city = parts[0]
                if len(parts) >= 2:
                    region = parts[1]

        if not price_text:
            for p in ptags:
                if re.search(r"\d.*DH", p):
                    price_text = p
                    break
        if price_text and "\n" in price_text:
            price_text = price_text.split("\n")[0].strip()

        # Best-effort badge extraction off the listing card. Detail
        # enrichment will overwrite these with canonical values.
        year_text = None
        mileage_text = None
        fuel_text = None
        for s in spans:
            if not year_text and re.search(r"\b(19[7-9]\d|20[0-4]\d)\b", s):
                year_text = s
            if not mileage_text and re.search(r"\d.*km", s, re.IGNORECASE):
                mileage_text = s
            if not fuel_text and re.search(r"diesel|essence|hybrid|gpl|électrique|electrique",
                                           s, re.IGNORECASE):
                fuel_text = s

        return RawCarListing(
            external_id=item["externalId"],
            source="avito",
            url=item["href"],
            title=title,
            price_text=price_text,
            year_text=year_text,
            mileage_text=mileage_text,
            fuel_text=fuel_text,
            location_text=location_text,
            city=city,
            region=region,
            image_count=item["imgCount"],
        )

    async def enrich_detail(self, page: Page, listing: RawCarListing) -> None:
        """Visit a listing's detail page and pull structured spec fields.

        The detail page on Avito.ma renders a definition list of label/value
        pairs (Année-Modèle, Kilométrage, Type de carburant, Boîte de
        vitesses, Carrosserie, ...). We extract them all in one
        page.evaluate() call and stash anything we recognize into the
        RawCarListing fields.
        """
        try:
            await page.goto(listing.url, wait_until="domcontentloaded", timeout=30000)
            await page.wait_for_timeout(800)
        except Exception:
            return

        data = await page.evaluate('''() => {
            const out = { specs: {}, description: null };

            // Avito puts each spec as `<li>...<span>label</span><span>value</span>...</li>`.
            // Different theme builds use slightly different DOM, so be liberal:
            // walk every <li> with two spans and collect the pair.
            document.querySelectorAll('li').forEach(li => {
                const spans = li.querySelectorAll('span');
                if (spans.length >= 2) {
                    const label = spans[0].innerText.trim();
                    const value = spans[spans.length - 1].innerText.trim();
                    if (label && value && label !== value) {
                        out.specs[label.toLowerCase()] = value;
                    }
                }
            });

            const descEl = document.querySelector('[class*="description"], [class*="Description"]');
            if (descEl) out.description = descEl.innerText.trim();

            return out;
        }''')

        specs: dict[str, str] = data.get("specs", {})

        def lookup(*keys: str) -> str | None:
            for k in keys:
                for spec_label, spec_value in specs.items():
                    if k in spec_label and spec_value:
                        return spec_value
            return None

        listing.year_text = lookup("année", "annee", "year") or listing.year_text
        listing.mileage_text = lookup("kilométrage", "kilometrage", "mileage") or listing.mileage_text
        listing.fuel_text = lookup("carburant", "fuel", "type de carburant") or listing.fuel_text
        listing.transmission_text = lookup("boîte", "boite", "transmission") or listing.transmission_text
        listing.body_text = lookup("carrosserie", "type de véhicule", "body") or listing.body_text
        listing.doors_text = lookup("nombre de portes", "portes", "doors") or listing.doors_text
        listing.power_text = lookup("puissance fiscale", "puissance", "horsepower")
        listing.color = lookup("couleur", "color") or listing.color
        listing.condition_text = lookup("état", "etat", "condition") or listing.condition_text

        first_owner_raw = lookup("première main", "premiere main", "first owner")
        if first_owner_raw:
            listing.first_owner = first_owner_raw.strip().lower() in {"oui", "yes", "true"}

        if data.get("description"):
            listing.description = data["description"]
