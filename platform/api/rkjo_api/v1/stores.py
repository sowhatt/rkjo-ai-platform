"""Lazily built, process-wide stores for the public API.

Each getter is a FastAPI dependency; tests replace them through
``app.dependency_overrides``. The authentication middleware resolves app keys
through the same override table, so one override covers both paths.
"""

from __future__ import annotations

import threading
from functools import lru_cache

from rkjo_api.dependencies import get_database_url

_lock = threading.Lock()


@lru_cache(maxsize=1)
def _app_store(database_url: str):
    from rkjo_kernel.public_api.apps import PostgresApiAppStore

    store = PostgresApiAppStore(database_url)
    store.initialize_schema()
    return store


@lru_cache(maxsize=1)
def _template_store(database_url: str):
    from rkjo_kernel.public_api.workflow_templates import PostgresWorkflowTemplateStore

    store = PostgresWorkflowTemplateStore(database_url)
    store.initialize_schema()
    return store


@lru_cache(maxsize=1)
def _webhook_store(database_url: str):
    from rkjo_kernel.public_api.webhooks import PostgresWebhookStore

    store = PostgresWebhookStore(database_url)
    store.initialize_schema()
    return store


def _cached(builder):
    with _lock:
        return builder(get_database_url())


def get_api_app_store():
    return _cached(_app_store)


def get_workflow_template_store():
    return _cached(_template_store)


def get_webhook_store():
    return _cached(_webhook_store)


def get_document_catalog():
    from rkjo_kernel.public_api.documents import PostgresDocumentCatalog

    from rkjo_kernel.rag.embedding_factory import rag_table

    return PostgresDocumentCatalog(get_database_url(), table_name=rag_table("chunks"))


def get_run_catalog():
    from rkjo_kernel.public_api.runs import PostgresRunCatalog

    return PostgresRunCatalog(get_database_url())


def reset_caches() -> None:
    for builder in (_app_store, _template_store, _webhook_store):
        builder.cache_clear()
