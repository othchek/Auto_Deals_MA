# Auto Deals MA

> Find underpriced cars on Avito.ma — the ML-driven car-deals dashboard for Morocco.

Auto Deals MA scrapes the Avito.ma /voitures section across every major Moroccan city, trains a gradient-boosting price model on the clean subset, and surfaces the cars priced furthest below their predicted fair value. Every hot deal links straight back to the original Avito listing.

This project is a sibling of the [3aqar Analytics](../Real_Estate_PR) real-estate platform — it reuses the same architecture (Playwright scraper + per-route flush, Postgres, Redis cache, Celery beat, scikit-learn pipeline, FastAPI dashboard) and adapts it for the car market.

---

## What it does

1. **Scrapes** Avito.ma `voitures-à_vendre` across 22 city slugs every 6 hours, including a per-listing detail-page visit to harvest the structured spec table (year, mileage, fuel, transmission, body type, condition).
2. **Cleans** the data — drops rentals, chauffeur services, accident-damage ads, and per-(brand, model, year) IQR outliers before training.
3. **Trains** a `GradientBoostingRegressor` on `log(price)` using `(year, age_years, mileage_km, doors, power_hp, brand, model, fuel, transmission, body_type, city, condition)`. Five-fold CV gives MAPE-grounded confidence per prediction.
4. **Valuates** every active car against the model and writes `deal_score`, `deal_classification`, and `valuation_confidence` back onto the row — so the dashboard's Hot Deals query is one indexed sort, not a per-request ML call.
5. **Verifies** every active listing every 4 hours by following its Avito URL — sold/removed listings get hard-deleted, so the dashboard is strictly a "for sale right now" view.
6. **Surfaces** the result in a dashboard with global filters (brand, city, year, budget, confidence floor) and a model browser that drills straight into the underpriced listings of the chosen brand+model, with direct Avito links on every card.

---

## Architecture

```
Playwright scraper ──► ingest_listings ──► Postgres ──┐
        ▲                                              │
        │ Celery beat (every 6h)                       │
                                                       ▼
                                          analytics → IQR outliers
                                          aggregates → BrandModelStat
                                          train_price_model → joblib
                                          revaluate_all → deal_score
                                          verify_listings → drop sold rows
                                                       │
                                                       ▼
                                                  FastAPI ──► /dashboard
                                                       │
                                                       ▼
                                                Redis cache
```

| Layer       | Files                                                                                  |
|-------------|----------------------------------------------------------------------------------------|
| Scraper     | `scraper/base.py`, `scraper/spiders/avito_cars.py`, `scraper/utils/parsing.py`         |
| Models      | `models/car.py` (Car, CarPriceHistory, BrandModelStat)                                 |
| Services    | `services/{ingestion,analytics,aggregates,price_model,valuation,listing_verifier}.py`  |
| API         | `app/main.py`, `app/api/endpoints/{cars,deals,search,valuation,stats}.py`              |
| Dashboard   | `static/index.html` (vanilla, no build step, browse-by-model UX)                       |
| Workers     | `workers/{celery_app,tasks}.py` — Celery beat + tasks                                  |

---

## Run it

### With Docker (recommended)

```bash
cp .env.example .env
docker compose up --build
```

This brings up Postgres, Redis, the FastAPI API (Alembic migrations run automatically on boot), the Celery worker, and the beat scheduler. Open the dashboard at:

- Dashboard: http://localhost:8001/dashboard
- API docs:  http://localhost:8001/docs

Ports are intentionally offset from the real-estate project so the two stacks can run side by side:

| Service     | Real Estate | Auto Deals MA |
|-------------|-------------|---------------|
| API         | 8000        | **8001**      |
| Postgres    | 5432        | **5433**      |
| Redis       | 6379        | **6380**      |

### First run

The dashboard will be empty until the scraper has ingested some data and the model has trained. Trigger a first scrape manually:

```bash
docker compose exec worker celery -A workers.celery_app call workers.tasks.scrape_avito_cars
docker compose exec worker celery -A workers.celery_app call workers.tasks.process_data_pipeline
docker compose exec worker celery -A workers.celery_app call workers.tasks.verify_listings
```

After ~10 minutes (depending on detail-page enrichment), refresh the dashboard. The model needs at least `MODEL_MIN_TRAINING_ROWS` (default 200) clean rows before it'll train; before then, deal-score columns stay null.

For a faster first taste, drop scrape volume in `.env`:

```bash
SCRAPER_MAX_PAGES=3        # default 20 — pages per route
SCRAPER_FLUSH_EVERY_PAGES=2 # default 5 — DB flush cadence inside a route
```

---

## Hot Deal definition

A car is flagged **undervalued** when `actual_price ≤ 0.80 × estimated_price` — priced at least 20% below what the model thinks it should sell for.

The estimate is the mean of the GBM's prediction in log-space; confidence is derived from cross-validated MAPE plus coverage of the brand/model/city in training. With small datasets (under ~1000 rows) confidence sits around 0.3-0.4 across the board, so the dashboard's "Min. confidence" filter defaults to **Any** — raise it once the dataset is large enough to be picky.

The thresholds live in `services/valuation.py`:

```python
UNDERVALUED_THRESHOLD = 0.80   # price ratio
OVERPRICED_THRESHOLD  = 1.25
```

---

## Endpoints

| Method | Path                              | What                                                                |
|--------|-----------------------------------|---------------------------------------------------------------------|
| GET    | `/api/v1/deals/hot`               | Top hot deals (sorted by % savings, optionally filter by brand/model) |
| GET    | `/api/v1/deals/by_model`          | Every (brand, model) bucket — counts, deal count, avg savings, year span |
| GET    | `/api/v1/cars`                    | Browse / filter listings — supports `brand`, `model`, `sort=deal_score_desc` |
| GET    | `/api/v1/cars/{id}`               | Full detail + price history                                         |
| GET    | `/api/v1/search?q=...`            | Full-text search                                                    |
| GET    | `/api/v1/valuation?car_id=...`    | One-shot ML valuation                                               |
| GET    | `/api/v1/stats/summary`           | Dashboard hero numbers                                              |
| GET    | `/api/v1/stats/brands`            | Per-brand stats — used to populate the brand dropdown               |
| GET    | `/api/v1/stats/cities`            | Per-city stats                                                      |

Full OpenAPI at `/docs`.

---

## Dashboard UX

The dashboard at `/dashboard` is a single-file vanilla HTML page (no build step). Three layers stacked top-to-bottom:

1. **Summary cards** — total active inventory, undervalued count, median price/year/mileage, model accuracy.
2. **Global filter bar** — Brand, City, Year ≥, Budget, Min. confidence, "only models with deals" toggle, **Reset filters** button. Filters cascade into both the model browser and the listings grid.
3. **Browse by Model** — every (brand, model) currently in the active inventory shown as a clickable card. Models with current deals get a green border and 🔥 badge.
4. **Listings grid** (appears once you pick a brand or click a model card) — every listing of the selected scope, sorted best-deal-first, color-coded by classification, each linking out to Avito.

Selecting a brand alone shows every listing of that brand. Clicking a model card narrows further. The breadcrumb at the top of the listings section shows the current scope.

---

## Periodic schedule (Celery beat)

| Task                       | Cron                       | What it does                                              |
|----------------------------|----------------------------|-----------------------------------------------------------|
| `scrape_avito_cars`        | every 6h, minute 0         | Scrape all 22 routes, flush every N pages                 |
| `process_data_pipeline`    | every 6h, minute 0 (h+1)   | Recompute age, IQR outliers, aggregates, train, revaluate |
| `mark_stale`               | daily 03:00                | Mark listings not re-seen in 21 days as inactive          |
| `train_model`              | daily 03:30                | Standalone retrain (safety net)                           |
| `revaluate`                | daily 03:45                | Standalone revaluation pass                               |
| `verify_listings`          | every 4h at minute 15      | Hit each active URL, hard-delete sold/removed listings    |

---

## Adapting

- **Add a listing source:** drop a new spider into `scraper/spiders/` that returns `RawCarListing` objects and add an enum value in `ListingSource`. The base scraper handles pagination, retries, dedup, and the per-route flush callback.
- **Deal thresholds:** tune the two constants in `services/valuation.py`.
- **Detail-page enrichment** is on by default (`SCRAPER_ENRICH_DETAILS=true`); disable for faster scrapes at the cost of missing year/mileage/fuel on listings whose card doesn't expose them.
- **Brand parser** lives in `scraper/utils/parsing.py` — `BRANDS` (explicit aliases) plus `BARE_MODEL_TO_BRAND` (Clio→Renault, Logan→Dacia, …) so titles that omit the brand still parse cleanly.
- **Listing verifier** lives in `services/listing_verifier.py`. Toggle `delete_dead=False` if you'd rather mark dead rows inactive instead of deleting them (preserves price history for analytics).

---

## Configuration (.env)

| Variable                         | Default                | Notes                                                  |
|----------------------------------|------------------------|--------------------------------------------------------|
| `DATABASE_URL` / `..._SYNC`      | postgres@localhost:5433 | Async + sync DSNs                                      |
| `REDIS_URL`                      | localhost:6380         | Cache + Celery broker                                  |
| `SCRAPER_MAX_PAGES`              | 20                     | Pages per route per run                                |
| `SCRAPER_FLUSH_EVERY_PAGES`      | 5                      | DB flush cadence inside a route                        |
| `SCRAPER_ENRICH_DETAILS`         | true                   | Visit each listing's detail page for full specs        |
| `SCRAPER_ENRICH_LIMIT_PER_PAGE`  | 15                     | Cap on detail-page visits per listing-page flush       |
| `SCRAPER_MIN_DELAY_MS` / `MAX_`  | 1500 / 4500            | Random pause between requests                          |
| `MODEL_MIN_TRAINING_ROWS`        | 200                    | Below this the model won't train, skipping silently    |
| `MODEL_DIR`                      | /app/model_artifacts   | Where the trained joblib files live                    |

---

## Tests

```bash
python tests/test_parsing.py
```

Pure-Python tests for the parsing layer — the place where text → typed-fields breakage would silently poison the ML model. Covers `parse_price`, `parse_year`, `parse_mileage`, `parse_brand_and_model` (including the bare-model fallback), `parse_fuel`, `parse_transmission`, `parse_body_type`, `parse_condition`, `normalize_city`, and the rental-title filter.

---

## Known limitations

- **Small-dataset price model.** With under ~1000 training rows, the GBM under-weights mileage relative to the categorical brand/model space (one-hot encoding produces hundreds of binary columns that dominate). High-mileage cars therefore look "undervalued" against an average-mileage baseline. Tightens naturally as the dataset grows; can be patched immediately by adding a post-prediction mileage adjustment in `services/price_model.py`.
- **No new-car retail anchor.** The estimate is "what comparable cars list for on Avito today", not manufacturer's price. Brand-new cars routinely look "overpriced" because the training set is dominated by used cars.
- **Junk titles.** Some sellers post location-only titles ("Mohammedia Hassania 1") with no car info. The Hot Deals view drops these by requiring `brand IS NOT NULL`, but they still appear in the raw `/cars` list.

---

## License

MIT
