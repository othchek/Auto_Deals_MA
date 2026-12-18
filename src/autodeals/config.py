"""Paths and the cities to search. Owned by the supervisor — workers: do not edit."""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DB_PATH = PROJECT_ROOT / "data" / "autodeals.db"
PROFILE_DIR = PROJECT_ROOT / "browser-profile"  # the user's Facebook session — never commit
PORT = 8766  # apartment-hunter uses 8765; both can run side by side

# Avito geo slugs: https://www.avito.ma/fr/<slug>/voitures-à_vendre
AVITO_CITIES: tuple[str, ...] = (
    "casablanca", "rabat", "marrakech", "tanger", "agadir", "fes", "meknes", "kenitra",
    "tetouan", "oujda", "mohammedia", "sale", "temara", "el_jadida",
    # Avito spells it fquih_ben_saleh; other spellings silently fall back to all of Morocco
    "khouribga", "beni_mellal", "fquih_ben_saleh",
)
AVITO_MAX_PAGES = 5  # search pages per city per run (newest first), ~170 ads: a day of Casablanca

# Facebook Marketplace location slugs (a numeric location id also works in the same slot).
FACEBOOK_CITIES: tuple[str, ...] = ("casablanca", "rabat", "marrakech", "tangier", "fes", "agadir")
FACEBOOK_MAX_DETAILS = 30  # item pages per RUN, shared by every city

INTERVALS = {"avito": timedelta(hours=6), "facebook": timedelta(hours=12)}
FACEBOOK_MIN_GAP = timedelta(hours=1)  # even "Refresh now" never hits Facebook more often

PRICE_FLOOR_MAD = 5000  # below this (or no price) a listing is kept but sorts last by price
