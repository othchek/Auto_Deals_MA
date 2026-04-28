import logging

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.car import CarListResponse, CarResponse
from db.session import get_db
from models.car import Car

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/search", tags=["search"])


@router.get(
    "",
    response_model=CarListResponse,
    summary="Full-text car search",
    description="Searches title, brand, and model. Combine with filters.",
)
async def search_cars(
    q: str = Query(..., min_length=1, description="Free-text search query"),
    city: str | None = Query(default=None),
    sort: str = Query(default="last_seen", pattern="^(last_seen|price_asc|price_desc|year_desc|deal_score_desc)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=24, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    needle = f"%{q.strip()}%"
    filters = [
        Car.is_active == True,  # noqa: E712
        or_(
            Car.title.ilike(needle),
            Car.brand.ilike(needle),
            Car.model.ilike(needle),
        ),
    ]
    if city:
        filters.append(Car.city == city)

    total = (await db.execute(select(func.count(Car.id)).where(*filters))).scalar() or 0

    stmt = select(Car).where(*filters)
    if sort == "price_asc":
        stmt = stmt.order_by(Car.price.asc().nullslast())
    elif sort == "price_desc":
        stmt = stmt.order_by(Car.price.desc().nullslast())
    elif sort == "year_desc":
        stmt = stmt.order_by(Car.year.desc().nullslast())
    elif sort == "deal_score_desc":
        stmt = stmt.order_by(Car.deal_score.desc().nullslast())
    else:
        stmt = stmt.order_by(Car.last_seen_at.desc())
    stmt = stmt.offset((page - 1) * page_size).limit(page_size)

    items = (await db.execute(stmt)).scalars().all()
    pages = (total + page_size - 1) // page_size

    return CarListResponse(
        items=[CarResponse.model_validate(c) for c in items],
        total=total,
        page=page,
        page_size=page_size,
        pages=pages,
    )
