"""Draft lifecycle: the agent creates, a human approves, then it is published."""

from __future__ import annotations

import os
from typing import Any

from rkjo_newsroom.drafts import DraftStatus, DraftStore, Platform, Slide, SocialDraft
from rkjo_newsroom.publishers import Publisher, PublisherNotConfigured, PublishError
from rkjo_newsroom.sources import NewsSource, is_allowed_url
from rkjo_newsroom.visuals import MediaStore, render_carousel

LIMITS = {
    # platform: (max caption chars, min slides, max slides)
    Platform.FACEBOOK: (3000, 1, 4),
    Platform.TIKTOK: (2200, 2, 6),
}


class DraftNotFound(LookupError):
    pass


class DraftStateError(RuntimeError):
    """The draft is not in a state that allows this action."""


class NewsroomService:
    def __init__(
        self,
        *,
        store: DraftStore,
        media: MediaStore,
        sources: tuple[NewsSource, ...],
        publishers: dict[Platform, Publisher] | None = None,
        brand: str | None = None,
    ) -> None:
        self.store = store
        self.media = media
        self.sources = sources
        self.publishers = dict(publishers or {})
        self.brand = brand or os.getenv("RKJO_NEWSROOM_BRAND", "Actu Bénin")

    # ------------------------------------------------------------- create
    def create_draft(
        self,
        *,
        tenant_id: str,
        platform: Platform | str,
        topic: str,
        text: str,
        source_urls: list[str],
        slides: list[Slide],
        hashtags: list[str] | None = None,
        video_script: str | None = None,
        verification_note: str | None = None,
        created_by: str | None = None,
        run_id: str | None = None,
    ) -> SocialDraft:
        platform = Platform(platform)
        max_chars, min_slides, max_slides = LIMITS[platform]
        urls = tuple(dict.fromkeys(u.strip() for u in source_urls if u and u.strip()))
        if not urls:
            raise ValueError("Cite at least one source article URL.")
        refused = [u for u in urls if not is_allowed_url(u, self.sources)]
        if refused:
            raise ValueError(f"Sources must be articles from the configured media: {refused}")
        if not (min_slides <= len(slides) <= max_slides):
            raise ValueError(f"{platform.value} needs {min_slides} to {max_slides} slides.")
        tags = tuple(dict.fromkeys(t.strip().lstrip("#").replace(" ", "") for t in hashtags or () if t.strip()))[:8]
        draft = SocialDraft(
            tenant_id=tenant_id,
            platform=platform,
            topic=topic.strip()[:200],
            text=text.strip(),
            source_urls=urls,
            slides=tuple(slides),
            hashtags=tags,
            video_script=(video_script or "").strip() or None,
            verification_note=(verification_note or "").strip() or None,
            created_by=created_by,
            run_id=run_id,
        )
        if len(draft.caption()) > max_chars:
            raise ValueError(f"Caption is {len(draft.caption())} characters; {platform.value} allows {max_chars}.")
        names = tuple(self.media.put(card) for card in self._render(draft))
        return self.store.save(draft.evolve(media_names=names))

    def _render(self, draft: SocialDraft) -> list[bytes]:
        media_names = sorted({s.name for s in self.sources if any(is_allowed_url(u, (s,)) for u in draft.source_urls)})
        source_line = "Sources : " + ", ".join(media_names or ["voir la légende"])
        return render_carousel(draft.slides, platform=draft.platform, brand=self.brand, source_line=source_line)

    # ------------------------------------------------------------- review
    def get(self, draft_id: str, *, tenant_id: str) -> SocialDraft:
        draft = self.store.get(draft_id, tenant_id=tenant_id)
        if draft is None:
            raise DraftNotFound("Draft not found.")
        return draft

    def list(self, *, tenant_id: str, status: DraftStatus | None = None, limit: int = 50) -> list[SocialDraft]:
        return self.store.list(tenant_id=tenant_id, status=status, limit=limit)

    def _pending(self, draft_id: str, tenant_id: str) -> SocialDraft:
        draft = self.get(draft_id, tenant_id=tenant_id)
        if draft.status != DraftStatus.PENDING_REVIEW:
            raise DraftStateError(f"Draft is {draft.status.value}, not pending review.")
        return draft

    def edit(self, draft_id: str, *, tenant_id: str, text: str | None = None, hashtags: list[str] | None = None) -> SocialDraft:
        draft = self._pending(draft_id, tenant_id)
        changes: dict[str, Any] = {}
        if text is not None:
            changes["text"] = text.strip()
        if hashtags is not None:
            changes["hashtags"] = tuple(h.strip().lstrip("#") for h in hashtags if h.strip())[:8]
        updated = draft.evolve(**changes)
        if len(updated.caption()) > LIMITS[updated.platform][0]:
            raise ValueError("Caption too long for this platform.")
        return self.store.save(updated)

    def reject(self, draft_id: str, *, tenant_id: str, decided_by: str, reason: str | None = None) -> SocialDraft:
        draft = self._pending(draft_id, tenant_id)
        return self.store.save(draft.evolve(status=DraftStatus.REJECTED, decided_by=decided_by, decision_reason=reason))

    def approve(self, draft_id: str, *, tenant_id: str, decided_by: str) -> SocialDraft:
        """Publish the stored draft exactly as reviewed. Raises if credentials are missing."""
        draft = self._pending(draft_id, tenant_id)
        publisher = self.publishers.get(draft.platform)
        if publisher is None:
            raise PublisherNotConfigured(f"No {draft.platform.value} credentials configured.")
        images = [self.media.get(name) for name in draft.media_names]
        if any(i is None for i in images):
            raise DraftStateError("Draft visuals are missing from the media store.")
        urls = [u for u in (self.media.public_url(n) for n in draft.media_names) if u]
        draft = self.store.save(draft.evolve(status=DraftStatus.PUBLISHING, decided_by=decided_by))
        try:
            external_id = publisher.publish(draft, images, urls)  # type: ignore[arg-type]
        except (PublishError, PublisherNotConfigured) as exc:
            return self.store.save(draft.evolve(status=DraftStatus.FAILED, error=str(exc)[:1000]))
        return self.store.save(draft.evolve(status=DraftStatus.PUBLISHED, external_id=external_id, error=None))

    def retry(self, draft_id: str, *, tenant_id: str, decided_by: str) -> SocialDraft:
        """Put a failed draft back in review so it can be approved again."""
        draft = self.get(draft_id, tenant_id=tenant_id)
        if draft.status != DraftStatus.FAILED:
            raise DraftStateError("Only failed drafts can be retried.")
        self.store.save(draft.evolve(status=DraftStatus.PENDING_REVIEW))
        return self.approve(draft_id, tenant_id=tenant_id, decided_by=decided_by)
