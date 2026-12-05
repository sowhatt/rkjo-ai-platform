"""Egress guard: the only door for text leaving towards an external provider.

Deny by default. A send needs, together: a policy for (tenant, provider), an
allowed content class, text free of personal data (or pseudonymized if the
policy says so), and a written audit record. Any doubt or internal failure
blocks. Blocking is a normal result carrying a fallback message; only an
error of the injected transport itself propagates. This module never imports
a network library: the caller injects the transport.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable, Iterable

from rkjo_health.data_protection import pii

FALLBACK_MESSAGE = (
    "Je ne peux pas traiter cette demande avec un service externe. "
    "Reformulez sans donnees personnelles ou contactez un professionnel de sante."
)
CONTENT_CLASSES = frozenset({"public", "user_text"})
PII_MODES = frozenset({"block", "pseudonymize"})
MAX_TEXT = 20000
_SLUG = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


def _valid_slug(value: Any) -> bool:
    return isinstance(value, str) and _SLUG.fullmatch(value) is not None


@dataclass(frozen=True)
class ProviderPolicy:
    tenant_id: str
    provider: str
    allowed_content: frozenset = frozenset({"public"})
    pii_mode: str = "block"

    def __post_init__(self):
        if not isinstance(self.tenant_id, str) or not self.tenant_id.strip():
            raise ValueError("tenant_id is required.")
        if not _valid_slug(self.provider):
            raise ValueError("provider must be a lowercase slug.")
        if self.pii_mode not in PII_MODES:
            raise ValueError("unknown pii_mode.")
        content = frozenset(self.allowed_content)
        if not content or not content <= CONTENT_CLASSES:
            raise ValueError("allowed_content must be a non-empty set of known classes.")
        object.__setattr__(self, "allowed_content", content)


@dataclass(frozen=True)
class EgressEvent:
    tenant_id: str
    patient_id: str | None
    provider: str | None
    content_class: str | None
    outcome: str
    reason_code: str


@dataclass(frozen=True)
class EgressResult:
    sent: bool
    reason_code: str
    response: Any = None
    message: str | None = None


class EgressGuard:
    def __init__(
        self,
        policies: Iterable[ProviderPolicy],
        *,
        audit: Callable[[EgressEvent], None],
        sanitize: Callable[[str], tuple[str, list]] = pii.pseudonymize,
    ):
        self._policies: dict[tuple[str, str], ProviderPolicy] = {}
        for policy in policies:
            key = (policy.tenant_id, policy.provider)
            if key in self._policies:
                raise ValueError("duplicate provider policy.")
            self._policies[key] = policy
        self._audit = audit
        self._sanitize = sanitize

    def _finish(self, event: EgressEvent, transport_text: str | None, transport):
        try:
            self._audit(event)
        except Exception:
            return EgressResult(False, "audit_unavailable", message=FALLBACK_MESSAGE)
        if event.outcome != "allow":
            return EgressResult(False, event.reason_code, message=FALLBACK_MESSAGE)
        return EgressResult(True, event.reason_code, response=transport(transport_text))

    def complete(
        self,
        *,
        tenant_id: str,
        patient_id: str | None,
        provider: str,
        content_class: str,
        text: str,
        transport: Callable[[str], Any],
        sanitize: Callable[[str], tuple[str, list]] | None = None,
    ) -> EgressResult:
        """``sanitize`` replaces the guard's default detector for this call only
        (used to treat vetted corpus text and user text differently)."""
        sanitize = sanitize or self._sanitize
        if not isinstance(tenant_id, str) or not tenant_id.strip():
            return EgressResult(False, "invalid_request", message=FALLBACK_MESSAGE)
        patient = patient_id if isinstance(patient_id, str) and patient_id else None
        slug = provider if _valid_slug(provider) else None
        klass = content_class if content_class in CONTENT_CLASSES else None

        def deny(reason: str):
            return self._finish(
                EgressEvent(tenant_id, patient, slug, klass, "deny", reason), None, transport
            )

        if (
            slug is None
            or klass is None
            or not isinstance(text, str)
            or not text.strip()
            or len(text) > MAX_TEXT
        ):
            return deny("invalid_request")
        policy = self._policies.get((tenant_id, slug))
        if policy is None:
            return deny("no_policy")
        if klass not in policy.allowed_content:
            return deny("content_class_not_allowed")
        try:
            clean, findings = sanitize(text)
            reason = "allowed"
            if findings:
                if policy.pii_mode != "pseudonymize":
                    return deny("pii_blocked")
                _, remaining = sanitize(clean)
                if remaining:
                    return deny("pii_blocked")
                reason = "allowed_pseudonymized"
        except Exception:
            return deny("detector_error")
        return self._finish(
            EgressEvent(tenant_id, patient, slug, klass, "allow", reason), clean, transport
        )
