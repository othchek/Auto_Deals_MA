from pydantic import BaseModel

from app.schemas.car import CarResponse


class DealResponse(CarResponse):
    """A hot deal — same shape as a car listing, but with the calculated
    savings amount (in MAD) attached as a convenience for the UI."""

    savings_mad: float | None = None
    savings_pct: float | None = None
