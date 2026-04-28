"""Ingest raw scraped car listings into the DB.

Responsibilities: dedup, parse free-text fields into typed columns, drop
non-sales (rentals, chauffeur services), drop damaged-car ads from training
eligibility, upsert + price-history tracking.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models.car import Car, CarPriceHistory, Condition, ListingSource
from scraper.base import RawCarListing
from scraper.utils.parsing import (
    looks_like_rental_or_service,
    normalize_city,
    parse_body_type,
    parse_brand_and_model,
    parse_condition,
    parse_fuel,
    parse_mileage,
    parse_price,
    parse_transmission,
    parse_year,
)

logger = logging.getLogger(__name__)


def _parse_doors(text: str | None) -> int | None:
    if not text:
        return None
    import re
    m = re.search(r"\d+", text)
    if not m:
        return None
    val = int(m.group())
    return val if 2 <= val <= 6 else None


def _parse_power(text: str | None) -> int | None:
    if not text:
        return None
    import re
    m = re.search(r"\d+", text)
    if not m:
        return None
    val = int(m.group())
    # Avito reports puissance fiscale (4-15 CV). Real horsepower 50-700.
    if 1 <= val <= 30:
        # Tax horsepower → approximate real HP × 8 (rough Moroccan rule of thumb).
        # Don't store it as power_hp since it's tax, not actual power; leave null.
        return None
    if 30 <= val <= 1000:
        return val
    return None


async def ingest_listings(
    session: AsyncSession, raw_listings: list[RawCarListing]
) -> dict:
    stats = {
        "created": 0,
        "updated": 0,
        "price_changed": 0,
        "skipped_rentals": 0,
        "skipped_no_price": 0,
        "duplicates_skipped": 0,
        "errors": 0,
    }
    seen_in_batch: set[tuple[str, str]] = set()

    for raw in raw_listings:
        try:
            batch_key = (raw.external_id, raw.source)
            if batch_key in seen_in_batch:
                stats["duplicates_skipped"] += 1
                continue
            seen_in_batch.add(batch_key)

            if looks_like_rental_or_service(raw.title):
                stats["skipped_rentals"] += 1
                continue

            price = parse_price(raw.price_text)
            if not price:
                # Cars without a numeric price ("prix à débattre") are useless
                # for the deal engine — skip them entirely.
                stats["skipped_no_price"] += 1
                continue

            year = parse_year(raw.year_text) or parse_year(raw.title)
            mileage = parse_mileage(raw.mileage_text) or parse_mileage(raw.title)
            brand, model = parse_brand_and_model(raw.title)
            fuel = parse_fuel(raw.fuel_text) or parse_fuel(raw.title) or parse_fuel(raw.description)
            transmission = (
                parse_transmission(raw.transmission_text)
                or parse_transmission(raw.title)
                or parse_transmission(raw.description)
            )
            body = (
                parse_body_type(raw.body_text)
                or parse_body_type(raw.title)
                or parse_body_type(raw.description)
            )
            doors = _parse_doors(raw.doors_text)
            power_hp = _parse_power(raw.power_text)
            condition_text = " ".join(filter(None, [raw.title, raw.description, raw.condition_text]))
            condition = parse_condition(condition_text)
            city = normalize_city(raw.city)
            age_years = (datetime.now().year - year) if year else None

            stmt = select(Car).where(
                Car.external_id == raw.external_id,
                Car.source == ListingSource(raw.source),
            )
            existing = (await session.execute(stmt)).scalar_one_or_none()

            now = datetime.now(timezone.utc)

            if existing:
                existing.last_seen_at = now
                existing.is_active = True
                existing.title = raw.title
                existing.image_count = raw.image_count
                # Always overwrite missing structured fields when enrichment
                # finds new data on a subsequent crawl.
                if year and not existing.year:
                    existing.year = year
                if mileage and not existing.mileage_km:
                    existing.mileage_km = mileage
                if brand and not existing.brand:
                    existing.brand = brand
                if model and not existing.model:
                    existing.model = model
                if fuel and not existing.fuel:
                    existing.fuel = fuel
                if transmission and not existing.transmission:
                    existing.transmission = transmission
                if body and not existing.body_type:
                    existing.body_type = body
                if doors and not existing.doors:
                    existing.doors = doors
                if power_hp and not existing.power_hp:
                    existing.power_hp = power_hp
                if raw.color and not existing.color:
                    existing.color = raw.color
                if raw.first_owner is not None and existing.first_owner is None:
                    existing.first_owner = raw.first_owner
                if city and not existing.city:
                    existing.city = city
                if age_years and not existing.age_years:
                    existing.age_years = age_years
                # Damaged-state can only be added, never removed (sellers
                # often relist as "good" after the wreck label sticks).
                if condition == Condition.DAMAGED:
                    existing.condition = Condition.DAMAGED

                if existing.price and abs(price - existing.price) > 0.01:
                    history = CarPriceHistory(car_id=existing.id, price=price)
                    session.add(history)
                    existing.price = price
                    stats["price_changed"] += 1
                elif not existing.price:
                    existing.price = price

                stats["updated"] += 1
            else:
                car = Car(
                    external_id=raw.external_id,
                    source=ListingSource(raw.source),
                    url=raw.url,
                    title=raw.title,
                    description=raw.description,
                    price=price,
                    year=year,
                    mileage_km=mileage,
                    brand=brand,
                    model=model,
                    fuel=fuel,
                    transmission=transmission,
                    body_type=body,
                    doors=doors,
                    power_hp=power_hp,
                    condition=condition,
                    color=raw.color,
                    first_owner=raw.first_owner,
                    city=city,
                    region=raw.region,
                    age_years=age_years,
                    image_count=raw.image_count,
                    first_seen_at=now,
                    last_seen_at=now,
                )
                session.add(car)
                await session.flush()
                session.add(CarPriceHistory(car_id=car.id, price=price))
                stats["created"] += 1

        except Exception:
            logger.error("Failed to ingest listing %s", raw.external_id, exc_info=True)
            stats["errors"] += 1
            continue

    await session.commit()
    logger.info("Ingestion complete: %s", stats)
    return stats
