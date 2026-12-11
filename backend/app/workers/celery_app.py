"""Celery workers on Redis. Separate queues let OCR, LLM and verification scale independently:

  celery -A app.workers.celery_app worker -Q ocr     (CPU heavy; runs on a network without internet egress)
  celery -A app.workers.celery_app worker -Q llm     (only this one reaches the LLM provider)
  celery -A app.workers.celery_app worker -Q verify  (calls source adapters)

Jobs are idempotent: each stage checks the current status before acting and extraction is cached by file hash.
"""

import time

from celery import Celery, chain

from app.config import settings
from app.db import new_session
from app.services import pipeline

celery = Celery("bidguard", broker=settings.redis_url or "memory://", backend=None)
celery.conf.update(
    task_acks_late=True,  # a worker crash re-queues the job instead of losing it
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_default_queue="verify",
    task_routes={
        "bidguard.extract_tender": {"queue": "ocr"},
        "bidguard.extract_bid": {"queue": "ocr"},
        "bidguard.draft_rules": {"queue": "llm"},
        "bidguard.verify_bid": {"queue": "verify"},
        "bidguard.evaluate_bid": {"queue": "verify"},
    },
)


def _run(stage, entity_id: str, *args) -> str:
    with new_session() as db:
        stage(db, entity_id, *args)
    return entity_id


@celery.task(name="bidguard.extract_tender", autoretry_for=(OSError,), retry_backoff=True, max_retries=3)
def extract_tender(tender_id: str) -> str:
    return _run(pipeline.extract_tender, tender_id)


@celery.task(name="bidguard.draft_rules", autoretry_for=(OSError,), retry_backoff=True, max_retries=3)
def draft_rules(tender_id: str) -> str:
    return _run(pipeline.draft_rules, tender_id)


@celery.task(name="bidguard.extract_bid", autoretry_for=(OSError,), retry_backoff=True, max_retries=3)
def extract_bid(bid_id: str) -> str:
    return _run(pipeline.extract_bid, bid_id)


@celery.task(name="bidguard.verify_bid", autoretry_for=(OSError,), retry_backoff=True, max_retries=3)
def verify_bid(bid_id: str) -> str:
    return _run(pipeline.verify_bid, bid_id)


@celery.task(name="bidguard.evaluate_bid")
def evaluate_bid(bid_id: str) -> str:
    return _run(pipeline.evaluate_bid, bid_id)


def enqueue_tender(tender_id: str) -> None:
    if settings.queue_enabled:
        chain(extract_tender.si(tender_id), draft_rules.si(tender_id)).apply_async()
    else:
        with new_session() as db:
            pipeline.process_tender_inline(db, tender_id)


def enqueue_bid(bid_id: str) -> None:
    if settings.queue_enabled:
        chain(extract_bid.si(bid_id), verify_bid.si(bid_id), evaluate_bid.si(bid_id)).apply_async()
    else:
        with new_session() as db:
            started = time.perf_counter()
            pipeline.extract_bid(db, bid_id)
            pipeline.verify_bid(db, bid_id)
            pipeline.evaluate_bid(db, bid_id, started)
