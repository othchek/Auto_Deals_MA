from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Database
    database_url: str = "postgresql+asyncpg://auto:auto_secret@localhost:5433/auto_db"
    database_url_sync: str = "postgresql://auto:auto_secret@localhost:5433/auto_db"

    # Redis
    redis_url: str = "redis://localhost:6380/0"

    # API
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    api_debug: bool = False
    secret_key: str = "change-me-in-production"

    # Scraper
    scraper_headless: bool = True
    scraper_interval_minutes: int = 60
    scraper_max_pages: int = 20
    scraper_min_delay_ms: int = 1500
    scraper_max_delay_ms: int = 4500
    scraper_page_retries: int = 3
    scraper_retry_backoff_ms: int = 5000
    scraper_flush_every_pages: int = 5
    # Visit each listing's detail page to harvest year / mileage / fuel /
    # transmission when the card doesn't expose them. Roughly doubles
    # scrape time per page but is the difference between a usable and an
    # unusable training dataset for cars.
    scraper_enrich_details: bool = True
    scraper_enrich_limit_per_page: int = 15

    # ML valuation
    model_dir: str = "/app/model_artifacts"
    model_min_training_rows: int = 200

    # Celery
    celery_broker_url: str = "redis://localhost:6380/1"
    celery_result_backend: str = "redis://localhost:6380/2"


@lru_cache
def get_settings() -> Settings:
    return Settings()
