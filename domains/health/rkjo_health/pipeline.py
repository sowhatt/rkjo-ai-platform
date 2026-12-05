"""End-to-end health answering pipeline.

Order, each step able to stop the request with a normal result:
  1. input checks
  2. safety assessment of the ORIGINAL wording (S3/S4 stop here, no model)
  3. pseudonymization of the question (personal data never reaches search
     or the model)
  4. consent, only when patient context is supplied
  5. strict tenant-scoped retrieval (no tenant, no search)
  6. generation through the egress guard (the only door to the model)
  7. citation check: an answer without valid sources is never returned

Known limit: citations prove a source is referenced, not that the claim is
supported by it; a prompt-injected model can still cite a real source.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable

import psycopg

from rkjo_health.audit.events import AuditEvent
from rkjo_health.consent.engine import (
    CONTEXT_ACCESS,
    ConsentError,
    ConsentRequired,
    require_consent,
)
from rkjo_health.data_protection import pii
from rkjo_health.data_protection.egress import FALLBACK_MESSAGE, EgressGuard
from rkjo_health.medical_safety.engine import Level, assess, build_response
from rkjo_kernel.mission.execution_context import ExecutionContext
from rkjo_kernel.rag.rag_answering import RAGAnsweringService

DISCLAIMER = (
    "Ces informations sont générales et ne remplacent pas l'avis d'un "
    "professionnel de santé."
)
SEPARATOR = "\n<<<CONTEXT>>>\n"
MAX_QUESTION = 4000
MAX_PATIENT_CONTEXT = 4000

_TEXTS = {
    "invalid_request": "Votre demande n'est pas valide. Reformulez-la puis réessayez.",
    "consent_required": (
        "Pour utiliser les informations de votre dossier, votre consentement est nécessaire."
    ),
    "consent_unavailable": (
        "Le service de consentement est momentanément indisponible. Réessayez plus tard."
    ),
    "no_sources": (
        "Les sources disponibles ne permettent pas de répondre à cette question."
    ),
    "unsourced": (
        "Je n'ai pas pu produire une réponse suffisamment sourcée. "
        "Consultez un professionnel de santé."
    ),
    "egress_blocked": FALLBACK_MESSAGE,
}


class EgressBlocked(Exception):
    def __init__(self, reason_code: str):
        super().__init__(reason_code)
        self.reason_code = reason_code


@dataclass(frozen=True)
class PipelineResult:
    kind: str
    text: str
    sources: tuple
    stages: tuple


def validate_citations(answer: Any, source_count: Any) -> bool:
    """At least one [n], every [n] canonical and within 1..source_count."""
    if not isinstance(answer, str) or not isinstance(source_count, int) or source_count < 1:
        return False
    found = re.findall(r"\[(\d+)\]", answer)
    return bool(found) and all(
        str(int(value)) == value and 1 <= int(value) <= source_count for value in found
    )


def _segment_sanitize(text: str):
    """Strict on user-provided parts, date-lenient on the vetted corpus part."""
    parts = text.split(SEPARATOR)
    if len(parts) not in (2, 3):
        raise ValueError("unexpected segments")
    cleaned, findings = [], []
    for index, part in enumerate(parts):
        clean, found = pii.pseudonymize(part, lenient_dates=(index == 1))
        cleaned.append(clean)
        findings.extend(found)
    return SEPARATOR.join(cleaned), findings


class GuardedGenerator:
    """Wraps a generator so the egress guard sees everything that leaves."""

    def __init__(self, *, inner, guard: EgressGuard, provider: str, patient_context=None):
        self._inner = inner
        self._guard = guard
        self._provider = provider
        self._patient_context = patient_context

    def generate(self, *, question, context, execution_context=None) -> str:
        if execution_context is None or not execution_context.tenant_id:
            raise EgressBlocked("invalid_request")
        parts = [question, context]
        if self._patient_context is not None:
            parts.append(self._patient_context)
        if any(SEPARATOR in part for part in parts):
            raise EgressBlocked("invalid_request")

        def transport(clean_text: str):
            clean = clean_text.split(SEPARATOR)
            if len(clean) != len(parts):
                raise EgressBlocked("invalid_request")
            clean_question = clean[0]
            if len(clean) == 3:
                clean_question += "\n\nContexte patient : " + clean[2]
            return self._inner.generate(
                question=clean_question,
                context=clean[1],
                execution_context=execution_context,
            )

        result = self._guard.complete(
            tenant_id=execution_context.tenant_id,
            patient_id=execution_context.metadata.get("patient_id"),
            provider=self._provider,
            content_class="user_text",
            text=SEPARATOR.join(parts),
            transport=transport,
            sanitize=_segment_sanitize,
        )
        if not result.sent:
            raise EgressBlocked(result.reason_code)
        return result.response


class HealthAnswerPipeline:
    def __init__(
        self,
        *,
        search_service,
        generator,
        guard: EgressGuard,
        provider: str,
        connect: Callable[[], Any],
        context_builder=None,
        attributions=None,
        audit=None,
    ):
        self._search = search_service
        self._generator = generator
        self._guard = guard
        self._provider = provider
        self._connect = connect
        self._context_builder = context_builder
        # document_id -> attribution line (publisher, title, update date, URL,
        # licence). When given, every answer lists its sources, and an answer
        # citing a document without an attribution is refused.
        self._attributions = attributions
        # Optional hook receiving AuditEvent objects (codes only). A failure of
        # the hook never withholds an answer, least of all an emergency message;
        # it shows up as "audit_failed" in the result stages.
        self._audit = audit

    @staticmethod
    def _result(kind, text=None, sources=(), stages=()):
        return PipelineResult(kind, text if text is not None else _TEXTS[kind],
                              tuple(sources), tuple(stages))

    def _emit(self, event: AuditEvent) -> bool:
        if self._audit is None:
            return True
        try:
            self._audit(event)
            return True
        except Exception:
            return False

    def answer(
        self,
        question,
        *,
        tenant_id,
        patient_id=None,
        patient_context=None,
        country=None,
        limit: int = 5,
    ) -> PipelineResult:
        flags: list = []
        result = self._steps(
            question, tenant_id=tenant_id, patient_id=patient_id,
            patient_context=patient_context, country=country, limit=limit, flags=flags,
        )
        if isinstance(tenant_id, str) and tenant_id.strip():
            patient = patient_id if isinstance(patient_id, str) and patient_id.strip() else None
            outcome = AuditEvent(
                tenant_id, patient, "pipeline_outcome",
                "allow" if result.kind == "answer" else "deny", result.kind,
            )
            if not self._emit(outcome):
                flags.append("audit_failed")
        if flags:
            result = PipelineResult(result.kind, result.text, result.sources,
                                    result.stages + ("audit_failed",))
        return result

    def _steps(
        self,
        question,
        *,
        tenant_id,
        patient_id=None,
        patient_context=None,
        country=None,
        limit: int = 5,
        flags=None,
    ):
        flags = flags if flags is not None else []
        if (
            not isinstance(question, str)
            or not question.strip()
            or len(question) > MAX_QUESTION
            or not isinstance(tenant_id, str)
            or not tenant_id.strip()
            or (patient_id is not None and (not isinstance(patient_id, str) or not patient_id.strip()))
        ):
            return self._result("invalid_request")
        if patient_context is not None and (
            not isinstance(patient_context, str)
            or not patient_context.strip()
            or len(patient_context) > MAX_PATIENT_CONTEXT
            or patient_id is None
        ):
            return self._result("invalid_request")

        stages = ["safety"]
        assessment = assess(question)
        if assessment.blocks_generation:
            alert = AuditEvent(
                tenant_id, patient_id, "safety_alert", "deny",
                assessment.category, int(assessment.level),
            )
            if not self._emit(alert):
                flags.append("audit_failed")
            return self._result("safety", build_response(assessment, country), (), stages)
        support_line = (
            build_response(assessment, country)
            if assessment.category == "suicide_risk" and assessment.level == Level.S2
            else None
        )

        clean_question, _ = pii.pseudonymize(question)

        if patient_context is not None:
            stages.append("consent")
            try:
                with self._connect() as connection:
                    require_consent(
                        connection, tenant_id=tenant_id, patient_id=patient_id,
                        purpose=CONTEXT_ACCESS,
                    )
            except ConsentRequired:
                return self._result("consent_required", stages=stages)
            except ConsentError:
                return self._result("invalid_request", stages=stages)
            except (psycopg.Error, RuntimeError):
                return self._result("consent_unavailable", stages=stages)

        rag = RAGAnsweringService(
            search_service=self._search,
            generator=GuardedGenerator(
                inner=self._generator, guard=self._guard, provider=self._provider,
                patient_context=patient_context,
            ),
            context_builder=self._context_builder,
            require_execution_context=True,
        )
        execution_context = ExecutionContext(
            mission_id="health-answer", tenant_id=tenant_id,
            metadata={"patient_id": patient_id},
        )
        stages.append("rag")
        try:
            answer = rag.answer(clean_question, limit=limit, execution_context=execution_context)
        except EgressBlocked:
            return self._result("egress_blocked", stages=stages)

        if not answer.sources:
            return self._result("no_sources", stages=stages)
        stages.append("citations")
        if not validate_citations(answer.answer, len(answer.sources)):
            return self._result("unsourced", stages=stages)
        text = answer.answer
        if self._attributions is not None:
            lines = []
            for source in answer.sources:
                line = self._attributions.get(source.document_id)
                if not line:
                    return self._result("unsourced", stages=stages)
                lines.append(f"[{source.citation}] {line}")
            text += "\n\nSources :\n" + "\n".join(lines)
        text += f"\n\n{DISCLAIMER}"
        if support_line:
            text += f"\n\n{support_line}"
        return self._result("answer", text, answer.sources, stages)
