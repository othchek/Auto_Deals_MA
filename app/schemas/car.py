from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class CarBase(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    external_id: str
    source: str
    url: str | None = None
    title: str
    price: float | None = None
    currency: str = "MAD"

    year: int | None = None
    mileage_km: int | None = None
    brand: str | None = None
    model: str | None = None
    fuel: str | None = None
    transmission: str | None = None
    body_type: str | None = None
    doors: int | None = None
    power_hp: int | None = None
    condition: str | None = None
    color: str | None = None
    first_owner: bool | None = None

    city: str | None = None
    region: str | None = None

    age_years: int | None = None
    image_count: int = 0

    is_active: bool = True
    is_outlier: bool = False

    estimated_price: float | None = None
    estimated_price_low: float | None = None
    estimated_price_high: float | None = None
    deal_score: float | None = None
    deal_classification: str = "unknown"
    valuation_confidence: float | None = None
    valuation_method: str | None = None
    valuation_updated_at: datetime | None = None

    first_seen_at: datetime
    last_seen_at: datetime
    created_at: datetime


class CarResponse(CarBase):
    pass


class CarListResponse(BaseModel):
    items: list[CarResponse]
    total: int
    page: int
    page_size: int
    pages: int


class CarPriceHistoryItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    price: float
    recorded_at: datetime


class CarDetailResponse(CarBase):
    description: str | None = None
    price_history: list[CarPriceHistoryItem] = []
