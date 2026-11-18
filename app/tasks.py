from app.celery_app import celery_app
from app.crawler import crawl_rbi


@celery_app.task(name="app.tasks.crawl_rbi_task", autoretry_for=(Exception,), retry_backoff=True, retry_kwargs={"max_retries": 3})
def crawl_rbi_task():
    return crawl_rbi()
