"""Social post drafts awaiting human review."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from enum import StrEnum
from threading import RLock
from typing import Any, Protocol
from uuid import uuid4


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Platform(StrEnum):
    FACEBOOK = "facebook"
    TIKTOK = "tiktok"


class DraftStatus(StrEnum):
    PENDING_REVIEW = "pending_review"
    PUBLISHING = "publishing"
    PUBLISHED = "published"
    REJECTED = "rejected"
    FAILED = "failed"


@dataclass(frozen=True)
class Slide:
    heading: str
    lines: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "Slide":
        return cls(heading=str(value.get("heading", "")), lines=tuple(str(x) for x in value.get("lines", ())))


@dataclass(frozen=True)
class SocialDraft:
    tenant_id: str
    platform: Platform
    topic: str
    text: str
    source_urls: tuple[str, ...]
    slides: tuple[Slide, ...] = ()
    hashtags: tuple[str, ...] = ()
    video_script: str | None = None
    verification_note: str | None = None
    media_names: tuple[str, ...] = ()
    # Digital-twin video (avatar reading video_script). None when not requested.
    video_status: str | None = None  # rendering | ready | failed
    video_job_id: str | None = None
    video_name: str | None = None
    video_error: str | None = None
    ai_disclosure: str | None = None
    draft_id: str = field(default_factory=lambda: uuid4().hex)
    status: DraftStatus = DraftStatus.PENDING_REVIEW
    created_by: str | None = None
    run_id: str | None = None
    decided_by: str | None = None
    decision_reason: str | None = None
    external_id: str | None = None
    error: str | None = None
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)

    def __post_init__(self) -> None:
        object.__setattr__(self, "platform", Platform(self.platform))
        object.__setattr__(self, "status", DraftStatus(self.status))
        if not self.tenant_id or not self.tenant_id.strip():
            raise ValueError("Draft tenant_id must not be empty.")
        if not self.source_urls:
            raise ValueError("A draft must cite at least one source.")

    @property
    def has_video(self) -> bool:
        return self.video_status == "ready" and bool(self.video_name)

    def caption(self) -> str:
        """The exact text sent to the platform: body, hashtags, then sources."""
        parts = [self.text.strip()]
        if self.has_video and self.ai_disclosure:
            parts.append(self.ai_disclosure.strip())
        if self.hashtags:
            parts.append(" ".join(h if h.startswith("#") else f"#{h}" for h in self.hashtags))
        parts.append("Sources : " + " · ".join(self.source_urls))
        return "\n\n".join(p for p in parts if p)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["platform"] = self.platform.value
        data["status"] = self.status.value
        data["created_at"] = self.created_at.isoformat()
        data["updated_at"] = self.updated_at.isoformat()
        data["caption"] = self.caption()
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SocialDraft":
        data = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        for key in ("source_urls", "hashtags", "media_names"):
            data[key] = tuple(data.get(key) or ())
        data["slides"] = tuple(Slide.from_dict(s) for s in data.get("slides") or ())
        for key in ("created_at", "updated_at"):
            if isinstance(data.get(key), str):
                data[key] = datetime.fromisoformat(data[key])
        return cls(**data)

    def evolve(self, **changes: Any) -> "SocialDraft":
        return replace(self, updated_at=utc_now(), **changes)


class DraftStore(Protocol):
    def save(self, draft: SocialDraft) -> SocialDraft: ...
    def get(self, draft_id: str, *, tenant_id: str) -> SocialDraft | None: ...
    def list(self, *, tenant_id: str, status: DraftStatus | None = None, limit: int = 50) -> list[SocialDraft]: ...


class InMemoryDraftStore:
    def __init__(self) -> None:
        self._items: dict[str, SocialDraft] = {}
        self._lock = RLock()

    def save(self, draft: SocialDraft) -> SocialDraft:
        with self._lock:
            current = self._items.get(draft.draft_id)
            if current is not None and current.tenant_id != draft.tenant_id:
                raise ValueError("Cannot overwrite a draft across tenants.")
            self._items[draft.draft_id] = draft
            return draft

    def get(self, draft_id: str, *, tenant_id: str) -> SocialDraft | None:
        draft = self._items.get(draft_id)
        return draft if draft is not None and draft.tenant_id == tenant_id else None

    def list(self, *, tenant_id: str, status: DraftStatus | None = None, limit: int = 50) -> list[SocialDraft]:
        items = [d for d in self._items.values() if d.tenant_id == tenant_id and (status is None or d.status == status)]
        items.sort(key=lambda d: d.created_at, reverse=True)
        return items[:limit]


class PostgresDraftStore:
    """Drafts as JSONB rows in ``rkjo_social_drafts``."""

    def __init__(self, connect, *, ensure_schema: bool = True) -> None:
        self._connect = connect
        if ensure_schema:
            self.initialize_schema()

    def initialize_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS rkjo_social_drafts (
                    draft_id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TIMESTAMPTZ NOT NULL,
                    data JSONB NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS rkjo_social_drafts_tenant_idx "
                "ON rkjo_social_drafts (tenant_id, status, created_at DESC)"
            )

    def save(self, draft: SocialDraft) -> SocialDraft:
        payload = json.dumps(draft.to_dict(), ensure_ascii=False)
        with self._connect() as conn:
            row = conn.execute(
                """
                INSERT INTO rkjo_social_drafts (draft_id, tenant_id, status, created_at, data)
                VALUES (%s, %s, %s, %s, %s::jsonb)
                ON CONFLICT (draft_id) DO UPDATE SET status = EXCLUDED.status, data = EXCLUDED.data
                WHERE rkjo_social_drafts.tenant_id = EXCLUDED.tenant_id
                RETURNING draft_id
                """,
                (draft.draft_id, draft.tenant_id, draft.status.value, draft.created_at, payload),
            ).fetchone()
        if row is None:
            raise ValueError("Cannot overwrite a draft across tenants.")
        return draft

    def get(self, draft_id: str, *, tenant_id: str) -> SocialDraft | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT data FROM rkjo_social_drafts WHERE draft_id = %s AND tenant_id = %s",
                (draft_id, tenant_id),
            ).fetchone()
        return SocialDraft.from_dict(_json(row[0])) if row else None

    def list(self, *, tenant_id: str, status: DraftStatus | None = None, limit: int = 50) -> list[SocialDraft]:
        query = "SELECT data FROM rkjo_social_drafts WHERE tenant_id = %s"
        params: list[Any] = [tenant_id]
        if status is not None:
            query += " AND status = %s"
            params.append(DraftStatus(status).value)
        query += " ORDER BY created_at DESC LIMIT %s"
        params.append(max(1, min(int(limit), 200)))
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [SocialDraft.from_dict(_json(r[0])) for r in rows]


def _json(value: Any) -> dict[str, Any]:
    return json.loads(value) if isinstance(value, (str, bytes)) else value
