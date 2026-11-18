from celery import Celery
from celery.schedules import crontab

from app.config import settings

celery_app = Celery(
    "complyr_ingestion",
    broker=settings.redis_url,
    backend=settings.redis_url,
    include=["app.tasks"],
)
celery_app.conf.update(
    timezone="Asia/Kolkata",
    enable_utc=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    beat_schedule={
        "daily-rbi-crawl": {
            "task": "app.tasks.crawl_rbi_task",
            "schedule": crontab(minute=0, hour=2),
        }
    },
)
