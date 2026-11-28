"""Verify RKJO webhook deliveries.

    @app.post("/hooks/rkjo")
    async def hook(request):
        event = verify_webhook(SECRET, await request.body(), request.headers)
        if event["type"] == "workflow.run.completed": ...
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any, Mapping

TOLERANCE_SECONDS = 300


class InvalidSignature(Exception):
    pass


def _header(headers: Mapping[str, str], name: str) -> str | None:
    for key, value in headers.items():
        if key.lower() == name.lower():
            return value
    return None


def verify_webhook(secret: str, body: bytes | str, headers: Mapping[str, str], *,
                   tolerance: int = TOLERANCE_SECONDS, now: float | None = None) -> dict[str, Any]:
    """Return the parsed event, or raise :class:`InvalidSignature`.

    Pass the *raw* request body: re-serialized JSON will not match.
    """
    raw = body.encode() if isinstance(body, str) else body
    timestamp = _header(headers, "X-Rkjo-Timestamp")
    signature = _header(headers, "X-Rkjo-Signature") or ""
    try:
        ts = int(timestamp or "")
    except ValueError as exc:
        raise InvalidSignature("Missing or invalid X-Rkjo-Timestamp.") from exc
    if abs((time.time() if now is None else now) - ts) > tolerance:
        raise InvalidSignature("Webhook timestamp outside the tolerance window.")
    expected = "v1=" + hmac.new(secret.encode(), f"{ts}.".encode() + raw, hashlib.sha256).hexdigest()
    if not any(hmac.compare_digest(expected, part.strip()) for part in signature.split(",")):
        raise InvalidSignature("Webhook signature mismatch.")
    return json.loads(raw)
