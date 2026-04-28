from pydantic import BaseModel


class BrandStat(BaseModel):
    brand: str
    listing_count: int
    avg_deal_score: float | None = None
    median_price: float | None = None
    undervalued_count: int = 0


class CityStat(BaseModel):
    city: str
    listing_count: int
    avg_deal_score: float | None = None
    median_price: float | None = None
    undervalued_count: int = 0


class MarketSummary(BaseModel):
    total_active: int
    total_undervalued: int
    total_fair: int
    total_overpriced: int
    median_price: float | None = None
    median_year: int | None = None
    median_mileage_km: int | None = None
    model_trained_rows: int | None = None
    model_mape: float | None = None
