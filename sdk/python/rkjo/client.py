"""Synchronous client for the RKJO public API (/v1)."""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, BinaryIO, Iterator, Sequence

import httpx

from rkjo.errors import RunFailed, error_for

DEFAULT_BASE_URL = "http://localhost:8000"
DEFAULT_TIMEOUT = 60.0
TERMINAL_STATUSES = {"completed", "failed", "cancelled"}
RETRYABLE_STATUSES = {429, 502, 503, 504}


def _build(cls, data: dict[str, Any]):
    names = {f.name for f in fields(cls)}
    return cls(**{k: v for k, v in data.items() if k in names}, raw=data)


@dataclass
class Source:
    citation: int
    document_id: str
    chunk_id: str
    score: float
    page_number: int | None = None
    raw: dict[str, Any] = field(default_factory=dict, repr=False)


@dataclass
class Answer:
    answer: str
    conversation_id: str
    sources: list[Source] = field(default_factory=list)
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, Any] | None = None
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    def __str__(self) -> str:
        return self.answer


@dataclass
class Document:
    document_id: str
    chunk_count: int
    filename: str | None = None
    content_hash: str | None = None
    created_at: str | None = None
    duplicate: bool | None = None
    raw: dict[str, Any] = field(default_factory=dict, repr=False)


@dataclass
class Run:
    id: str
    workflow: str
    status: str
    created_at: str | None = None
    updated_at: str | None = None
    steps: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None
    output: Any = None
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def done(self) -> bool:
        return self.status in TERMINAL_STATUSES


@dataclass
class Webhook:
    webhook_id: str
    url: str
    events: list[str]
    app_id: str | None = None
    created_at: str | None = None
    secret: str | None = None
    raw: dict[str, Any] = field(default_factory=dict, repr=False)


@dataclass
class ApiKey:
    key_id: str
    prefix: str
    role: str
    created_at: str | None = None
    last_used_at: str | None = None
    revoked_at: str | None = None
    secret: str | None = None
    raw: dict[str, Any] = field(default_factory=dict, repr=False)


@dataclass
class App:
    app_id: str
    name: str
    tenant_id: str
    created_at: str | None = None
    keys: list[ApiKey] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict, repr=False)


def _answer(data: dict[str, Any]) -> Answer:
    answer = _build(Answer, data)
    answer.sources = [_build(Source, s) for s in data.get("sources", [])]
    return answer


def _app(data: dict[str, Any]) -> App:
    app = _build(App, data)
    app.keys = [_build(ApiKey, k) for k in data.get("keys", [])]
    return app


class Rkjo:
    """Client for one application key.

    ``api_key`` defaults to ``RKJO_API_KEY`` and ``base_url`` to ``RKJO_BASE_URL``.
    Pass ``client`` to reuse an ``httpx.Client`` (proxies, custom TLS, tests).
    """

    def __init__(self, api_key: str | None = None, *, base_url: str | None = None,
                 timeout: float = DEFAULT_TIMEOUT, max_retries: int = 2, client: httpx.Client | None = None) -> None:
        self.api_key = api_key or os.getenv("RKJO_API_KEY")
        if not self.api_key:
            raise ValueError("An API key is required (argument or RKJO_API_KEY).")
        self.base_url = (base_url or os.getenv("RKJO_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
        self.max_retries = max_retries
        self._owns_client = client is None
        self._client = client or httpx.Client(timeout=timeout)

    # -- plumbing ---------------------------------------------------------

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> "Rkjo":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _request(self, method: str, path: str, **kwargs) -> Any:
        headers = {"X-API-Key": self.api_key, "User-Agent": "rkjo-python/1.0.0", **kwargs.pop("headers", {})}
        attempts = self.max_retries + 1 if method == "GET" else 1
        for attempt in range(attempts):
            response = self._client.request(method, f"{self.base_url}/v1{path}", headers=headers, **kwargs)
            if response.status_code not in RETRYABLE_STATUSES or attempt == attempts - 1:
                break
            time.sleep(min(2 ** attempt * 0.5, 8))
        if response.status_code >= 400:
            try:
                detail = response.json().get("detail")
            except (ValueError, AttributeError):
                detail = response.text
            raise error_for(response.status_code, detail, response)
        if response.status_code == 204 or not response.content:
            return None
        return response.json()

    # -- identity ---------------------------------------------------------

    def me(self) -> dict[str, Any]:
        return self._request("GET", "/me")

    # -- ask --------------------------------------------------------------

    def ask(self, question: str, *, limit: int = 5, filters: dict[str, Any] | None = None,
            conversation_id: str | None = None) -> Answer:
        body = {"question": question, "limit": limit, "filters": filters or {}}
        if conversation_id:
            body["conversation_id"] = conversation_id
        return _answer(self._request("POST", "/ask", json=body))

    def chat(self, messages: Sequence[dict[str, str]], *, limit: int = 5, filters: dict[str, Any] | None = None,
             conversation_id: str | None = None) -> Answer:
        body = {"messages": list(messages), "limit": limit, "filters": filters or {}}
        if conversation_id:
            body["conversation_id"] = conversation_id
        return _answer(self._request("POST", "/chat", json=body))

    # -- documents --------------------------------------------------------

    def upload_document(self, file: str | Path | bytes | BinaryIO, *, filename: str | None = None,
                        document_id: str | None = None, metadata: dict[str, Any] | None = None) -> Document:
        if isinstance(file, (str, Path)):
            path = Path(file)
            content, filename = path.read_bytes(), filename or path.name
        elif isinstance(file, bytes):
            content = file
        else:
            content = file.read()
            filename = filename or Path(getattr(file, "name", "document")).name
        data: dict[str, str] = {}
        if document_id:
            data["document_id"] = document_id
        if metadata:
            data["metadata"] = json.dumps(metadata)
        result = self._request("POST", "/documents", files={"file": (filename or "document", content)}, data=data)
        return _build(Document, result)

    def list_documents(self, *, limit: int = 50, cursor: str | None = None) -> tuple[list[Document], str | None]:
        params = {"limit": limit, **({"cursor": cursor} if cursor else {})}
        page = self._request("GET", "/documents", params=params)
        return [_build(Document, d) for d in page["items"]], page.get("next_cursor")

    def iter_documents(self, *, page_size: int = 100) -> Iterator[Document]:
        cursor = None
        while True:
            items, cursor = self.list_documents(limit=page_size, cursor=cursor)
            yield from items
            if not cursor:
                return

    def delete_document(self, document_id: str) -> dict[str, Any]:
        return self._request("DELETE", f"/documents/{document_id}")

    # -- workflows --------------------------------------------------------

    def list_workflows(self) -> list[dict[str, Any]]:
        return self._request("GET", "/workflows")["items"]

    def run_workflow(self, workflow: str, input: dict[str, Any] | None = None, *,
                     metadata: dict[str, Any] | None = None, wait: bool = False, timeout: float = 300,
                     poll_interval: float = 2.0) -> Run:
        """Start a run. With ``wait=True``, block until it finishes (prefer webhooks in servers)."""
        run = _build(Run, self._request("POST", "/workflows/runs",
                                        json={"workflow": workflow, "input": input or {}, "metadata": metadata or {}}))
        return self.wait_for_run(run.id, timeout=timeout, poll_interval=poll_interval) if wait else run

    def get_run(self, run_id: str) -> Run:
        return _build(Run, self._request("GET", f"/workflows/runs/{run_id}"))

    def list_runs(self, *, workflow: str | None = None, limit: int = 50,
                  cursor: str | None = None) -> tuple[list[Run], str | None]:
        params: dict[str, Any] = {"limit": limit}
        if workflow:
            params["workflow"] = workflow
        if cursor:
            params["cursor"] = cursor
        page = self._request("GET", "/workflows/runs", params=params)
        return [_build(Run, r) for r in page["items"]], page.get("next_cursor")

    def wait_for_run(self, run_id: str, *, timeout: float = 300, poll_interval: float = 2.0,
                     raise_on_failure: bool = True) -> Run:
        deadline = time.monotonic() + timeout
        while True:
            run = self.get_run(run_id)
            if run.done:
                if raise_on_failure and run.status != "completed":
                    raise RunFailed(run)
                return run
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Run {run_id} still {run.status} after {timeout}s.")
            time.sleep(poll_interval)

    # -- webhooks ---------------------------------------------------------

    def create_webhook(self, url: str, events: Sequence[str]) -> Webhook:
        """The returned ``secret`` is shown only once: store it to verify deliveries."""
        return _build(Webhook, self._request("POST", "/webhooks", json={"url": url, "events": list(events)}))

    def list_webhooks(self) -> list[Webhook]:
        return [_build(Webhook, w) for w in self._request("GET", "/webhooks")["items"]]

    def delete_webhook(self, webhook_id: str) -> None:
        self._request("DELETE", f"/webhooks/{webhook_id}")

    def test_webhook(self, webhook_id: str) -> str:
        return self._request("POST", f"/webhooks/{webhook_id}/test")["event_id"]

    # -- admin ------------------------------------------------------------

    def create_app(self, name: str, *, tenant_id: str | None = None) -> App:
        body = {"name": name, **({"tenant_id": tenant_id} if tenant_id else {})}
        return _app(self._request("POST", "/admin/apps", json=body))

    def list_apps(self) -> list[App]:
        return [_app(a) for a in self._request("GET", "/admin/apps")["items"]]

    def create_key(self, app_id: str, *, role: str = "viewer") -> ApiKey:
        """The returned ``secret`` is the key; it is shown only once."""
        return _build(ApiKey, self._request("POST", f"/admin/apps/{app_id}/keys", json={"role": role}))

    def revoke_key(self, app_id: str, key_id: str) -> None:
        self._request("DELETE", f"/admin/apps/{app_id}/keys/{key_id}")

    def put_workflow(self, name: str, steps: Sequence[dict[str, Any]], *, description: str | None = None,
                     version: str = "1.0.0") -> dict[str, Any]:
        return self._request("PUT", f"/admin/workflows/{name}",
                             json={"steps": list(steps), "description": description, "version": version})
