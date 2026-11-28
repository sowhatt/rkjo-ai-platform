"""Collect long-task completions and deliver signed webhooks.

Run with ``python -m rkjo_worker.webhook_worker``. Several replicas may run at
once: deliveries are claimed with ``FOR UPDATE SKIP LOCKED``.
"""

from __future__ import annotations

import os
import signal
import time

from rkjo_kernel.logging.logger import get_logger
from rkjo_kernel.public_api.webhooks import PostgresWebhookStore, WebhookDispatcher

logger = get_logger(__name__)


def main() -> None:
    database_url = os.getenv("RKJO_DATABASE_URL", "").strip()
    if not database_url:
        raise RuntimeError("RKJO_DATABASE_URL is required for the webhook worker.")
    interval = float(os.getenv("RKJO_WEBHOOK_POLL_SECONDS", "2"))
    max_attempts = int(os.getenv("RKJO_WEBHOOK_MAX_ATTEMPTS", "8"))
    store = PostgresWebhookStore(database_url)
    store.initialize_schema()
    dispatcher = WebhookDispatcher(store, max_attempts=max_attempts)
    running = True

    def stop(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    logger.info("Webhook worker started.")
    backoff = interval
    while running:
        try:
            stats = dispatcher.run_once()
            backoff = interval
            if any(stats.values()):
                logger.info("Webhook cycle: %s", stats)
        except Exception:  # keep the loop alive across database restarts
            logger.exception("Webhook cycle failed.")
            backoff = min(backoff * 2, 60.0)
        time.sleep(backoff)
    logger.info("Webhook worker stopped.")


if __name__ == "__main__":
    main()
