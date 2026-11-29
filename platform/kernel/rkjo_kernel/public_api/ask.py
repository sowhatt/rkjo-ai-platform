"""Port between the public ``/v1/ask`` surface and whatever answers it.

The HTTP layer never talks to the RAG service or the agent harness directly:
it builds an :class:`AskRequest` from the *authenticated* identity and hands it
to an :class:`AskEngine`. Two engines exist:

* ``rag`` (default): grounded RAG answering over the tenant's documents.
* ``harness``: the agent tool-calling loop, exposed by
  ``rkjo_kernel.harness.ask_engine:build_ask_engine()``.

The engine is selected with ``RKJO_ASK_ENGINE``. Tenant and subject always come
from authentication, never from the request payload.
"""

from __future__ import annotations

import importlib
import os
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol, runtime_checkable

ASK_ROLES = frozenset({"system", "user", "assistant"})


@dataclass(frozen=True, slots=True)
class AskMessage:
    role: str
    content: str

    def __post_init__(self) -> None:
        if self.role not in ASK_ROLES:
            raise ValueError(f"Unsupported message role '{self.role}'.")
        if not isinstance(self.content, str) or not self.content.strip():
            raise ValueError("Message content must not be empty.")


@dataclass(frozen=True, slots=True)
class AskRequest:
    tenant_id: str
    subject: str
    messages: tuple[AskMessage, ...]
    request_id: str
    app_id: str | None = None
    conversation_id: str | None = None
    limit: int = 5
    metadata_filters: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.tenant_id or not self.tenant_id.strip():
            raise ValueError("AskRequest requires a tenant.")
        if not self.subject or not self.subject.strip():
            raise ValueError("AskRequest requires a subject.")
        if not self.messages:
            raise ValueError("AskRequest requires at least one message.")
        if not any(m.role == "user" for m in self.messages):
            raise ValueError("AskRequest requires a user message.")
        if "tenant_id" in self.metadata_filters and self.metadata_filters["tenant_id"] != self.tenant_id:
            raise ValueError("Cross-tenant filters are not permitted.")

    @property
    def question(self) -> str:
        """The latest user message: what single-turn engines answer."""
        return next(m.content for m in reversed(self.messages) if m.role == "user")


@dataclass(frozen=True, slots=True)
class AskSource:
    citation: int
    document_id: str
    chunk_id: str
    score: float
    page_number: int | None = None
    filename: str | None = None
    excerpt: str | None = None


@dataclass(frozen=True, slots=True)
class AskResponse:
    answer: str
    conversation_id: str
    sources: tuple[AskSource, ...] = ()
    tool_calls: tuple[dict[str, Any], ...] = ()
    usage: dict[str, Any] | None = None


@runtime_checkable
class AskEngine(Protocol):
    def ask(self, request: AskRequest) -> AskResponse: ...


HARNESS_FACTORY = "rkjo_kernel.harness.ask_engine:build_ask_engine"


def configured_engine_name() -> str:
    name = os.getenv("RKJO_ASK_ENGINE", "rag").strip().lower() or "rag"
    if name not in {"rag", "harness"}:
        raise RuntimeError("RKJO_ASK_ENGINE must be 'rag' or 'harness'.")
    return name


def load_factory(spec: str) -> Callable[[], AskEngine]:
    module_name, _, attribute = spec.partition(":")
    if not module_name or not attribute:
        raise RuntimeError(f"Invalid engine factory '{spec}'.")
    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:
        raise RuntimeError(f"Ask engine factory '{spec}' is not installed.") from exc
    factory = getattr(module, attribute, None)
    if not callable(factory):
        raise RuntimeError(f"Ask engine factory '{spec}' is not callable.")
    return factory
