"""Exceptions raised by the RKJO client."""

from __future__ import annotations

from typing import Any


class RkjoError(Exception):
    """Any non-2xx answer from the API. ``detail`` is the server's ``detail``."""

    def __init__(self, status_code: int, detail: Any, *, response=None) -> None:
        self.status_code = status_code
        self.detail = detail
        self.response = response
        message = detail.get("message", detail) if isinstance(detail, dict) else detail
        super().__init__(f"HTTP {status_code}: {message}")


class AuthenticationError(RkjoError):
    """401: missing, invalid or revoked key."""


class PermissionDenied(RkjoError):
    """403: the key's role or tenant does not allow this."""


class NotFound(RkjoError):
    """404 (also returned for resources of another tenant)."""


class ApprovalRequired(RkjoError):
    """409 from /ask or /chat: the agent waits for a human approval."""

    @property
    def run_id(self) -> str | None:
        return self.detail.get("run_id") if isinstance(self.detail, dict) else None

    @property
    def approval_id(self) -> str | None:
        return self.detail.get("approval_id") if isinstance(self.detail, dict) else None


class RateLimited(RkjoError):
    """429: budget or rate limit reached."""


class ServiceUnavailable(RkjoError):
    """503: a dependency (LLM, database, agent) is unavailable."""


class RunFailed(Exception):
    """Raised by ``wait_for_run`` when a run ends ``failed`` or ``cancelled``."""

    def __init__(self, run) -> None:
        self.run = run
        super().__init__(f"Run {run.id} ended {run.status}: {run.error}")


def error_for(status_code: int, detail: Any, response=None) -> RkjoError:
    if status_code == 409 and isinstance(detail, dict) and detail.get("code") == "approval_required":
        return ApprovalRequired(status_code, detail, response=response)
    cls = {401: AuthenticationError, 403: PermissionDenied, 404: NotFound, 429: RateLimited,
           503: ServiceUnavailable}.get(status_code, RkjoError)
    return cls(status_code, detail, response=response)
