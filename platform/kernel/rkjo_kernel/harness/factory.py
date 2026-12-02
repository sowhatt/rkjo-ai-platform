"""Environment composition of the agent runner for API, worker and /v1/ask.

Uses the same governed LLM gateway as the rest of the platform
(``RKJO_LLM_PROVIDER``/``RKJO_LLM_MODEL`` + token ledger) and durable
PostgreSQL stores for run state and human approvals.

Environment:
- ``RKJO_DATABASE_URL`` (required), ``RKJO_LLM_PROVIDER``, ``RKJO_LLM_MODEL``
- ``RKJO_AGENT_RAG_TOOL`` = ``true`` to give agents the tenant-scoped
  ``search_documents`` tool (default ``true``)
- ``RKJO_AGENT_DOMAINS`` = comma-separated domain packages whose agents are
  added (default ``education``; ``education,newsroom`` adds the
  ``benin_news_editor`` agent; empty to disable)
- ``RKJO_AGENT_PRICING`` = JSON ``{"model": [input_per_M, output_per_M]}``
  to report a cost per run
"""

from __future__ import annotations

import importlib
import json
import logging
import os
from contextlib import contextmanager
from typing import Callable, Iterator

from rkjo_kernel.harness.builtin_tools import default_catalog
from rkjo_kernel.harness.postgres import PostgresHarnessStateStore
from rkjo_kernel.harness.runner import AgentCatalog, AgentRunner, ModelPricing
from rkjo_kernel.runtime.retry_policy import RetryPolicy
from rkjo_kernel.tools.approval import ToolApprovalService
from rkjo_kernel.tools.approval_postgres import PostgresToolApprovalStore

logger = logging.getLogger("rkjo.harness")

CatalogHook = Callable[..., None]  # hook(catalog, *, database_url, search_service)
DOMAIN_HOOKS = {
    "education": "rkjo_education.agents:catalog_hook",
    "newsroom": "rkjo_newsroom.agents:catalog_hook",
}
_catalog_hooks: list[CatalogHook] = []


def register_catalog_hook(hook: CatalogHook) -> CatalogHook:
    """Let a domain package add its agents to every runner built here."""
    if hook not in _catalog_hooks:
        _catalog_hooks.append(hook)
    return hook


def pricing_from_env() -> dict[str, ModelPricing] | None:
    raw = os.getenv("RKJO_AGENT_PRICING", "").strip()
    if not raw:
        return None
    parsed = json.loads(raw)
    return {model: ModelPricing(float(v[0]), float(v[1])) for model, v in parsed.items()}


def _domain_hooks() -> list[CatalogHook]:
    hooks: list[CatalogHook] = []
    for name in os.getenv("RKJO_AGENT_DOMAINS", "education").split(","):
        name = name.strip().lower()
        if not name:
            continue
        target = DOMAIN_HOOKS.get(name)
        if target is None:
            raise ValueError(f"Unknown agent domain '{name}'.")
        module_name, attribute = target.split(":")
        try:
            hooks.append(getattr(importlib.import_module(module_name), attribute))
        except ImportError:
            logger.warning("Agent domain '%s' is not installed; skipped.", name)
    return hooks


def build_catalog(*, search_service=None, database_url: str | None = None) -> AgentCatalog:
    catalog = default_catalog(search_service=search_service)
    for hook in [*_domain_hooks(), *_catalog_hooks] if database_url else _catalog_hooks:
        hook(catalog, database_url=database_url, search_service=search_service)
    return catalog


def _database_url() -> str:
    database_url = (os.getenv("RKJO_DATABASE_URL") or os.getenv("DATABASE_URL") or "").strip()
    if not database_url:
        raise RuntimeError("RKJO_DATABASE_URL is required for durable agent runs.")
    return database_url


def build_agent_runner(kernel, *, catalog: AgentCatalog | None = None) -> AgentRunner:
    """Runner on an already started kernel (worker, long-lived processes)."""
    import psycopg

    if kernel.llm_gateway is None:
        raise RuntimeError("RKJO_LLM_PROVIDER and RKJO_LLM_MODEL are required for agents.")
    database_url = _database_url()
    connect = lambda: psycopg.connect(database_url)  # noqa: E731
    if catalog is None:
        search_service = None
        if os.getenv("RKJO_AGENT_RAG_TOOL", "true").strip().lower() == "true":
            from rkjo_kernel.rag.service_factory import build_search_service

            search_service = build_search_service(database_url=database_url)
        catalog = build_catalog(search_service=search_service, database_url=database_url)
    return AgentRunner(
        llm=kernel.llm_gateway,
        store=PostgresHarnessStateStore(connect, ensure_schema=True),
        catalog=catalog,
        approval_service=ToolApprovalService(PostgresToolApprovalStore(connect, ensure_schema=True)),
        retry_policy=RetryPolicy(max_attempts=3, base_delay_seconds=1.0),
        pricing=pricing_from_env(),
    )


@contextmanager
def open_agent_runner(*, catalog: AgentCatalog | None = None) -> Iterator[AgentRunner]:
    """Yield a fully governed runner on a fresh kernel; closed on exit."""
    from rkjo_kernel.composition import build_platform_kernel

    _database_url()
    kernel = build_platform_kernel()
    kernel.start()
    try:
        yield build_agent_runner(kernel, catalog=catalog)
    finally:
        kernel.stop()
