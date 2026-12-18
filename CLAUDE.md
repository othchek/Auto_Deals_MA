# Auto Deals MA

Scrapes car ads from Avito.ma and Facebook Marketplace into SQLite and shows them as a filtered list on a local page (http://127.0.0.1:8766). No price model, no deal score.

- Spec: `docs/superpowers/specs/2026-11-30-simple-scraper-design.md`
- Plan: `docs/superpowers/plans/2026-12-18-simple-scraper.md`. Track S is scrapers, track B is brains.
- Reference to imitate (never import): `~/Projects/apartment-hunter`.

## Commands

- `uv sync` installs the dependencies.
- `uv run pytest -q` runs the tests. They must pass and must never use the network.
- `uv run ruff check src tests` must be clean.
- `uv run autodeals ...` runs the CLI.

## Rules for workers

- **Do not edit `src/autodeals/models.py` or `src/autodeals/config.py`.** The supervisor owns them. If you need a change, stop and say what and why.
- TDD: failing test, watch it fail, implement, watch it pass, commit. Small conventional commits, **no `Co-Authored-By` trailer**.
- All datetimes are naive local time (`datetime.now()`, no tzinfo).
- Scrapers never set `hidden_reason`; storage recomputes it on the merged row. Upsert never overwrites a known value with None.
- Keep Facebook traffic low: one search page per city, at most 30 item pages per run, 2–6 s between requests, at most every 12 h, never more than once per hour. Never automate the Facebook login.
- Fixtures live in `tests/fixtures/<source>/`. Facebook fixtures are hand-written/anonymised. Never commit `data/`, `browser-profile/` or a raw Facebook page.
