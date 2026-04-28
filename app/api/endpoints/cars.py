import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.schemas.car import CarDetailResponse, CarListResponse, CarResponse
from db.redis import cache_get, cache_set
from db.session import get_db
from models.car import Car

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/cars", tags=["cars"])


@router.get(
    "",
    response_model=CarListResponse,
    summary="List cars",
    description="Browse car listings with filters. Default sort is most recently seen.",
)
async def list_cars(
    city: str | None = Query(default=None),
    brand: str | None = Query(default=None),
    model: str | None = Query(default=None),
    min_year: int | None = Query(default=None),
    max_year: int | None = Query(default=None),
    fuel: str | None = Query(default=None),
    transmission: str | None = Query(default=None),
    min_price: float | None = Query(default=None),
    max_price: float | None = Query(default=None),
    min_confidence: float | None = Query(
        default=None, ge=0.0, le=1.0,
        description="Drop listings whose ML confidence is below this floor",
    ),
    is_active: bool = Query(default=True),
    sort: str = Query(
        default="last_seen",
        pattern="^(last_seen|deal_score_desc|price_asc|price_desc|year_desc|savings_desc)$",
        description="last_seen | deal_score_desc | price_asc | price_desc | year_desc",
    ),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=24, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    cache_key = (
        f"cars:{city}:{brand}:{model}:{min_year}:{max_year}:{fuel}:{transmission}:"
        f"{min_price}:{max_price}:{min_confidence}:{is_active}:{sort}:{page}:{page_size}"
    )
    cached = await cache_get(cache_key)
    if cached:
        return cached

    filters = [Car.is_active == is_active]
    if city:
        filters.append(Car.city == city)
    if brand:
        filters.append(Car.brand == brand)
    if model:
        filters.append(Car.model == model)
    if min_year is not None:
        filters.append(Car.year >= min_year)
    if max_year is not None:
        filters.append(Car.year <= max_year)
    if fuel:
        filters.append(Car.fuel == fuel)
    if transmission:
        filters.append(Car.transmission == transmission)
    if min_price is not None:
        filters.append(Car.price >= min_price)
    if max_price is not None:
        filters.append(Car.price <= max_price)
    if min_confidence is not None:
        filters.append(Car.valuation_confidence >= min_confidence)

    total = (await db.execute(select(func.count(Car.id)).where(*filters))).scalar() or 0

    stmt = select(Car).where(*filters)
    if sort == "deal_score_desc" or sort == "savings_desc":
        # Most-underpriced first; nulls (cars with no valuation yet) at the bottom.
        stmt = stmt.order_by(Car.deal_score.desc().nullslast(), Car.last_seen_at.desc())
    elif sort == "price_asc":
        stmt = stmt.order_by(Car.price.asc().nullslast())
    elif sort == "price_desc":
        stmt = stmt.order_by(Car.price.desc().nullslast())
    elif sort == "year_desc":
        stmt = stmt.order_by(Car.year.desc().nullslast())
    else:
        stmt = stmt.order_by(Car.last_seen_at.desc())
    stmt = stmt.offset((page - 1) * page_size).limit(page_size)

    items = (await db.execute(stmt)).scalars().all()

    pages = (total + page_size - 1) // page_size
    response = CarListResponse(
        items=[CarResponse.model_validate(c) for c in items],
        total=total,
        page=page,
        page_size=page_size,
        pages=pages,
    )
    await cache_set(cache_key, response.model_dump())
    return response


@router.get(
    "/{car_id}",
    response_model=CarDetailResponse,
    summary="Get car detail",
    description="Returns full car details including price history.",
    responses={404: {"description": "Car not found"}},
)
async def get_car(car_id: UUID, db: AsyncSession = Depends(get_db)):
    cache_key = f"car:{car_id}"
    cached = await cache_get(cache_key)
    if cached:
        return cached

    stmt = (
        select(Car)
        .options(selectinload(Car.price_history))
        .where(Car.id == car_id)
    )
    car = (await db.execute(stmt)).scalar_one_or_none()
    if not car:
        raise HTTPException(status_code=404, detail="Car not found")

    response = CarDetailResponse.model_validate(car)
    await cache_set(cache_key, response.model_dump())
    return response
