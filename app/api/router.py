from fastapi import APIRouter

from app.api.endpoints import cars, deals, search, stats, valuation

api_router = APIRouter(prefix="/api/v1")

api_router.include_router(cars.router)
api_router.include_router(deals.router)
api_router.include_router(search.router)
api_router.include_router(valuation.router)
api_router.include_router(stats.router)
