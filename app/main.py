import logging
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.router import api_router
from config.settings import get_settings

settings = get_settings()

logging.basicConfig(
    level=logging.DEBUG if settings.api_debug else logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

DESCRIPTION = """
# Auto Deals MA — Moroccan Car Deals Intelligence

Find underpriced cars on Avito.ma in real time. The platform scrapes
Moroccan car listings, trains a gradient-boosting price model on the
clean subset, and surfaces the cars priced furthest below their
predicted fair value.

## Endpoints

- `/api/v1/deals/hot` — top hot deals right now (Avito link included)
- `/api/v1/cars` — browse / filter every active listing
- `/api/v1/search?q=...` — full-text search
- `/api/v1/valuation?car_id=...` — get the model's price estimate for a car
- `/api/v1/stats/summary` — market-level totals
- `/api/v1/stats/brands` — per-brand breakdown
- `/api/v1/stats/cities` — per-city breakdown

## Dashboard

Open [/dashboard](/dashboard) for the Hot Deals UI.
"""

app = FastAPI(
    title="Auto Deals MA",
    description=DESCRIPTION,
    version="0.1.0",
    docs_url="/docs",
    redoc_url="/redoc",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router)

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logging.getLogger(__name__).error("Unhandled error: %s", exc, exc_info=True)
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


@app.get("/health", tags=["system"])
async def health_check():
    return {"status": "ok", "service": "auto-deals-ma"}


_NO_CACHE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    "Pragma": "no-cache",
    "Expires": "0",
}


@app.get("/", include_in_schema=False)
async def root():
    return FileResponse(str(STATIC_DIR / "index.html"), headers=_NO_CACHE_HEADERS)


@app.get("/dashboard", include_in_schema=False)
async def dashboard():
    return FileResponse(str(STATIC_DIR / "index.html"), headers=_NO_CACHE_HEADERS)
