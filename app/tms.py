"""Dellivery TMS integration facade re-exporting client, rate limiter, verification, and outbox."""

from __future__ import annotations

from app.tms_client import TMSClient
from app.tms_limiter import (
    BACKOFF_DELAYS,
    PerKeyRateLimiter,
    TMSClientError,
    canonical_json,
    compute_idempotency_key,
)
from app.tms_outbox import OutboxResult, enqueue_and_send_outbox, retry_pending_outbox
from app.tms_verify import record_event, shipment_confirms_action

__all__ = [
    "BACKOFF_DELAYS",
    "OutboxResult",
    "PerKeyRateLimiter",
    "TMSClient",
    "TMSClientError",
    "canonical_json",
    "compute_idempotency_key",
    "enqueue_and_send_outbox",
    "record_event",
    "retry_pending_outbox",
    "shipment_confirms_action",
]
