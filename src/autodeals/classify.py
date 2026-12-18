"""Which listings to hide by default (they stay one click away on the page)."""
from __future__ import annotations

from .models import RawCar
from .parsing import looks_like_rental_or_service, parse_condition


def hidden_reason(car: RawCar) -> str | None:
    """"rental" for rental / chauffeur / service ads, "damaged" for wrecks and parts cars, else None."""
    if looks_like_rental_or_service(car.title):
        return "rental"
    text = " ".join(x for x in (car.title, car.description) if x)
    if parse_condition(text) == "damaged":
        return "damaged"
    return None
