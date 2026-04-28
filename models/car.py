import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from models.base import Base, TimestampMixin, UUIDMixin


def _pg_enum(enum_cls):
    """Native PG enum that binds the enum *value* (lowercase), not the
    *name*. Without `values_callable`, SQLAlchemy sends e.g. 'UNDERVALUED'
    while the database has 'undervalued' — Postgres rejects it and the
    request fails with InvalidTextRepresentationError."""
    return Enum(enum_cls, values_callable=lambda obj: [e.value for e in obj])


class ListingSource(str, enum.Enum):
    AVITO = "avito"


class FuelType(str, enum.Enum):
    DIESEL = "diesel"
    GASOLINE = "gasoline"
    HYBRID = "hybrid"
    ELECTRIC = "electric"
    LPG = "lpg"
    OTHER = "other"


class Transmission(str, enum.Enum):
    MANUAL = "manual"
    AUTOMATIC = "automatic"
    OTHER = "other"


class BodyType(str, enum.Enum):
    SEDAN = "sedan"
    HATCHBACK = "hatchback"
    SUV = "suv"
    COUPE = "coupe"
    CONVERTIBLE = "convertible"
    WAGON = "wagon"
    PICKUP = "pickup"
    VAN = "van"
    OTHER = "other"


class Condition(str, enum.Enum):
    NEW = "new"
    USED = "used"
    DAMAGED = "damaged"   # accidenté / pour pièces — excluded from training
    OTHER = "other"


class DealClassification(str, enum.Enum):
    UNDERVALUED = "undervalued"
    FAIR = "fair"
    OVERPRICED = "overpriced"
    UNKNOWN = "unknown"


class Car(Base, UUIDMixin, TimestampMixin):
    """A single car listing scraped from Avito.ma."""

    __tablename__ = "cars"

    # External reference
    external_id: Mapped[str] = mapped_column(String(100), nullable=False)
    source: Mapped[ListingSource] = mapped_column(_pg_enum(ListingSource), nullable=False)
    url: Mapped[str | None] = mapped_column(String(500), nullable=True)

    # Listing text
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Price (MAD)
    price: Mapped[float | None] = mapped_column(Float, nullable=True)
    currency: Mapped[str] = mapped_column(String(10), default="MAD")

    # Vehicle specs
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    mileage_km: Mapped[int | None] = mapped_column(Integer, nullable=True)
    brand: Mapped[str | None] = mapped_column(String(100), nullable=True)
    model: Mapped[str | None] = mapped_column(String(150), nullable=True)
    fuel: Mapped[FuelType | None] = mapped_column(_pg_enum(FuelType), nullable=True)
    transmission: Mapped[Transmission | None] = mapped_column(_pg_enum(Transmission), nullable=True)
    body_type: Mapped[BodyType | None] = mapped_column(_pg_enum(BodyType), nullable=True)
    doors: Mapped[int | None] = mapped_column(Integer, nullable=True)
    power_hp: Mapped[int | None] = mapped_column(Integer, nullable=True)
    condition: Mapped[Condition] = mapped_column(_pg_enum(Condition), default=Condition.USED)
    color: Mapped[str | None] = mapped_column(String(50), nullable=True)
    first_owner: Mapped[bool | None] = mapped_column(nullable=True)

    # Location
    city: Mapped[str | None] = mapped_column(String(100), nullable=True)
    region: Mapped[str | None] = mapped_column(String(100), nullable=True)

    # Computed by analytics workers
    age_years: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_outlier: Mapped[bool] = mapped_column(default=False)

    # Computed by valuation worker — denormalized for fast Hot Deals queries
    estimated_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    estimated_price_low: Mapped[float | None] = mapped_column(Float, nullable=True)
    estimated_price_high: Mapped[float | None] = mapped_column(Float, nullable=True)
    # deal_score is the % savings vs estimated_price (positive = better deal).
    # e.g. price=80000, estimated=100000 → deal_score = 20.0
    deal_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    deal_classification: Mapped[DealClassification] = mapped_column(
        _pg_enum(DealClassification), default=DealClassification.UNKNOWN
    )
    valuation_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    valuation_method: Mapped[str | None] = mapped_column(String(20), nullable=True)
    valuation_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Lifecycle
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    is_active: Mapped[bool] = mapped_column(default=True)
    image_count: Mapped[int] = mapped_column(Integer, default=0)

    price_history = relationship(
        "CarPriceHistory", back_populates="car", order_by="CarPriceHistory.recorded_at"
    )

    __table_args__ = (
        Index("ix_cars_external_source", "external_id", "source", unique=True),
        Index("ix_cars_brand_model", "brand", "model"),
        Index("ix_cars_city", "city"),
        Index("ix_cars_year", "year"),
        Index("ix_cars_price", "price"),
        Index("ix_cars_active", "is_active"),
        Index("ix_cars_deal_score", "deal_score"),
        Index("ix_cars_deal_classification", "deal_classification"),
    )

    def __repr__(self) -> str:
        return f"<Car {self.brand} {self.model} {self.year} ({self.external_id})>"


class CarPriceHistory(Base, UUIDMixin):
    """Append-only price log — one row per detected price change."""

    __tablename__ = "car_price_history"

    car_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("cars.id"), nullable=False
    )
    price: Mapped[float] = mapped_column(Float, nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    car = relationship("Car", back_populates="price_history")

    __table_args__ = (
        Index("ix_car_price_history_car", "car_id"),
        Index("ix_car_price_history_recorded", "recorded_at"),
    )


class BrandModelStat(Base, UUIDMixin, TimestampMixin):
    """Aggregated stats per (brand, model, year-bucket).

    Used as the heuristic fallback when the ML model is not yet trained,
    and to power dashboard summaries (median price by model, etc.).
    """

    __tablename__ = "brand_model_stats"

    brand: Mapped[str] = mapped_column(String(100), nullable=False)
    model: Mapped[str] = mapped_column(String(150), nullable=False)
    year_bucket: Mapped[int] = mapped_column(Integer, nullable=False)  # e.g. 2018 → bucket 2018
    listing_count: Mapped[int] = mapped_column(Integer, default=0)
    median_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    p25_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    p75_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    median_mileage: Mapped[float | None] = mapped_column(Float, nullable=True)
    avg_deal_score: Mapped[float | None] = mapped_column(Float, nullable=True)

    __table_args__ = (
        Index("ix_brand_model_stats_key", "brand", "model", "year_bucket", unique=True),
        Index("ix_brand_model_stats_brand", "brand"),
    )
