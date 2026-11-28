"""Signed webhooks for long-running work.

Flow:

1. An app registers an endpoint (``POST /v1/webhooks``) for some event types.
2. Events are recorded in ``rkjo_webhook_events`` with one pending row per
   subscribed endpoint in ``rkjo_webhook_deliveries`` (a delivery outbox).
   Workflow completions are *collected* from ``workflow_executions`` by the
   webhook worker, so the workflow result path is not touched.
3. The webhook worker claims due deliveries with ``SKIP LOCKED`` (safe with
   several workers), POSTs them and retries with exponential backoff.

Every request carries::

    X-Rkjo-Event: workflow.run.completed
    X-Rkjo-Delivery: <event id>
    X-Rkjo-Timestamp: <unix seconds>
    X-Rkjo-Signature: v1=<hex HMAC-SHA256(secret, "<timestamp>.<raw body>")>

Receivers must check the signature and reject old timestamps (SDK helpers do).
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import socket
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable, Protocol
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import psycopg
from psycopg.rows import dict_row

from rkjo_kernel.public_api.runs import run_view

EVENT_TYPES = (
    "workflow.run.completed",
    "workflow.run.failed",
    "workflow.run.cancelled",
    "document.ingested",
    "webhook.test",
)
WORKFLOW_EVENT_TYPES = tuple(t for t in EVENT_TYPES if t.startswith("workflow.run."))
SIGNATURE_TOLERANCE_SECONDS = 300
DEFAULT_MAX_ATTEMPTS = 8


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes"}


class WebhookUrlError(ValueError):
    pass


def validate_webhook_url(url: str, *, resolver: Callable[[str], Iterable[str]] | None = None) -> str:
    """Reject URLs that would let a tenant reach RKJO's own network (SSRF).

    HTTPS is required unless ``RKJO_WEBHOOK_ALLOW_HTTP=1``; private, loopback,
    link-local and reserved addresses are refused unless
    ``RKJO_WEBHOOK_ALLOW_PRIVATE=1`` (local development only).
    """
    url = (url or "").strip()
    parts = urlsplit(url)
    if parts.scheme not in {"https", "http"} or not parts.hostname:
        raise WebhookUrlError("Webhook URL must be an absolute http(s) URL.")
    if parts.scheme == "http" and not _flag("RKJO_WEBHOOK_ALLOW_HTTP"):
        raise WebhookUrlError("Webhook URL must use https.")
    if parts.username or parts.password:
        raise WebhookUrlError("Webhook URL must not embed credentials.")
    if len(url) > 2048:
        raise WebhookUrlError("Webhook URL is too long.")
    if _flag("RKJO_WEBHOOK_ALLOW_PRIVATE"):
        return url
    resolve = resolver or _resolve
    try:
        addresses = list(resolve(parts.hostname))
    except OSError as exc:
        raise WebhookUrlError("Webhook host does not resolve.") from exc
    if not addresses:
        raise WebhookUrlError("Webhook host does not resolve.")
    for address in addresses:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
        if not ip.is_global or ip.is_multicast:
            raise WebhookUrlError("Webhook host resolves to a non-public address.")
    return url


def _resolve(host: str) -> list[str]:
    return sorted({info[4][0] for info in socket.getaddrinfo(host, None)})


def sign(secret: str, timestamp: int, body: bytes) -> str:
    mac = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256)
    return "v1=" + mac.hexdigest()


def verify_signature(secret: str, *, body: bytes, timestamp: str | int, signature: str,
                     tolerance: int = SIGNATURE_TOLERANCE_SECONDS, now: float | None = None) -> bool:
    try:
        ts = int(timestamp)
    except (TypeError, ValueError):
        return False
    if abs((now if now is not None else time.time()) - ts) > tolerance:
        return False
    expected = sign(secret, ts, body)
    return any(hmac.compare_digest(expected, part.strip()) for part in (signature or "").split(","))


def validate_events(events: Iterable[str]) -> tuple[str, ...]:
    events = tuple(dict.fromkeys(events))
    unknown = [e for e in events if e not in EVENT_TYPES]
    if not events or unknown:
        raise ValueError(f"events must be a non-empty subset of: {', '.join(EVENT_TYPES)}.")
    return events


@dataclass(frozen=True, slots=True)
class WebhookEndpoint:
    webhook_id: str
    tenant_id: str
    app_id: str | None
    url: str
    events: tuple[str, ...]
    created_at: datetime
    secret: str = field(repr=False, default="")


@dataclass(frozen=True, slots=True)
class DueDelivery:
    event_id: str
    webhook_id: str
    attempts: int
    url: str
    secret: str = field(repr=False)
    event_type: str = ""
    payload: dict[str, Any] = field(default_factory=dict)


def envelope(*, event_id: str, event_type: str, tenant_id: str, data: dict[str, Any]) -> dict[str, Any]:
    return {"id": event_id, "type": event_type, "created_at": utc_now().isoformat(), "tenant_id": tenant_id,
            "data": data}


class WebhookStore(Protocol):
    def create_endpoint(self, *, tenant_id: str, app_id: str | None, url: str,
                        events: Iterable[str]) -> WebhookEndpoint: ...
    def list_endpoints(self, tenant_id: str) -> list[WebhookEndpoint]: ...
    def delete_endpoint(self, tenant_id: str, webhook_id: str) -> bool: ...
    def publish(self, *, tenant_id: str, event_type: str, data: dict[str, Any], event_id: str | None = None,
                only_webhook_id: str | None = None) -> str | None: ...


def new_secret() -> str:
    return "whsec_" + secrets.token_urlsafe(32)


class InMemoryWebhookStore:
    """Test double that records published events instead of delivering them."""

    def __init__(self) -> None:
        self.endpoints: dict[str, WebhookEndpoint] = {}
        self.events: list[dict[str, Any]] = []
        self.deliveries: list[tuple[str, str]] = []
        self._lock = threading.Lock()

    def create_endpoint(self, *, tenant_id, app_id, url, events) -> WebhookEndpoint:
        endpoint = WebhookEndpoint(webhook_id=f"wh_{uuid4().hex[:16]}", tenant_id=tenant_id, app_id=app_id,
                                   url=validate_webhook_url(url), events=validate_events(events),
                                   created_at=utc_now(), secret=new_secret())
        self.endpoints[endpoint.webhook_id] = endpoint
        return endpoint

    def list_endpoints(self, tenant_id):
        return [e for e in self.endpoints.values() if e.tenant_id == tenant_id]

    def delete_endpoint(self, tenant_id, webhook_id):
        endpoint = self.endpoints.get(webhook_id)
        if endpoint is None or endpoint.tenant_id != tenant_id:
            return False
        del self.endpoints[webhook_id]
        return True

    def publish(self, *, tenant_id, event_type, data, event_id=None, only_webhook_id=None):
        with self._lock:
            event_id = event_id or f"evt_{uuid4().hex}"
            if any(e["id"] == event_id for e in self.events):
                return None
            self.events.append(envelope(event_id=event_id, event_type=event_type, tenant_id=tenant_id, data=data))
            for endpoint in self.endpoints.values():
                if (endpoint.tenant_id == tenant_id and event_type in endpoint.events
                        and only_webhook_id in (None, endpoint.webhook_id)):
                    self.deliveries.append((event_id, endpoint.webhook_id))
            return event_id


SCHEMA = """
CREATE TABLE IF NOT EXISTS rkjo_webhooks (
    webhook_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    app_id TEXT,
    url TEXT NOT NULL,
    events TEXT[] NOT NULL,
    secret TEXT NOT NULL,
    active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS rkjo_webhooks_tenant_idx ON rkjo_webhooks(tenant_id) WHERE active;
CREATE TABLE IF NOT EXISTS rkjo_webhook_events (
    event_id TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE TABLE IF NOT EXISTS rkjo_webhook_deliveries (
    event_id TEXT NOT NULL REFERENCES rkjo_webhook_events(event_id) ON DELETE CASCADE,
    webhook_id TEXT NOT NULL REFERENCES rkjo_webhooks(webhook_id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'delivered', 'failed')),
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_status_code INTEGER,
    last_error TEXT,
    delivered_at TIMESTAMPTZ,
    PRIMARY KEY (event_id, webhook_id)
);
CREATE INDEX IF NOT EXISTS rkjo_webhook_deliveries_due_idx
    ON rkjo_webhook_deliveries(next_attempt_at) WHERE status = 'pending';
"""


class PostgresWebhookStore:
    def __init__(self, database_url: str) -> None:
        self.database_url = database_url

    def _connect(self):
        return psycopg.connect(self.database_url, row_factory=dict_row, connect_timeout=5)

    def initialize_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(SCHEMA)

    @staticmethod
    def _endpoint(row) -> WebhookEndpoint:
        return WebhookEndpoint(webhook_id=row["webhook_id"], tenant_id=row["tenant_id"], app_id=row["app_id"],
                               url=row["url"], events=tuple(row["events"]), created_at=row["created_at"],
                               secret=row["secret"])

    def create_endpoint(self, *, tenant_id, app_id, url, events) -> WebhookEndpoint:
        url, events = validate_webhook_url(url), validate_events(events)
        with self._connect() as conn:
            row = conn.execute(
                "INSERT INTO rkjo_webhooks (webhook_id, tenant_id, app_id, url, events, secret) "
                "VALUES (%s, %s, %s, %s, %s, %s) RETURNING *",
                (f"wh_{uuid4().hex[:16]}", tenant_id, app_id, url, list(events), new_secret()),
            ).fetchone()
        return self._endpoint(row)

    def list_endpoints(self, tenant_id):
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM rkjo_webhooks WHERE tenant_id = %s AND active ORDER BY created_at",
                                (tenant_id,)).fetchall()
        return [self._endpoint(r) for r in rows]

    def delete_endpoint(self, tenant_id, webhook_id):
        with self._connect() as conn:
            return conn.execute("DELETE FROM rkjo_webhooks WHERE tenant_id = %s AND webhook_id = %s",
                                (tenant_id, webhook_id)).rowcount == 1

    def publish(self, *, tenant_id, event_type, data, event_id=None, only_webhook_id=None):
        event_id = event_id or f"evt_{uuid4().hex}"
        body = envelope(event_id=event_id, event_type=event_type, tenant_id=tenant_id, data=data)
        with self._connect() as conn:
            with conn.transaction():
                inserted = conn.execute(
                    "INSERT INTO rkjo_webhook_events (event_id, tenant_id, event_type, payload) "
                    "VALUES (%s, %s, %s, %s::jsonb) ON CONFLICT DO NOTHING RETURNING event_id",
                    (event_id, tenant_id, event_type, json.dumps(body, default=str)),
                ).fetchone()
                if inserted is None:
                    return None
                conn.execute(
                    "INSERT INTO rkjo_webhook_deliveries (event_id, webhook_id) "
                    "SELECT %s, webhook_id FROM rkjo_webhooks WHERE tenant_id = %s AND active "
                    "AND %s = ANY(events) AND (%s::text IS NULL OR webhook_id = %s::text)",
                    (event_id, tenant_id, event_type, only_webhook_id, only_webhook_id),
                )
        return event_id

    def collect_workflow_events(self, *, limit: int = 100) -> int:
        """Turn newly terminal workflow executions into webhook events."""
        with self._connect() as conn:
            if conn.execute("SELECT to_regclass('workflow_executions') AS t").fetchone()["t"] is None:
                return 0
            rows = conn.execute(
                """
                SELECT w.execution_id, w.status, w.payload, w.updated_at,
                       w.payload->'metadata'->>'tenant_id' AS tenant_id
                FROM workflow_executions w
                WHERE w.status IN ('completed', 'failed', 'cancelled')
                  AND EXISTS (
                      SELECT 1 FROM rkjo_webhooks h
                      WHERE h.active AND h.tenant_id = w.payload->'metadata'->>'tenant_id'
                        AND ('workflow.run.' || w.status) = ANY(h.events)
                        AND w.updated_at >= h.created_at)
                  AND NOT EXISTS (
                      SELECT 1 FROM rkjo_webhook_events e
                      WHERE e.event_id = 'wf:' || w.execution_id || ':' || w.status)
                ORDER BY w.updated_at
                LIMIT %s
                """,
                (limit,),
            ).fetchall()
        published = 0
        for row in rows:
            if self.publish(tenant_id=row["tenant_id"], event_type=f"workflow.run.{row['status']}",
                            data=run_view(row["payload"], updated_at=row["updated_at"].isoformat()),
                            event_id=f"wf:{row['execution_id']}:{row['status']}"):
                published += 1
        return published

    def claim_due(self, *, limit: int = 20, lease_seconds: int = 120) -> list[DueDelivery]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                WITH due AS (
                    SELECT event_id, webhook_id FROM rkjo_webhook_deliveries
                    WHERE status = 'pending' AND next_attempt_at <= NOW()
                    ORDER BY next_attempt_at
                    LIMIT %s
                    FOR UPDATE SKIP LOCKED
                )
                UPDATE rkjo_webhook_deliveries d
                SET attempts = d.attempts + 1,
                    next_attempt_at = NOW() + make_interval(secs => %s)
                FROM due, rkjo_webhook_events e, rkjo_webhooks h
                WHERE d.event_id = due.event_id AND d.webhook_id = due.webhook_id
                  AND e.event_id = d.event_id AND h.webhook_id = d.webhook_id
                RETURNING d.event_id, d.webhook_id, d.attempts, h.url, h.secret, e.event_type, e.payload
                """,
                (limit, lease_seconds),
            ).fetchall()
        return [DueDelivery(**r) for r in rows]

    def mark_delivered(self, delivery: DueDelivery, status_code: int) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE rkjo_webhook_deliveries SET status = 'delivered', delivered_at = NOW(), "
                "last_status_code = %s, last_error = NULL WHERE event_id = %s AND webhook_id = %s",
                (status_code, delivery.event_id, delivery.webhook_id),
            )

    def mark_failed(self, delivery: DueDelivery, *, error: str, status_code: int | None, retry_in: timedelta | None) -> None:
        with self._connect() as conn:
            if retry_in is None:
                conn.execute(
                    "UPDATE rkjo_webhook_deliveries SET status = 'failed', last_status_code = %s, last_error = %s "
                    "WHERE event_id = %s AND webhook_id = %s",
                    (status_code, error[:500], delivery.event_id, delivery.webhook_id),
                )
            else:
                conn.execute(
                    "UPDATE rkjo_webhook_deliveries SET next_attempt_at = NOW() + make_interval(secs => %s), "
                    "last_status_code = %s, last_error = %s WHERE event_id = %s AND webhook_id = %s",
                    (retry_in.total_seconds(), status_code, error[:500], delivery.event_id, delivery.webhook_id),
                )

    def delivery_status(self, event_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            return conn.execute("SELECT * FROM rkjo_webhook_deliveries WHERE event_id = %s", (event_id,)).fetchall()


def backoff(attempts: int) -> timedelta:
    """30s, 1m, 2m, 4m ... capped at 6h."""
    return timedelta(seconds=min(30 * 2 ** max(attempts - 1, 0), 6 * 3600))


class WebhookDispatcher:
    def __init__(self, store: PostgresWebhookStore, *, client: httpx.Client | None = None,
                 max_attempts: int = DEFAULT_MAX_ATTEMPTS, clock: Callable[[], float] = time.time,
                 url_validator: Callable[[str], str] = validate_webhook_url) -> None:
        self.store = store
        self.client = client or httpx.Client(timeout=10.0, follow_redirects=False)
        self.max_attempts = max_attempts
        self.clock = clock
        self.url_validator = url_validator

    def deliver(self, delivery: DueDelivery) -> bool:
        body = json.dumps(delivery.payload, separators=(",", ":"), default=str).encode()
        timestamp = int(self.clock())
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "rkjo-webhooks/1",
            "X-Rkjo-Event": delivery.event_type,
            "X-Rkjo-Delivery": delivery.event_id,
            "X-Rkjo-Timestamp": str(timestamp),
            "X-Rkjo-Signature": sign(delivery.secret, timestamp, body),
        }
        status_code = None
        try:
            # Re-validate at send time: DNS may have changed since registration.
            self.url_validator(delivery.url)
            response = self.client.post(delivery.url, content=body, headers=headers)
            status_code = response.status_code
            if 200 <= status_code < 300:
                self.store.mark_delivered(delivery, status_code)
                return True
            error = f"HTTP {status_code}"
        except (httpx.HTTPError, WebhookUrlError) as exc:
            error = f"{type(exc).__name__}: {exc}"
        retry = None if delivery.attempts >= self.max_attempts else backoff(delivery.attempts)
        self.store.mark_failed(delivery, error=error, status_code=status_code, retry_in=retry)
        return False

    def run_once(self, *, limit: int = 20) -> dict[str, int]:
        collected = self.store.collect_workflow_events()
        delivered = failed = 0
        for delivery in self.store.claim_due(limit=limit):
            if self.deliver(delivery):
                delivered += 1
            else:
                failed += 1
        return {"collected": collected, "delivered": delivered, "failed": failed}
