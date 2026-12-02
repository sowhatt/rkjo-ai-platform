"""Review and publish the newsroom agent's social drafts.

``GET /newsroom/drafts`` (viewer) lists drafts with their caption and visuals.
Approving publishes the stored draft as is, so it is an admin operation.
``GET /public/newsroom-media/{name}`` serves the cards without credentials,
because TikTok pulls photos from a public URL; names are random 128-bit ids.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from rkjo_api.identity import AuthenticatedIdentity
from rkjo_api.workflow_security import require_workflow_identity

router = APIRouter(prefix="/newsroom", tags=["newsroom"])
public_router = APIRouter(prefix="/public/newsroom-media", tags=["newsroom"])


@lru_cache(maxsize=1)
def _newsroom():
    from rkjo_api.dependencies import get_database_url
    from rkjo_newsroom.agents import build_newsroom

    return build_newsroom(get_database_url())[1]


def get_newsroom_service():
    try:
        return _newsroom()
    except (ImportError, RuntimeError, OSError) as exc:
        raise HTTPException(status_code=503, detail="Newsroom unavailable.") from exc


class DraftEditRequest(BaseModel):
    text: str | None = Field(default=None, min_length=1, max_length=4000)
    hashtags: list[str] | None = Field(default=None, max_length=8)


class DraftDecisionRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=2000)


def _public(draft, service) -> dict[str, Any]:
    data = draft.to_dict()
    data["media_urls"] = [f"/public/newsroom-media/{name}" for name in draft.media_names]
    data["video_url"] = f"/public/newsroom-media/{draft.video_name}" if draft.video_name else None
    return data


def _call(fn, *args, **kwargs):
    from rkjo_newsroom.publishers import PublisherNotConfigured
    from rkjo_newsroom.service import DraftNotFound, DraftStateError

    try:
        return fn(*args, **kwargs)
    except DraftNotFound as exc:
        raise HTTPException(status_code=404, detail="Draft not found.") from exc
    except DraftStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except PublisherNotConfigured as exc:
        raise HTTPException(status_code=412, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("/drafts")
def list_drafts(
    status: str | None = None,
    limit: int = 50,
    identity: AuthenticatedIdentity = Depends(require_workflow_identity),
    service=Depends(get_newsroom_service),
) -> dict[str, Any]:
    from rkjo_newsroom.drafts import DraftStatus

    try:
        wanted = DraftStatus(status) if status else None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Unknown status.") from exc
    drafts = service.list(tenant_id=identity.tenant_id, status=wanted, limit=max(1, min(limit, 200)))
    return {"drafts": [_public(d, service) for d in drafts]}


@router.get("/drafts/{draft_id}")
def get_draft(draft_id: str, identity: AuthenticatedIdentity = Depends(require_workflow_identity), service=Depends(get_newsroom_service)):
    return _public(_call(service.get, draft_id, tenant_id=identity.tenant_id), service)


@router.patch("/drafts/{draft_id}")
def edit_draft(
    draft_id: str,
    body: DraftEditRequest,
    identity: AuthenticatedIdentity = Depends(require_workflow_identity),
    service=Depends(get_newsroom_service),
):
    draft = _call(service.edit, draft_id, tenant_id=identity.tenant_id, text=body.text, hashtags=body.hashtags)
    return _public(draft, service)


@router.post("/drafts/{draft_id}/approve")
def approve_draft(draft_id: str, identity: AuthenticatedIdentity = Depends(require_workflow_identity), service=Depends(get_newsroom_service)):
    """Publish the draft on its platform. Admin only."""
    return _public(_call(service.approve, draft_id, tenant_id=identity.tenant_id, decided_by=identity.subject), service)


@router.post("/drafts/{draft_id}/retry")
def retry_draft(draft_id: str, identity: AuthenticatedIdentity = Depends(require_workflow_identity), service=Depends(get_newsroom_service)):
    return _public(_call(service.retry, draft_id, tenant_id=identity.tenant_id, decided_by=identity.subject), service)


@router.post("/drafts/{draft_id}/video")
def request_video(draft_id: str, identity: AuthenticatedIdentity = Depends(require_workflow_identity), service=Depends(get_newsroom_service)):
    """(Re)start the digital-twin video for this draft."""
    return _public(_call(service.request_video, draft_id, tenant_id=identity.tenant_id), service)


@router.post("/drafts/{draft_id}/video/refresh")
def refresh_video(draft_id: str, identity: AuthenticatedIdentity = Depends(require_workflow_identity), service=Depends(get_newsroom_service)):
    return _public(_call(service.refresh_video, draft_id, tenant_id=identity.tenant_id), service)


@router.post("/drafts/{draft_id}/reject")
def reject_draft(
    draft_id: str,
    body: DraftDecisionRequest,
    identity: AuthenticatedIdentity = Depends(require_workflow_identity),
    service=Depends(get_newsroom_service),
):
    draft = _call(service.reject, draft_id, tenant_id=identity.tenant_id, decided_by=identity.subject, reason=body.reason)
    return _public(draft, service)


@public_router.get("/{name}")
def get_media(name: str, service=Depends(get_newsroom_service)) -> Response:
    content = service.media.get(name)
    if content is None:
        raise HTTPException(status_code=404, detail="Not found.")
    from rkjo_newsroom.visuals import media_type

    return Response(content=content, media_type=media_type(name), headers={"Cache-Control": "public, max-age=86400"})
