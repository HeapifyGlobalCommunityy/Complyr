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
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_soft_time_limit=120,
    task_time_limit=180,
    result_expires=3600,
    broker_transport_options={"visibility_timeout": 600},
    beat_schedule={
        "recover-atlas-intake": {
            "task": "app.tasks.run_atlas_intake_task",
            "schedule": 30.0,
        },
        "recover-orchestration": {
            "task": "app.tasks.recover_orchestration_task",
            "schedule": 30.0,
        },
        "recover-background-checks": {
            "task": "app.tasks.run_background_check_task",
            "schedule": 30.0,
        },
        "daily-rbi-crawl": {
            "task": "app.tasks.crawl_rbi_task",
            "schedule": crontab(minute=0, hour=2),
        }
    },
)
