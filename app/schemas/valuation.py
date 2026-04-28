from pydantic import BaseModel


class ValuationResponse(BaseModel):
    car_id: str
    estimated_price: float | None
    estimated_price_low: float | None
    estimated_price_high: float | None
    actual_price: float | None
    deal_score: float | None
    classification: str
    confidence: str
    confidence_score: float | None
    method: str
    model_mape: float | None
