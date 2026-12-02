import hashlib
from rkjo_kernel.security.configuration import authority_from_env
from rkjo_api.distributed_security import authorized_request
import os
import psycopg
from datetime import datetime, timezone
from rkjo_kernel.workflow.outbox import OutboxMessage
from rkjo_api.workflow_security import require_workflow_identity, bind_workflow_metadata, authorize_workflow, authorize_workflow_start, RESERVED
from rkjo_api.identity import AuthenticatedIdentity
from rkjo_api.workflow_start import start_existing_execution
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from typing import Any

from pydantic import BaseModel, Field, ConfigDict

from rkjo_api.bearer_auth import (
    resolve_bearer_identity_with_tenant,
)

from rkjo_api.rag import (
    router as rag_router,
)
from rkjo_api.rag_ocr import router as rag_ocr_router
from rkjo_api.education import (
    router as education_router,
)
from rkjo_api.omnichannel import router as omnichannel_router
from rkjo_api.agents import router as agents_router
from rkjo_api.newsroom import public_router as newsroom_media_router, router as newsroom_router
from rkjo_api.omnichannel_internal import router as omnichannel_internal_router
from rkjo_api.v1.docs import install_v1_docs
from rkjo_api.v1.router import router as v1_router
from rkjo_api.v1.stores import get_api_app_store
from rkjo_kernel.public_api.apps import looks_like_app_key

from rkjo_api.security import (
    API_KEY_HEADER,
    ApiRole,
    is_protected_path,
    required_role_for_request,
    resolve_api_role,
    resolve_api_tenant,
    role_allows,
)

from rkjo_api.dependencies import (
    get_async_dispatcher,
    get_metrics_registry,
    get_workflow_agent_router,
    get_workflow_engine,
    get_workflow_repository,
    get_workflow_uow_factory,
)
from rkjo_kernel.monitoring.metrics import MetricsRegistry
from rkjo_kernel.workflow.async_dispatch import AsyncWorkflowDispatcher
from rkjo_kernel.workflow.agent_routing import WorkflowAgentRouter
from rkjo_kernel.workflow.exceptions import InvalidWorkflowTransitionError
from rkjo_kernel.workflow.engine import WorkflowEngine
from rkjo_kernel.workflow.models.workflow_definition import (
    WorkflowDefinition,
)
from rkjo_kernel.workflow.models.workflow_step import (
    WorkflowStep,
)
from rkjo_kernel.workflow.repository.postgres import (
    PostgreSQLWorkflowRepository,
)


app = FastAPI(
    title="RKJO AI Platform API",
    version="0.1.0",
)

app.state.security_authority = authority_from_env()


app.include_router(
    rag_router
)
app.include_router(rag_ocr_router)
app.include_router(
    education_router
)
app.include_router(omnichannel_router)
app.include_router(agents_router)
app.include_router(newsroom_router)
app.include_router(newsroom_media_router)
app.include_router(omnichannel_internal_router)
app.include_router(v1_router)
install_v1_docs(app)




@app.middleware("http")
async def api_key_security(
    request: Request,
    call_next,
):
    """Protect operational and workflow API resources."""

    if not is_protected_path(
        request.url.path
    ):
        return await call_next(
            request
        )

    role = None
    subject = None
    tenant_id = None
    provided_api_key = None

    authorization = request.headers.get(
        "Authorization"
    )

    app_key = _presented_app_key(request, authorization)

    if app_key is not None:
        resolved = _resolve_app_key(request, app_key)
        if isinstance(resolved, JSONResponse):
            return resolved
        role = ApiRole(resolved.role)
        subject = resolved.subject
        tenant_id = resolved.tenant_id
        request.state.api_app_id = resolved.app_id

    elif (
        authorization
        and authorization.startswith(
            "Bearer "
        )
    ):
        token = authorization[
            len("Bearer "):
        ].strip()

        try:
            (
                subject,
                role,
                tenant_id,
            ) = (
                resolve_bearer_identity_with_tenant(
                    token
                )
            )

        except RuntimeError:
            return JSONResponse(
                status_code=503,
                content={
                    "detail": (
                        "JWT authentication "
                        "is not configured."
                    )
                },
            )

        except Exception:
            return JSONResponse(
                status_code=401,
                content={
                    "detail": (
                        "Invalid or expired JWT."
                    )
                },
                headers={
                    "WWW-Authenticate": "Bearer"
                },
            )

    else:
        try:
            provided_api_key = (
                request.headers.get(
                    API_KEY_HEADER
                )
            )

            role = resolve_api_role(
                provided_api_key
            )

            tenant_id = resolve_api_tenant(
                provided_api_key
            )

        except RuntimeError:
            # /v1 works with database app keys alone: without environment
            # keys, a non-app credential is simply not valid there.
            if request.url.path.startswith("/v1/"):
                role = None
            else:
                return JSONResponse(
                    status_code=503,
                    content={
                        "detail": (
                            "API authentication "
                            "is not configured."
                        )
                    },
                )

        if role is None:
            return JSONResponse(
                status_code=401,
                content={
                    "detail": (
                        "Invalid or missing credentials."
                    )
                },
            )

    required_role = (
        required_role_for_request(
            method=request.method,
            path=request.url.path,
        )
    )

    if not role_allows(
        actual_role=role,
        required_role=required_role,
    ):
        return JSONResponse(
            status_code=403,
            content={
                "detail": (
                    "Insufficient permissions."
                )
            },
        )

    request.state.api_role = role.value

    if subject is not None:
        request.state.api_subject = subject

    if tenant_id is not None:
        request.state.api_tenant_id = tenant_id

    # Deny legacy document mutations before FastAPI constructs SQL/services or
    # persists uploads. Endpoint helpers independently enforce the same binding.
    if ((request.url.path.startswith("/rag/documents") or request.url.path.startswith("/v1/documents"))
            and request.method in {"POST", "PUT", "PATCH", "DELETE"}
            and not tenant_id):
        return JSONResponse(status_code=403, content={"detail": "Tenant-bound identity required for document mutations."})
    principal = subject
    if app_key is not None:
        # Each (application, role) is its own canonical principal, so the
        # distributed authority can grant roles per app independently.
        principal = f"{subject}#{role.value}"
    if principal is None:
        principal = "api-key:" + hashlib.sha256((provided_api_key or "").encode()).hexdigest()[:24]
    return await authorized_request(request, call_next, tenant=tenant_id,
                                    subject=principal, role=role.value)


def _presented_app_key(request: Request, authorization: str | None) -> str | None:
    """Application keys (rk_...) may be sent as X-API-Key or as a Bearer token."""
    header_key = request.headers.get(API_KEY_HEADER)
    if looks_like_app_key(header_key):
        return header_key.strip()
    if authorization and authorization.startswith("Bearer "):
        token = authorization[len("Bearer "):].strip()
        if looks_like_app_key(token):
            return token
    return None


def _resolve_app_key(request: Request, raw_key: str):
    factory = request.app.dependency_overrides.get(get_api_app_store, get_api_app_store)
    try:
        resolved = factory().resolve(raw_key)
    except Exception:
        return JSONResponse(status_code=503, content={"detail": "API key store unavailable."})
    if resolved is None:
        return JSONResponse(status_code=401, content={"detail": "Invalid or missing credentials."},
                            headers={"WWW-Authenticate": "Bearer"})
    return resolved


class MetricsResponse(BaseModel):
    counters: dict[str, int]


class HealthResponse(BaseModel):
    status: str




class WorkflowStepRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    step_id: str
    name: str
    agent_name: str | None = None
    capability_name: str | None = None
    description: str | None = None
    position: int = 0
    input_mapping: dict[str, Any] = Field(
        default_factory=dict
    )
    metadata: dict[str, Any] = Field(
        default_factory=dict
    )


class CreateWorkflowExecutionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workflow_id: str
    name: str
    version: str = "1.0.0"
    description: str | None = None
    steps: list[WorkflowStepRequest]
    input_data: dict[str, Any] = Field(
        default_factory=dict
    )
    metadata: dict[str, Any] = Field(
        default_factory=dict
    )
    execution_id: str | None = None


class WorkflowDispatchResponse(BaseModel):
    execution_id: str
    workflow_id: str
    status: str
    step_id: str
    queue_name: str
    message_id: str
    correlation_id: str


class WorkflowExecutionResponse(BaseModel):
    execution_id: str
    workflow_id: str
    status: str
    current_step_id: str | None
    error: str | None
    progress: float


@app.get(
    "/health",
    response_model=HealthResponse,
)
def health() -> HealthResponse:
    return HealthResponse(
        status="alive"
    )


@app.get(
    "/ready",
    response_model=HealthResponse,
)
def ready(
    repository: PostgreSQLWorkflowRepository = Depends(
        get_workflow_repository
    ),
) -> HealthResponse:
    try:
        repository.initialize_schema()
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="Database unavailable.",
        ) from exc

    return HealthResponse(
        status="ready"
    )


@app.get(
    "/workflows/executions/{execution_id}",
    response_model=WorkflowExecutionResponse,
)
def get_execution(
    execution_id: str,
    identity: AuthenticatedIdentity = Depends(require_workflow_identity),
    engine: WorkflowEngine = Depends(
        get_workflow_engine
    ),
) -> WorkflowExecutionResponse:
    try:
        execution = engine.load_execution(
            execution_id
        )
    except KeyError as exc:
        raise HTTPException(
            status_code=404,
            detail="Workflow execution not found.",
        ) from exc

    authorize_workflow(identity, execution)

    return WorkflowExecutionResponse(
        execution_id=execution.execution_id,
        workflow_id=execution.definition.workflow_id,
        status=execution.status.value,
        current_step_id=execution.current_step_id,
        error=execution.error,
        progress=execution.progress(),
    )


@app.post(
    "/workflows/executions",
    response_model=WorkflowExecutionResponse,
    status_code=201,
)
def create_execution(
    request: CreateWorkflowExecutionRequest,
    identity: AuthenticatedIdentity = Depends(require_workflow_identity),
    engine: WorkflowEngine = Depends(
        get_workflow_engine
    ),
) -> WorkflowExecutionResponse:
    try:
        if any((RESERVED | {"tenant_id"}).intersection(step.metadata) for step in request.steps):
            raise HTTPException(status_code=403, detail="Step authority is server-managed.")
        definition = WorkflowDefinition(
            workflow_id=request.workflow_id,
            name=request.name,
            version=request.version,
            description=request.description,
            steps=[
                WorkflowStep(
                    step_id=step.step_id,
                    name=step.name,
                    agent_name=step.agent_name,
                    capability_name=step.capability_name,
                    description=step.description,
                    position=step.position,
                    input_mapping=step.input_mapping,
                    metadata=step.metadata,
                )
                for step in request.steps
            ],
        )

        execution = engine.create_execution(
            definition,
            input_data=request.input_data,
            metadata=bind_workflow_metadata(identity, request.metadata),
            execution_id=request.execution_id,
        )

    except (ValueError, KeyError) as exc:
        raise HTTPException(
            status_code=422,
            detail=str(exc),
        ) from exc

    authorize_workflow(identity, execution)

    return WorkflowExecutionResponse(
        execution_id=execution.execution_id,
        workflow_id=execution.definition.workflow_id,
        status=execution.status.value,
        current_step_id=execution.current_step_id,
        error=execution.error,
        progress=execution.progress(),
    )


@app.post(
    "/workflows/executions/{execution_id}/start",
    response_model=WorkflowDispatchResponse,
    status_code=202,
)
def start_execution(
    execution_id: str,
    identity: AuthenticatedIdentity = Depends(require_workflow_identity),
    dispatcher: AsyncWorkflowDispatcher = Depends(
        get_async_dispatcher
    ),
    router: WorkflowAgentRouter = Depends(
        get_workflow_agent_router
    ),
    uow_factory=Depends(
        get_workflow_uow_factory
    ),
) -> WorkflowDispatchResponse:
    """Atomically start a workflow and enqueue its first dispatch intent."""
    started = start_existing_execution(
        execution_id=execution_id,
        identity=identity,
        dispatcher=dispatcher,
        router=router,
        uow_factory=uow_factory,
        metrics=get_metrics_registry(),
    )
    execution = started.execution

    return WorkflowDispatchResponse(
        execution_id=execution.execution_id,
        workflow_id=execution.definition.workflow_id,
        status=execution.status.value,
        step_id=started.step_id,
        queue_name=started.queue_name,
        message_id=started.message_id,
        correlation_id=started.correlation_id,
    )


@app.get(
    "/metrics",
    response_model=MetricsResponse,
)
def metrics(
    registry: MetricsRegistry = Depends(
        get_metrics_registry
    ),
) -> MetricsResponse:
    return MetricsResponse(
        counters=registry.snapshot()
    )
