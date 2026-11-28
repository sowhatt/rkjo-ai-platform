"""A dedicated, clean OpenAPI document for the public API.

``/v1/openapi.json`` only describes ``/v1`` routes (internal and legacy routes
stay out of it), and ``/v1/docs`` serves Swagger UI for it. Both are public.
The SDKs in ``sdk/`` follow this document.
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse

V1_VERSION = "1.0.0"

DESCRIPTION = """
One entry point for applications that use RKJO.

**Authentication.** Send an application key as `X-API-Key: rk_...` (or
`Authorization: Bearer rk_...`). Keys are created by an administrator with
`POST /v1/admin/apps/{app_id}/keys`; each key has one role (`viewer`,
`operator`, `admin`) and its application is bound to one tenant. End users of a
first-party UI can instead send their OIDC access token as a Bearer token.

**Tenancy.** The tenant always comes from the credential. Requests cannot
choose or widen it.

**Long tasks.** Workflow runs are asynchronous: poll
`GET /v1/workflows/runs/{id}` or register a webhook for `workflow.run.*`.
Webhook deliveries are signed with `X-Rkjo-Signature: v1=<hex HMAC-SHA256>` over
`"<X-Rkjo-Timestamp>.<raw body>"`.

**Errors** are JSON objects with a `detail` field.
"""

TAGS = [
    {"name": "identity", "description": "The calling credential."},
    {"name": "ask", "description": "Grounded answers and conversations."},
    {"name": "documents", "description": "Knowledge base documents of the tenant."},
    {"name": "workflows", "description": "Named workflow templates and their asynchronous runs."},
    {"name": "webhooks", "description": "Signed notifications when long tasks finish."},
    {"name": "admin", "description": "Applications, API keys and workflow templates (admin role)."},
]


def build_v1_openapi(app: FastAPI) -> dict:
    from rkjo_api.v1.router import router

    routes = [r for r in router.routes if getattr(r, "include_in_schema", True)]
    schema = get_openapi(title="RKJO Public API", version=V1_VERSION, description=DESCRIPTION, routes=routes,
                         tags=TAGS)
    schema["servers"] = [{"url": "/"}]
    return schema


def install_v1_docs(app: FastAPI) -> None:
    cache: dict[str, dict] = {}

    @app.get("/v1/openapi.json", include_in_schema=False)
    def v1_openapi() -> JSONResponse:
        if "schema" not in cache:
            cache["schema"] = build_v1_openapi(app)
        return JSONResponse(cache["schema"])

    @app.get("/v1/docs", include_in_schema=False)
    def v1_docs():
        return get_swagger_ui_html(openapi_url="/v1/openapi.json", title="RKJO Public API")
