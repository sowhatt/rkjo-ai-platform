"""RKJO public API, version 1.

One entry point for applications: answer questions, manage documents, run
workflows, receive webhooks, and (for administrators) manage the applications
and API keys that use the platform. Tenant and subject always come from the
authenticated credential, never from the request body.
"""

from __future__ import annotations

import os
import secrets
from datetime import datetime
from typing import Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, Security, UploadFile
from fastapi.security import APIKeyHeader, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from rkjo_api.dependencies import (
    get_async_dispatcher,
    get_metrics_registry,
    get_rag_document_lifecycle_service,
    get_rag_ingestion_pipeline,
    get_workflow_agent_router,
    get_workflow_engine,
    get_workflow_uow_factory,
)
from rkjo_api.identity import (
    AuthenticatedIdentity,
    bind_identity_metadata_tenant,
    bind_identity_tenant,
    get_authenticated_identity,
)
from rkjo_api.security import ApiRole
from rkjo_api.v1.engines import get_ask_engine
from rkjo_api.v1.stores import (
    get_api_app_store,
    get_document_catalog,
    get_run_catalog,
    get_webhook_store,
    get_workflow_template_store,
)
from rkjo_api.workflow_security import authorize_workflow, require_workflow_identity
from rkjo_api.workflow_start import create_and_start_execution
from rkjo_kernel.public_api.apps import AppConflict, AppNotFound, slugify, validate_tenant_id
from rkjo_kernel.public_api.ask import AskEngine, AskMessage, AskRequest
from rkjo_kernel.public_api.runs import run_view
from rkjo_kernel.public_api.webhooks import EVENT_TYPES, WebhookUrlError
from rkjo_kernel.public_api.workflow_templates import validate_template
from rkjo_kernel.workflow.repository.serializer import workflow_execution_to_dict

API_KEY_SCHEME = APIKeyHeader(name="X-API-Key", auto_error=False,
                              description="Application key (rk_...) created in /v1/admin/apps.")
BEARER_SCHEME = HTTPBearer(auto_error=False, description="OIDC/JWT access token, or an application key.")

router = APIRouter(
    prefix="/v1",
    dependencies=[Security(API_KEY_SCHEME), Security(BEARER_SCHEME)],
    responses={401: {"description": "Missing or invalid credentials."},
               403: {"description": "Role or tenant does not allow this operation."}},
)


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------- identity

class MeResponse(BaseModel):
    subject: str | None
    tenant_id: str | None
    role: Literal["viewer", "operator", "admin"]
    app_id: str | None = None


def current_identity(request: Request) -> AuthenticatedIdentity:
    return get_authenticated_identity(request)


def tenant_identity(request: Request) -> AuthenticatedIdentity:
    identity = get_authenticated_identity(request)
    if not identity.tenant_id or not identity.tenant_id.strip():
        raise HTTPException(status_code=403, detail="Tenant-bound identity required.")
    return identity


def principal_of(request: Request, identity: AuthenticatedIdentity) -> str:
    if identity.subject:
        return identity.subject
    # Legacy environment keys carry no subject: derive the same stable
    # principal as the workflow and authority layers.
    import hashlib

    credential = request.headers.get("X-API-Key", "")
    return "api-key:" + hashlib.sha256(credential.encode()).hexdigest()[:24]


@router.get("/me", response_model=MeResponse, tags=["identity"], summary="Who am I")
def me(request: Request, identity: AuthenticatedIdentity = Depends(current_identity)) -> MeResponse:
    return MeResponse(subject=identity.subject, tenant_id=identity.tenant_id, role=identity.role.value,
                      app_id=getattr(request.state, "api_app_id", None))


# ---------------------------------------------------------------- ask / chat

class ChatMessage(ApiModel):
    role: Literal["system", "user", "assistant"]
    content: str = Field(min_length=1, max_length=20_000)


class AskBody(ApiModel):
    question: str = Field(min_length=1, max_length=20_000, examples=["Quels sont les délais de livraison ?"])
    conversation_id: str | None = Field(default=None, max_length=128)
    limit: int = Field(default=5, ge=1, le=20, description="Maximum number of sources to retrieve.")
    filters: dict[str, Any] = Field(default_factory=dict, description="Document metadata filters.")


class ChatBody(ApiModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=100)
    conversation_id: str | None = Field(default=None, max_length=128)
    limit: int = Field(default=5, ge=1, le=20)
    filters: dict[str, Any] = Field(default_factory=dict)


class Source(BaseModel):
    citation: int
    document_id: str
    chunk_id: str
    score: float
    page_number: int | None = None
    filename: str | None = None
    excerpt: str | None = None


class AnswerResponse(BaseModel):
    conversation_id: str
    answer: str
    sources: list[Source]
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    usage: dict[str, Any] | None = None


def _run_ask(request: Request, identity: AuthenticatedIdentity, engine: AskEngine, *,
             messages: list[AskMessage], conversation_id: str | None, limit: int,
             filters: dict[str, Any]) -> AnswerResponse:
    from rkjo_kernel.llm.gateway import LLMBudgetExceededError
    from rkjo_kernel.llm.router import LLMRoutingError

    bind_identity_tenant(identity=identity, filters=None, require_tenant=True)
    if "tenant_id" in filters and filters["tenant_id"] != identity.tenant_id:
        raise HTTPException(status_code=403, detail="Cross-tenant access is not permitted.")
    try:
        ask_request = AskRequest(
            tenant_id=identity.tenant_id,
            subject=principal_of(request, identity),
            app_id=getattr(request.state, "api_app_id", None),
            messages=tuple(messages),
            conversation_id=conversation_id,
            limit=limit,
            metadata_filters={k: v for k, v in filters.items() if k != "tenant_id"},
            request_id=str(uuid4()),
        )
        result = engine.ask(ask_request)
    except HTTPException:
        raise
    except LLMBudgetExceededError as exc:
        raise HTTPException(status_code=429, detail="LLM budget unavailable.") from exc
    except PermissionError as exc:
        approval_id = getattr(exc, "approval_id", None)
        if approval_id is None:
            raise HTTPException(status_code=403, detail="Operation not permitted.") from exc
        raise HTTPException(status_code=409, detail={
            "code": "approval_required", "message": "Human approval is required before the agent continues.",
            "run_id": getattr(exc, "run_id", None), "approval_id": approval_id}) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (LLMRoutingError, RuntimeError) as exc:
        raise HTTPException(status_code=503, detail="Answering engine unavailable.") from exc
    return AnswerResponse(
        conversation_id=result.conversation_id,
        answer=result.answer,
        sources=[Source(citation=s.citation, document_id=s.document_id, chunk_id=s.chunk_id, score=s.score,
                        page_number=s.page_number, filename=getattr(s, "filename", None),
                        excerpt=getattr(s, "excerpt", None)) for s in result.sources],
        tool_calls=list(result.tool_calls),
        usage=result.usage,
    )


@router.post("/ask", response_model=AnswerResponse, tags=["ask"], summary="Ask one question")
def ask(body: AskBody, request: Request, identity: AuthenticatedIdentity = Depends(current_identity),
        engine: AskEngine = Depends(get_ask_engine)) -> AnswerResponse:
    """Answer a question grounded in the tenant's documents (or with the agent
    harness when ``RKJO_ASK_ENGINE=harness``)."""
    return _run_ask(request, identity, engine, messages=[AskMessage("user", body.question)],
                    conversation_id=body.conversation_id, limit=body.limit, filters=body.filters)


@router.post("/chat", response_model=AnswerResponse, tags=["ask"], summary="Answer a conversation")
def chat(body: ChatBody, request: Request, identity: AuthenticatedIdentity = Depends(current_identity),
         engine: AskEngine = Depends(get_ask_engine)) -> AnswerResponse:
    if body.messages[-1].role != "user":
        raise HTTPException(status_code=422, detail="The last message must come from the user.")
    return _run_ask(request, identity, engine, messages=[AskMessage(m.role, m.content) for m in body.messages],
                    conversation_id=body.conversation_id, limit=body.limit, filters=body.filters)


# ---------------------------------------------------------------- documents

class DocumentItem(BaseModel):
    document_id: str
    filename: str | None
    content_hash: str | None
    chunk_count: int
    created_at: datetime


class DocumentList(BaseModel):
    items: list[DocumentItem]
    next_cursor: str | None = None


class DocumentIngested(BaseModel):
    document_id: str
    content_hash: str
    chunk_count: int
    duplicate: bool


class DocumentDeleted(BaseModel):
    document_id: str
    deleted_chunk_count: int


@router.get("/documents", response_model=DocumentList, tags=["documents"], summary="List documents")
def list_documents(identity: AuthenticatedIdentity = Depends(tenant_identity),
                   limit: int = Query(default=50, ge=1, le=200), cursor: str | None = Query(default=None),
                   catalog=Depends(get_document_catalog)) -> DocumentList:
    try:
        items, next_cursor = catalog.list(identity.tenant_id, limit=limit, cursor=cursor)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return DocumentList(items=[DocumentItem(document_id=i.document_id, filename=i.filename,
                                            content_hash=i.content_hash, chunk_count=i.chunk_count,
                                            created_at=i.created_at) for i in items],
                        next_cursor=next_cursor)


@router.post("/documents", response_model=DocumentIngested, status_code=201, tags=["documents"],
             summary="Upload a document", responses={200: {"description": "Identical content already ingested."}})
async def upload_document(response: Response, request: Request, file: UploadFile = File(...),
                          document_id: str | None = Form(default=None),
                          metadata: str | None = Form(default=None, description="JSON object."),
                          identity: AuthenticatedIdentity = Depends(tenant_identity),
                          pipeline=Depends(get_rag_ingestion_pipeline),
                          webhooks=Depends(get_webhook_store)) -> DocumentIngested:
    from rkjo_api.rag import parse_metadata, persist_upload_temporarily

    parsed = bind_identity_metadata_tenant(identity=identity, metadata=parse_metadata(metadata))
    temporary_path = await persist_upload_temporarily(file)
    try:
        # Ingestion is blocking (OCR, embeddings, inserts): keep it off the event loop.
        result = await run_in_threadpool(pipeline.ingest_file, temporary_path, document_id=document_id,
                                         metadata={**parsed, "original_filename": file.filename or ""})
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    finally:
        temporary_path.unlink(missing_ok=True)
    if result.duplicate:
        response.status_code = 200
    else:
        _publish_safely(webhooks, tenant_id=identity.tenant_id, event_type="document.ingested",
                        data={"document_id": result.document_id, "content_hash": result.content_hash,
                              "chunk_count": result.chunk_count, "filename": file.filename or ""})
    return DocumentIngested(document_id=result.document_id, content_hash=result.content_hash,
                            chunk_count=result.chunk_count, duplicate=result.duplicate)


@router.delete("/documents/{document_id}", response_model=DocumentDeleted, tags=["documents"],
               summary="Delete a document")
def delete_document(document_id: str, identity: AuthenticatedIdentity = Depends(tenant_identity),
                    service=Depends(get_rag_document_lifecycle_service)) -> DocumentDeleted:
    filters = bind_identity_tenant(identity=identity, filters=None, require_tenant=True)
    try:
        result = service.delete_document(document_id, filters=filters)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if result is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    return DocumentDeleted(document_id=result.document_id, deleted_chunk_count=result.deleted_chunk_count)


# ---------------------------------------------------------------- workflows

class WorkflowStepSpec(ApiModel):
    step_id: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=200)
    agent_name: str | None = None
    capability_name: str | None = None
    description: str | None = None
    position: int = 0
    input_mapping: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)


class WorkflowItem(BaseModel):
    name: str
    description: str | None
    version: str
    steps: list[dict[str, Any]]
    updated_at: datetime


class WorkflowList(BaseModel):
    items: list[WorkflowItem]


class RunStep(BaseModel):
    name: str | None
    status: str | None


class Run(BaseModel):
    id: str
    workflow: str
    status: Literal["pending", "running", "completed", "failed", "cancelled"]
    created_at: str | None
    updated_at: str | None
    steps: list[RunStep]
    error: str | None = None
    output: Any = None


class RunList(BaseModel):
    items: list[Run]
    next_cursor: str | None = None


class RunBody(ApiModel):
    workflow: str = Field(min_length=1, max_length=63, examples=["onboarding"])
    input: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict, description="Free-form, returned in webhooks.")


def _template_item(t) -> WorkflowItem:
    return WorkflowItem(name=t.name, description=t.description, version=t.version, steps=list(t.steps),
                        updated_at=t.updated_at)


@router.get("/workflows", response_model=WorkflowList, tags=["workflows"], summary="List workflow templates")
def list_workflows(identity: AuthenticatedIdentity = Depends(tenant_identity),
                   store=Depends(get_workflow_template_store)) -> WorkflowList:
    return WorkflowList(items=[_template_item(t) for t in store.list(identity.tenant_id)])


@router.post("/workflows/runs", response_model=Run, status_code=202, tags=["workflows"],
             summary="Start a workflow run")
def start_run(body: RunBody, identity: AuthenticatedIdentity = Depends(require_workflow_identity),
              store=Depends(get_workflow_template_store), dispatcher=Depends(get_async_dispatcher),
              agent_router=Depends(get_workflow_agent_router), uow_factory=Depends(get_workflow_uow_factory)) -> Run:
    """Start a named workflow. The run finishes asynchronously: poll
    ``GET /v1/workflows/runs/{id}`` or subscribe to ``workflow.run.*`` webhooks."""
    template = store.get(identity.tenant_id, body.workflow)
    if template is None:
        raise HTTPException(status_code=404, detail="Workflow not found.")
    started = create_and_start_execution(
        definition=template.to_definition(), input_data=body.input,
        metadata={**body.metadata, "public_workflow": template.name}, identity=identity,
        dispatcher=dispatcher, router=agent_router, uow_factory=uow_factory, metrics=get_metrics_registry())
    return Run(**run_view(workflow_execution_to_dict(started.execution)))


@router.get("/workflows/runs", response_model=RunList, tags=["workflows"], summary="List runs")
def list_runs(identity: AuthenticatedIdentity = Depends(tenant_identity),
              limit: int = Query(default=50, ge=1, le=200), cursor: str | None = None,
              workflow: str | None = None, catalog=Depends(get_run_catalog)) -> RunList:
    try:
        items, next_cursor = catalog.list(identity.tenant_id, limit=limit, cursor=cursor, workflow=workflow)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return RunList(items=[Run(**i) for i in items], next_cursor=next_cursor)


@router.get("/workflows/runs/{run_id}", response_model=Run, tags=["workflows"], summary="Get a run")
def get_run(run_id: str, identity: AuthenticatedIdentity = Depends(require_workflow_identity),
            engine=Depends(get_workflow_engine)) -> Run:
    try:
        execution = engine.load_execution(run_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Run not found.") from exc
    authorize_workflow(identity, execution)
    return Run(**run_view(workflow_execution_to_dict(execution)))


# ---------------------------------------------------------------- webhooks

class WebhookBody(ApiModel):
    url: str = Field(min_length=8, max_length=2048, examples=["https://example.com/hooks/rkjo"])
    events: list[Literal[EVENT_TYPES]] = Field(min_length=1)  # type: ignore[valid-type]


class Webhook(BaseModel):
    webhook_id: str
    url: str
    events: list[str]
    app_id: str | None
    created_at: datetime


class WebhookCreated(Webhook):
    secret: str = Field(description="Signing secret. Shown only once.")


class WebhookList(BaseModel):
    items: list[Webhook]


class WebhookTest(BaseModel):
    event_id: str


def _webhook(e) -> Webhook:
    return Webhook(webhook_id=e.webhook_id, url=e.url, events=list(e.events), app_id=e.app_id,
                   created_at=e.created_at)


def _publish_safely(store, **kwargs) -> None:
    """Webhook bookkeeping must never fail the user's request."""
    try:
        store.publish(**kwargs)
    except Exception:  # noqa: BLE001 - logged, request already succeeded
        from rkjo_kernel.logging.logger import get_logger

        get_logger("rkjo.webhooks").exception("Could not record webhook event %s.", kwargs.get("event_type"))


@router.get("/webhooks", response_model=WebhookList, tags=["webhooks"], summary="List webhooks")
def list_webhooks(identity: AuthenticatedIdentity = Depends(tenant_identity),
                  store=Depends(get_webhook_store)) -> WebhookList:
    return WebhookList(items=[_webhook(e) for e in store.list_endpoints(identity.tenant_id)])


@router.post("/webhooks", response_model=WebhookCreated, status_code=201, tags=["webhooks"],
             summary="Register a webhook")
def create_webhook(body: WebhookBody, request: Request, identity: AuthenticatedIdentity = Depends(tenant_identity),
                   store=Depends(get_webhook_store)) -> WebhookCreated:
    """Deliveries are signed: ``X-Rkjo-Signature: v1=HMAC_SHA256(secret, "<X-Rkjo-Timestamp>.<body>")``."""
    try:
        endpoint = store.create_endpoint(tenant_id=identity.tenant_id,
                                         app_id=getattr(request.state, "api_app_id", None),
                                         url=body.url, events=body.events)
    except (WebhookUrlError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return WebhookCreated(**_webhook(endpoint).model_dump(), secret=endpoint.secret)


@router.delete("/webhooks/{webhook_id}", status_code=204, tags=["webhooks"], summary="Delete a webhook")
def delete_webhook(webhook_id: str, identity: AuthenticatedIdentity = Depends(tenant_identity),
                   store=Depends(get_webhook_store)) -> Response:
    if not store.delete_endpoint(identity.tenant_id, webhook_id):
        raise HTTPException(status_code=404, detail="Webhook not found.")
    return Response(status_code=204)


@router.post("/webhooks/{webhook_id}/test", response_model=WebhookTest, status_code=202, tags=["webhooks"],
             summary="Send a test event")
def test_webhook(webhook_id: str, identity: AuthenticatedIdentity = Depends(tenant_identity),
                 store=Depends(get_webhook_store)) -> WebhookTest:
    endpoint = next((e for e in store.list_endpoints(identity.tenant_id) if e.webhook_id == webhook_id), None)
    if endpoint is None:
        raise HTTPException(status_code=404, detail="Webhook not found.")
    if "webhook.test" not in endpoint.events:
        raise HTTPException(status_code=409, detail="Subscribe the webhook to 'webhook.test' first.")
    event_id = store.publish(tenant_id=identity.tenant_id, event_type="webhook.test",
                             data={"webhook_id": webhook_id}, only_webhook_id=webhook_id)
    return WebhookTest(event_id=event_id)


# ---------------------------------------------------------------- admin

class AppKey(BaseModel):
    key_id: str
    prefix: str
    role: str
    created_at: datetime
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None


class App(BaseModel):
    app_id: str
    name: str
    tenant_id: str
    created_at: datetime
    keys: list[AppKey]


class AppList(BaseModel):
    items: list[App]


class AppBody(ApiModel):
    name: str = Field(min_length=1, max_length=120, examples=["campus-web"])
    tenant_id: str | None = Field(default=None, description="Defaults to a new dedicated tenant 'app-<name>'.")


class KeyBody(ApiModel):
    role: Literal["viewer", "operator", "admin"] = "viewer"


class KeyCreated(AppKey):
    secret: str = Field(description="The API key. Shown only once; store it in the app's secrets.")


class TemplateBody(ApiModel):
    description: str | None = Field(default=None, max_length=2000)
    version: str = "1.0.0"
    steps: list[WorkflowStepSpec] = Field(min_length=1, max_length=100)


def platform_admin_tenant() -> str | None:
    value = (os.getenv("RKJO_PLATFORM_ADMIN_TENANT") or "").strip()
    return value or None


def admin_identity(request: Request) -> AuthenticatedIdentity:
    identity = get_authenticated_identity(request)
    if identity.role != ApiRole.ADMIN:
        raise HTTPException(status_code=403, detail="Insufficient permissions.")
    return identity


def is_platform_admin(identity: AuthenticatedIdentity) -> bool:
    platform = platform_admin_tenant()
    return platform is not None and identity.tenant_id == platform


def _scope(identity: AuthenticatedIdentity) -> str | None:
    """None means every tenant (platform administrators only)."""
    if is_platform_admin(identity):
        return None
    if not identity.tenant_id:
        raise HTTPException(status_code=403, detail="Tenant-bound identity required.")
    return identity.tenant_id


def _app(a) -> App:
    return App(app_id=a.app_id, name=a.name, tenant_id=a.tenant_id, created_at=a.created_at,
               keys=[AppKey(key_id=k.key_id, prefix=k.prefix, role=k.role, created_at=k.created_at,
                            last_used_at=k.last_used_at, revoked_at=k.revoked_at) for k in a.keys])


def _owned_app(store, app_id: str, identity: AuthenticatedIdentity):
    found = store.get_app(app_id)
    scope = _scope(identity)
    if found is None or (scope is not None and found.tenant_id != scope):
        raise HTTPException(status_code=404, detail="Application not found.")
    return found


@router.get("/admin/apps", response_model=AppList, tags=["admin"], summary="List applications")
def list_apps(identity: AuthenticatedIdentity = Depends(admin_identity), store=Depends(get_api_app_store)) -> AppList:
    return AppList(items=[_app(a) for a in store.list_apps(tenant_id=_scope(identity))])


@router.post("/admin/apps", response_model=App, status_code=201, tags=["admin"], summary="Register an application")
def create_app(body: AppBody, identity: AuthenticatedIdentity = Depends(admin_identity),
               store=Depends(get_api_app_store)) -> App:
    """Platform administrators (tenant ``RKJO_PLATFORM_ADMIN_TENANT``) may bind
    an app to any tenant, and get a dedicated tenant by default. Other
    administrators can only register apps inside their own tenant."""
    scope = _scope(identity)
    if scope is None:
        tenant_id = body.tenant_id or f"app-{slugify(body.name)}"
    else:
        if body.tenant_id not in (None, scope):
            raise HTTPException(status_code=403, detail="Cross-tenant application is not permitted.")
        tenant_id = scope
    try:
        tenant_id = validate_tenant_id(tenant_id)
        try:
            created = store.create_app(name=body.name, tenant_id=tenant_id)
        except AppConflict:
            if body.tenant_id is not None or scope is not None:
                raise
            created = store.create_app(name=body.name, tenant_id=f"{tenant_id[:56]}-{secrets.token_hex(3)}")
    except AppConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _app(created)


@router.get("/admin/apps/{app_id}", response_model=App, tags=["admin"], summary="Get an application")
def get_app(app_id: str, identity: AuthenticatedIdentity = Depends(admin_identity),
            store=Depends(get_api_app_store)) -> App:
    return _app(_owned_app(store, app_id, identity))


@router.post("/admin/apps/{app_id}/keys", response_model=KeyCreated, status_code=201, tags=["admin"],
             summary="Create an API key")
def create_key(app_id: str, body: KeyBody, identity: AuthenticatedIdentity = Depends(admin_identity),
               store=Depends(get_api_app_store)) -> KeyCreated:
    _owned_app(store, app_id, identity)
    try:
        issued = store.issue_key(app_id, role=body.role)
    except AppNotFound as exc:
        raise HTTPException(status_code=404, detail="Application not found.") from exc
    k = issued.key
    return KeyCreated(key_id=k.key_id, prefix=k.prefix, role=k.role, created_at=k.created_at, secret=issued.secret)


@router.delete("/admin/apps/{app_id}/keys/{key_id}", status_code=204, tags=["admin"], summary="Revoke an API key")
def revoke_key(app_id: str, key_id: str, identity: AuthenticatedIdentity = Depends(admin_identity),
               store=Depends(get_api_app_store)) -> Response:
    _owned_app(store, app_id, identity)
    if not store.revoke_key(app_id, key_id):
        raise HTTPException(status_code=404, detail="Key not found or already revoked.")
    return Response(status_code=204)


@router.put("/admin/workflows/{name}", response_model=WorkflowItem, tags=["admin"],
            summary="Publish a workflow template")
def put_workflow(name: str, body: TemplateBody, identity: AuthenticatedIdentity = Depends(admin_identity),
                 store=Depends(get_workflow_template_store)) -> WorkflowItem:
    if not identity.tenant_id:
        raise HTTPException(status_code=403, detail="Tenant-bound identity required.")
    try:
        template = validate_template(tenant_id=identity.tenant_id, name=name, description=body.description,
                                     version=body.version, steps=[s.model_dump() for s in body.steps])
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _template_item(store.put(template))


@router.delete("/admin/workflows/{name}", status_code=204, tags=["admin"], summary="Delete a workflow template")
def delete_workflow(name: str, identity: AuthenticatedIdentity = Depends(admin_identity),
                    store=Depends(get_workflow_template_store)) -> Response:
    if not identity.tenant_id or not store.delete(identity.tenant_id, name):
        raise HTTPException(status_code=404, detail="Workflow not found.")
    return Response(status_code=204)
