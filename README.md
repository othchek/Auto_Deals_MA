# Auto Deals MA

Car ads from **Avito.ma** and **Facebook Marketplace** on one local page, as a filtered list.
No price model, no deal score: it collects the ads, hides the obvious noise, and lets you filter.

## Setup

```bash
uv sync
uv run playwright install chromium   # only needed for Facebook
```

## Commands

```bash
uv run autodeals scrape [--source avito|facebook] [--city SLUG]   # scrape into data/autodeals.db
uv run autodeals serve [--port 8766]                              # page on http://127.0.0.1:8766 + scheduler
uv run autodeals status                                           # last run per source and city
uv run autodeals login-facebook                                   # log in to Facebook by hand, once
```

Cities are in `src/autodeals/config.py` (`AVITO_CITIES`, `FACEBOOK_CITIES`).

### Facebook

`login-facebook` opens a visible browser. Log in yourself, then close the window. The session is kept in
`browser-profile/` (git-ignored, never commit it). Facebook is only scraped when that profile exists.
When the session expires, `status` and the page say so; run `login-facebook` again.

Traffic is kept low on purpose: one search page per city, at most 30 ad pages per run with 2–6 s pauses,
a Facebook scrape every 12 hours, and never more than once an hour even with "Refresh now".
Avito is scraped every 6 hours (3 search pages per city).

## The page

Filter by brand and model, year, price, mileage, city, site, fuel and gearbox; sort by newest, price,
mileage or year. Mark cars as favourite or not interested and add notes. A badge shows price drops.
Ads with no price or under 5 000 MAD are kept but sorted last when sorting by price.

Some ads are hidden by default, each kind one click away in the sidebar:

- **Rentals & services**: rental, chauffeur or service ads, not cars for sale
- **Motorcycles & trucks**: motorcycles, scooters, quads, trucks and trailers that slip past
  Facebook's car filter (family vans like Dokker or Kangoo stay visible)
- **Damaged / for parts**: accidentée, pour pièces, épave, en panne (ads that *deny* damage, like
  "jamais accidentée", stay visible)
- **No longer listed**: not seen in the last 3 successful scrapes of its city
- **Not interested**: the ones you dismissed

## Run it in the background (systemd user service)

```bash
deploy/install.sh     # installs and starts auto-deals.service (serve on port 8766)
deploy/uninstall.sh
journalctl --user -u auto-deals -f
```

Run `install.sh` from the main checkout: it writes the repo path into the unit.

## Development

```bash
uv run pytest -q              # offline tests, never touch the network
uv run ruff check src tests
```

Layout: `src/autodeals/` holds `models.py` and `config.py` (shared contract), `parsing.py` (text to values),
`classify.py` (what to hide), `scrapers/{avito,facebook}.py`, `storage.py` (SQLite), `pipeline.py`
(runs and scheduler), `cli.py`, and `web/` (FastAPI page). Design: `docs/superpowers/specs/`, plan:
`docs/superpowers/plans/`.
