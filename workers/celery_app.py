from celery import Celery
from celery.schedules import crontab

from config.settings import get_settings

settings = get_settings()

celery_app = Celery(
    "auto_deals_workers",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=["workers.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    timezone="Africa/Casablanca",
    enable_utc=True,
    task_track_started=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
)

# 6-hour scrape → process → revaluate cycle, plus daily model retrain.
celery_app.conf.beat_schedule = {
    "scrape-avito-cars": {
        "task": "workers.tasks.scrape_avito_cars",
        "schedule": crontab(minute=0, hour="0,6,12,18"),
    },
    "process-data": {
        "task": "workers.tasks.process_data_pipeline",
        "schedule": crontab(minute=0, hour="1,7,13,19"),
    },
    "mark-stale": {
        "task": "workers.tasks.mark_stale",
        "schedule": crontab(minute=0, hour=3),
    },
    "train-model": {
        "task": "workers.tasks.train_model",
        "schedule": crontab(minute=30, hour=3),
    },
    "revaluate": {
        "task": "workers.tasks.revaluate",
        "schedule": crontab(minute=45, hour=3),
    },
    # Verify every active listing is still live on Avito (sold listings get
    # redirected to the category root). Runs every 4 hours; offset from the
    # scraper so we don't double-hammer Avito.
    "verify-listings": {
        "task": "workers.tasks.verify_listings",
        "schedule": crontab(minute=15, hour="2,8,14,20"),
    },
}
