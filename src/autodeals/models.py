"""Shared data model. Owned by the supervisor — workers: do not edit."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

Source = Literal["avito", "facebook"]
SOURCES: tuple[str, ...] = ("avito", "facebook")

Fuel = Literal["diesel", "gasoline", "hybrid", "electric", "lpg", "other"]
FUELS: tuple[str, ...] = ("diesel", "gasoline", "hybrid", "electric", "lpg", "other")

Transmission = Literal["manual", "automatic"]
TRANSMISSIONS: tuple[str, ...] = ("manual", "automatic")

BodyType = Literal["sedan", "hatchback", "suv", "coupe", "convertible", "wagon", "pickup", "van"]
BODY_TYPES: tuple[str, ...] = ("sedan", "hatchback", "suv", "coupe", "convertible", "wagon", "pickup", "van")

# Why a listing is hidden, in precedence order (see CarRow.hidden_kind).
#   not_interested: the user said so; rental: rental / chauffeur / service ad, not a car for sale;
#   not_a_car: motorcycle, scooter, quad, truck, trailer;
#   damaged: accidenté / pour pièces / épave; stale: not seen in the last few successful runs.
HIDDEN_KINDS: tuple[str, ...] = ("not_interested", "rental", "not_a_car", "damaged", "stale")

UserStatus = Literal["favourite", "not_interested"]
USER_STATUSES: tuple[str, ...] = ("favourite", "not_interested")

SORTS: tuple[str, ...] = ("newest", "price_asc", "price_desc", "mileage_asc", "year_desc")


@dataclass
class RawCar:
    """What a scraper produces. Unknown values stay None."""

    source: Source
    source_id: str
    city_slug: str  # the configured city whose search found it
    url: str
    title: str
    description: str | None = None
    price_mad: int | None = None
    year: int | None = None
    mileage_km: int | None = None
    brand: str | None = None
    model: str | None = None
    fuel: Fuel | None = None
    transmission: Transmission | None = None
    body_type: BodyType | None = None
    color: str | None = None
    first_owner: bool | None = None
    city: str | None = None  # city as the ad states it ("Casablanca")
    photos: list[str] = field(default_factory=list)
    posted_at: datetime | None = None
    hidden_reason: str | None = None  # "rental" | "not_a_car" | "damaged" | None, set by classify


@dataclass
class ScrapeResult:
    cars: list[RawCar]
    status: Literal["ok", "login_required", "error"]
    error: str | None = None


_EPOCH = datetime(1970, 1, 1)


@dataclass
class CarRow(RawCar):
    """A stored listing."""

    id: int = 0
    stale: bool = False
    first_seen: datetime = _EPOCH
    last_seen: datetime = _EPOCH
    user_status: UserStatus | None = None
    note: str | None = None
    prev_price: int | None = None  # price before the last change
    price_changed_at: datetime | None = None

    @property
    def price_drop(self) -> int | None:
        """MAD the price went down at its last change, or None."""
        if self.prev_price is not None and self.price_mad is not None and self.price_mad < self.prev_price:
            return self.prev_price - self.price_mad
        return None

    @property
    def hidden_kind(self) -> str | None:
        if self.user_status == "not_interested":
            return "not_interested"
        if self.hidden_reason in HIDDEN_KINDS:
            return self.hidden_reason
        if self.stale:
            return "stale"
        return None


@dataclass
class CarFilter:
    brand: str | None = None
    model: str | None = None
    min_year: int | None = None
    max_year: int | None = None
    min_price: int | None = None
    max_price: int | None = None
    max_mileage: int | None = None
    city: str | None = None  # matches CarRow.city, case-insensitive
    sources: tuple[str, ...] = SOURCES
    fuel: str | None = None
    transmission: str | None = None
    favourites_only: bool = False
    show: str = "visible"  # "visible" or one of HIDDEN_KINDS
    sort: str = "newest"  # one of SORTS
