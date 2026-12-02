"""Send an approved draft to Facebook or TikTok.

Only :class:`rkjo_newsroom.service.NewsroomService.approve` calls these, after
a human approved the exact draft. The agent has no publishing tool.

Facebook (Meta Graph API, Page access token with ``pages_manage_posts``):
- ``RKJO_FACEBOOK_PAGE_ID``, ``RKJO_FACEBOOK_PAGE_TOKEN``
- ``RKJO_FACEBOOK_GRAPH_VERSION`` (default ``v23.0``)

TikTok (Content Posting API, scope ``video.upload``; ``video.publish`` for direct post):
- ``RKJO_TIKTOK_ACCESS_TOKEN``, or ``RKJO_TIKTOK_CLIENT_KEY`` +
  ``RKJO_TIKTOK_CLIENT_SECRET`` + ``RKJO_TIKTOK_REFRESH_TOKEN`` to get a fresh one
- ``RKJO_TIKTOK_POST_MODE``: ``MEDIA_UPLOAD`` (default: the post lands in the
  TikTok app inbox and is finished there) or ``DIRECT_POST`` (audited apps only)
- photos are pulled by TikTok from ``RKJO_NEWSROOM_MEDIA_BASE_URL``, whose
  domain must be verified in the TikTok developer portal.
"""

from __future__ import annotations

import json
import os
from typing import Protocol

import httpx

from rkjo_newsroom.drafts import Platform, SocialDraft


class PublisherNotConfigured(RuntimeError):
    """Credentials for this platform are missing."""


class PublishError(RuntimeError):
    """The platform refused the post."""


class Publisher(Protocol):
    platform: Platform

    def publish(self, draft: SocialDraft, images: list[bytes], image_urls: list[str]) -> str: ...


def _check(response: httpx.Response, what: str) -> dict:
    try:
        body = response.json()
    except ValueError:
        body = {}
    if response.status_code >= 400 or (isinstance(body.get("error"), dict) and body["error"].get("code") not in (None, "ok")):
        detail = body.get("error") or response.text[:300]
        raise PublishError(f"{what} failed ({response.status_code}): {detail}")
    return body


class FacebookPagePublisher:
    platform = Platform.FACEBOOK

    def __init__(self, *, page_id: str, page_token: str, graph_version: str = "v23.0", client: httpx.Client | None = None) -> None:
        if not page_id or not page_token:
            raise PublisherNotConfigured("Facebook page id and token are required.")
        self.page_id = page_id
        self.page_token = page_token
        self.base = f"https://graph.facebook.com/{graph_version}"
        self.client = client or httpx.Client(timeout=60.0)

    def _upload_photo(self, image: bytes, *, published: bool, caption: str | None = None) -> dict:
        data = {"access_token": self.page_token, "published": "true" if published else "false"}
        if caption is not None:
            data["caption"] = caption
        response = self.client.post(
            f"{self.base}/{self.page_id}/photos",
            data=data,
            files={"source": ("card.jpg", image, "image/jpeg")},
        )
        return _check(response, "Facebook photo upload")

    def publish(self, draft: SocialDraft, images: list[bytes], image_urls: list[str]) -> str:
        message = draft.caption()
        if draft.has_video:
            response = self.client.post(
                f"{self.base.replace('graph.', 'graph-video.')}/{self.page_id}/videos",
                data={"access_token": self.page_token, "description": message, "title": draft.topic[:250]},
                files={"source": ("twin.mp4", images[0], "video/mp4")},
            )
            return str(_check(response, "Facebook video upload")["id"])
        if len(images) == 1:
            body = self._upload_photo(images[0], published=True, caption=message)
            return str(body.get("post_id") or body["id"])
        data: dict[str, str] = {"access_token": self.page_token, "message": message}
        for index, image in enumerate(images):
            uploaded = self._upload_photo(image, published=False)
            data[f"attached_media[{index}]"] = json.dumps({"media_fbid": uploaded["id"]})
        body = _check(self.client.post(f"{self.base}/{self.page_id}/feed", data=data), "Facebook post")
        return str(body["id"])


class TikTokPhotoPublisher:
    platform = Platform.TIKTOK
    API = "https://open.tiktokapis.com/v2"

    def __init__(
        self,
        *,
        access_token: str | None = None,
        client_key: str | None = None,
        client_secret: str | None = None,
        refresh_token: str | None = None,
        post_mode: str = "MEDIA_UPLOAD",
        client: httpx.Client | None = None,
    ) -> None:
        if not access_token and not (client_key and client_secret and refresh_token):
            raise PublisherNotConfigured("A TikTok access token or refresh credentials are required.")
        if post_mode not in {"MEDIA_UPLOAD", "DIRECT_POST"}:
            raise ValueError("RKJO_TIKTOK_POST_MODE must be MEDIA_UPLOAD or DIRECT_POST.")
        self.access_token = access_token
        self.client_key, self.client_secret, self.refresh_token = client_key, client_secret, refresh_token
        self.post_mode = post_mode
        self.client = client or httpx.Client(timeout=60.0)

    def _token(self) -> str:
        if self.refresh_token:
            body = _check(
                self.client.post(
                    f"{self.API}/oauth/token/",
                    data={
                        "client_key": self.client_key,
                        "client_secret": self.client_secret,
                        "grant_type": "refresh_token",
                        "refresh_token": self.refresh_token,
                    },
                ),
                "TikTok token refresh",
            )
            self.access_token = body["access_token"]
            self.refresh_token = body.get("refresh_token") or self.refresh_token
        return str(self.access_token)

    def _publish_video(self, draft: SocialDraft, video_url: str) -> str:
        source = {"source": "PULL_FROM_URL", "video_url": video_url}
        if self.post_mode == "MEDIA_UPLOAD":
            # Lands in the app inbox; the caption is pasted there before posting.
            url, payload = f"{self.API}/post/publish/inbox/video/init/", {"source_info": source}
        else:
            url = f"{self.API}/post/publish/video/init/"
            payload = {
                "post_info": {
                    "title": draft.caption()[:2200],
                    "privacy_level": os.getenv("RKJO_TIKTOK_PRIVACY_LEVEL", "SELF_ONLY"),
                    "is_aigc": True,
                },
                "source_info": source,
            }
        body = _check(
            self.client.post(
                url,
                headers={"Authorization": f"Bearer {self._token()}", "Content-Type": "application/json; charset=UTF-8"},
                json=payload,
            ),
            "TikTok video post",
        )
        return str(body["data"]["publish_id"])

    def publish(self, draft: SocialDraft, images: list[bytes], image_urls: list[str]) -> str:
        if not image_urls or len(image_urls) != len(images):
            raise PublisherNotConfigured(
                "TikTok pulls photos from a public URL: set RKJO_NEWSROOM_MEDIA_BASE_URL on a verified domain."
            )
        if draft.has_video:
            return self._publish_video(draft, image_urls[0])
        post_info = {"title": draft.topic[:90], "description": draft.caption()[:4000], "auto_add_music": True}
        if self.post_mode == "DIRECT_POST":
            post_info.update({"privacy_level": os.getenv("RKJO_TIKTOK_PRIVACY_LEVEL", "SELF_ONLY"), "disable_comment": False})
        payload = {
            "post_info": post_info,
            "source_info": {"source": "PULL_FROM_URL", "photo_cover_index": 0, "photo_images": image_urls[:35]},
            "post_mode": self.post_mode,
            "media_type": "PHOTO",
        }
        body = _check(
            self.client.post(
                f"{self.API}/post/publish/content/init/",
                headers={"Authorization": f"Bearer {self._token()}", "Content-Type": "application/json; charset=UTF-8"},
                json=payload,
            ),
            "TikTok photo post",
        )
        return str(body["data"]["publish_id"])


def publishers_from_env() -> dict[Platform, Publisher]:
    found: dict[Platform, Publisher] = {}
    page_id, page_token = os.getenv("RKJO_FACEBOOK_PAGE_ID", ""), os.getenv("RKJO_FACEBOOK_PAGE_TOKEN", "")
    if page_id and page_token:
        found[Platform.FACEBOOK] = FacebookPagePublisher(
            page_id=page_id, page_token=page_token, graph_version=os.getenv("RKJO_FACEBOOK_GRAPH_VERSION", "v23.0")
        )
    try:
        found[Platform.TIKTOK] = TikTokPhotoPublisher(
            access_token=os.getenv("RKJO_TIKTOK_ACCESS_TOKEN") or None,
            client_key=os.getenv("RKJO_TIKTOK_CLIENT_KEY") or None,
            client_secret=os.getenv("RKJO_TIKTOK_CLIENT_SECRET") or None,
            refresh_token=os.getenv("RKJO_TIKTOK_REFRESH_TOKEN") or None,
            post_mode=os.getenv("RKJO_TIKTOK_POST_MODE", "MEDIA_UPLOAD").strip().upper(),
        )
    except PublisherNotConfigured:
        pass
    return found
