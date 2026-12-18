"""Which listings to hide by default (they stay one click away on the page)."""
from __future__ import annotations

import re

from .models import RawCar
from .parsing import looks_like_rental_or_service, parse_condition

# Motorcycles, scooters, quads, trucks, trailers and the like. Facebook's car filter lets them through.
# Small vans people buy as family cars (Dokker, Kangoo, Vito, Staria) are cars here.
NOT_A_CAR_RE = re.compile(
    r"\b(motos?|motocyclette|motorcycle|scooters?|quads?|camions?|tracteurs?|remorques?|"
    r"semi[\s-]?remorque|frigo|frigorifique|autocar|minibus\s+\d{2}\s*places|jet\s*ski|bateau|v[ée]lo|"
    r"kawasaki|ducati|harley|ktm|vespa|piaggio|kymco|sym|tmax|t-max|yamaha|triporteurs?|tricycles?|"
    r"massey\s*ferguson|motoculteur|"
    r"cbr\s*\d+|gsx[\s-]?r?\s*\d*|mt[\s-]?(?:07|09|10)|z\s?(?:650|750|800|900|1000))\b"
    r"|دراجة|موتور|سكوتر|شاحنة",
    re.IGNORECASE,
)


def hidden_reason(car: RawCar) -> str | None:
    """"rental" for rental / chauffeur / service ads, "not_a_car" for motorcycles, trucks and the like,
    "damaged" for wrecks and parts cars, else None."""
    if looks_like_rental_or_service(car.title):
        return "rental"
    if car.title and NOT_A_CAR_RE.search(car.title):
        return "not_a_car"
    text = " ".join(x for x in (car.title, car.description) if x)
    if parse_condition(text) == "damaged":
        return "damaged"
    return None
