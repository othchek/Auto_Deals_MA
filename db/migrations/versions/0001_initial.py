"""initial schema

Revision ID: 0001_initial
Revises:
Create Date: 2026-04-28
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0001_initial"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


LISTING_SOURCE = sa.Enum("avito", name="listingsource")
FUEL = sa.Enum("diesel", "gasoline", "hybrid", "electric", "lpg", "other", name="fueltype")
TRANSMISSION = sa.Enum("manual", "automatic", "other", name="transmission")
BODY = sa.Enum(
    "sedan", "hatchback", "suv", "coupe", "convertible", "wagon", "pickup", "van", "other",
    name="bodytype",
)
CONDITION = sa.Enum("new", "used", "damaged", "other", name="condition")
DEAL_CLASS = sa.Enum(
    "undervalued", "fair", "overpriced", "unknown", name="dealclassification"
)


def upgrade() -> None:
    op.create_table(
        "cars",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("external_id", sa.String(length=100), nullable=False),
        sa.Column("source", LISTING_SOURCE, nullable=False),
        sa.Column("url", sa.String(length=500), nullable=True),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("price", sa.Float(), nullable=True),
        sa.Column("currency", sa.String(length=10), nullable=False),
        sa.Column("year", sa.Integer(), nullable=True),
        sa.Column("mileage_km", sa.Integer(), nullable=True),
        sa.Column("brand", sa.String(length=100), nullable=True),
        sa.Column("model", sa.String(length=150), nullable=True),
        sa.Column("fuel", FUEL, nullable=True),
        sa.Column("transmission", TRANSMISSION, nullable=True),
        sa.Column("body_type", BODY, nullable=True),
        sa.Column("doors", sa.Integer(), nullable=True),
        sa.Column("power_hp", sa.Integer(), nullable=True),
        sa.Column("condition", CONDITION, nullable=False),
        sa.Column("color", sa.String(length=50), nullable=True),
        sa.Column("first_owner", sa.Boolean(), nullable=True),
        sa.Column("city", sa.String(length=100), nullable=True),
        sa.Column("region", sa.String(length=100), nullable=True),
        sa.Column("age_years", sa.Integer(), nullable=True),
        sa.Column("is_outlier", sa.Boolean(), nullable=False),
        sa.Column("estimated_price", sa.Float(), nullable=True),
        sa.Column("estimated_price_low", sa.Float(), nullable=True),
        sa.Column("estimated_price_high", sa.Float(), nullable=True),
        sa.Column("deal_score", sa.Float(), nullable=True),
        sa.Column("deal_classification", DEAL_CLASS, nullable=False),
        sa.Column("valuation_confidence", sa.Float(), nullable=True),
        sa.Column("valuation_method", sa.String(length=20), nullable=True),
        sa.Column("valuation_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "first_seen_at", sa.DateTime(timezone=True),
            server_default=sa.text("now()"), nullable=False,
        ),
        sa.Column(
            "last_seen_at", sa.DateTime(timezone=True),
            server_default=sa.text("now()"), nullable=False,
        ),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("image_count", sa.Integer(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True),
            server_default=sa.text("now()"), nullable=False,
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True),
            server_default=sa.text("now()"), nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_cars_external_source", "cars", ["external_id", "source"], unique=True)
    op.create_index("ix_cars_brand_model", "cars", ["brand", "model"], unique=False)
    op.create_index("ix_cars_city", "cars", ["city"], unique=False)
    op.create_index("ix_cars_year", "cars", ["year"], unique=False)
    op.create_index("ix_cars_price", "cars", ["price"], unique=False)
    op.create_index("ix_cars_active", "cars", ["is_active"], unique=False)
    op.create_index("ix_cars_deal_score", "cars", ["deal_score"], unique=False)
    op.create_index(
        "ix_cars_deal_classification", "cars", ["deal_classification"], unique=False
    )

    op.create_table(
        "car_price_history",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("car_id", sa.UUID(), nullable=False),
        sa.Column("price", sa.Float(), nullable=False),
        sa.Column(
            "recorded_at", sa.DateTime(timezone=True),
            server_default=sa.text("now()"), nullable=False,
        ),
        sa.ForeignKeyConstraint(["car_id"], ["cars.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_car_price_history_car", "car_price_history", ["car_id"], unique=False)
    op.create_index(
        "ix_car_price_history_recorded", "car_price_history", ["recorded_at"], unique=False
    )

    op.create_table(
        "brand_model_stats",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("brand", sa.String(length=100), nullable=False),
        sa.Column("model", sa.String(length=150), nullable=False),
        sa.Column("year_bucket", sa.Integer(), nullable=False),
        sa.Column("listing_count", sa.Integer(), nullable=False),
        sa.Column("median_price", sa.Float(), nullable=True),
        sa.Column("p25_price", sa.Float(), nullable=True),
        sa.Column("p75_price", sa.Float(), nullable=True),
        sa.Column("median_mileage", sa.Float(), nullable=True),
        sa.Column("avg_deal_score", sa.Float(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True),
            server_default=sa.text("now()"), nullable=False,
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True),
            server_default=sa.text("now()"), nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_brand_model_stats_key", "brand_model_stats",
        ["brand", "model", "year_bucket"], unique=True,
    )
    op.create_index("ix_brand_model_stats_brand", "brand_model_stats", ["brand"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_brand_model_stats_brand", table_name="brand_model_stats")
    op.drop_index("ix_brand_model_stats_key", table_name="brand_model_stats")
    op.drop_table("brand_model_stats")
    op.drop_index("ix_car_price_history_recorded", table_name="car_price_history")
    op.drop_index("ix_car_price_history_car", table_name="car_price_history")
    op.drop_table("car_price_history")
    op.drop_index("ix_cars_deal_classification", table_name="cars")
    op.drop_index("ix_cars_deal_score", table_name="cars")
    op.drop_index("ix_cars_active", table_name="cars")
    op.drop_index("ix_cars_price", table_name="cars")
    op.drop_index("ix_cars_year", table_name="cars")
    op.drop_index("ix_cars_city", table_name="cars")
    op.drop_index("ix_cars_brand_model", table_name="cars")
    op.drop_index("ix_cars_external_source", table_name="cars")
    op.drop_table("cars")

    DEAL_CLASS.drop(op.get_bind(), checkfirst=True)
    CONDITION.drop(op.get_bind(), checkfirst=True)
    BODY.drop(op.get_bind(), checkfirst=True)
    TRANSMISSION.drop(op.get_bind(), checkfirst=True)
    FUEL.drop(op.get_bind(), checkfirst=True)
    LISTING_SOURCE.drop(op.get_bind(), checkfirst=True)
