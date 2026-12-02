"""Digital-twin videos: an avatar of the presenter reads the draft's video_script.

The provider is behind :class:`VideoRenderer` so HeyGen can be swapped for
another service. Rendering is asynchronous: ``start`` returns a job id, then
``status`` is polled until the video is ready and downloaded into the media
store. The video is still a draft: it is published only on approval.

HeyGen environment:
- ``RKJO_HEYGEN_API_KEY``, ``RKJO_HEYGEN_AVATAR_ID`` (your digital twin),
  ``RKJO_HEYGEN_VOICE_ID`` (your cloned voice)
- ``RKJO_NEWSROOM_AI_DISCLOSURE``: line added to the caption of every
  avatar video (default below)
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import urlparse

import httpx

MAX_VIDEO_BYTES = 200_000_000
DEFAULT_AI_DISCLOSURE = "🤖 Vidéo générée par IA : avatar numérique du présentateur, script relu par un humain."


@dataclass(frozen=True, slots=True)
class VideoJob:
    status: str  # rendering | ready | failed
    url: str | None = None
    error: str | None = None


class VideoRenderer(Protocol):
    name: str

    def start(self, *, script: str, title: str) -> str: ...
    def status(self, job_id: str) -> VideoJob: ...


class VideoRenderError(RuntimeError):
    pass


class HeyGenRenderer:
    """HeyGen API v2 (generate) + v1 (status), vertical 1080x1920."""

    name = "heygen"
    API = "https://api.heygen.com"

    def __init__(self, *, api_key: str, avatar_id: str, voice_id: str, client: httpx.Client | None = None) -> None:
        if not (api_key and avatar_id and voice_id):
            raise ValueError("HeyGen needs an API key, an avatar id and a voice id.")
        self.api_key, self.avatar_id, self.voice_id = api_key, avatar_id, voice_id
        self.client = client or httpx.Client(timeout=60.0)

    def _headers(self) -> dict[str, str]:
        return {"X-Api-Key": self.api_key, "Accept": "application/json"}

    def start(self, *, script: str, title: str) -> str:
        script = script.strip()
        if not script:
            raise VideoRenderError("Empty video script.")
        if len(script) > 1500:
            raise VideoRenderError("Video script too long (1500 characters max, about 90 seconds).")
        payload = {
            "title": title[:100],
            "video_inputs": [
                {
                    "character": {"type": "avatar", "avatar_id": self.avatar_id, "avatar_style": "normal"},
                    "voice": {"type": "text", "input_text": script, "voice_id": self.voice_id},
                }
            ],
            "dimension": {"width": 1080, "height": 1920},
        }
        response = self.client.post(f"{self.API}/v2/video/generate", headers=self._headers(), json=payload)
        body = _json(response)
        if response.status_code >= 400 or body.get("error"):
            raise VideoRenderError(f"HeyGen refused the video ({response.status_code}): {body.get('error') or response.text[:300]}")
        return str(body["data"]["video_id"])

    def status(self, job_id: str) -> VideoJob:
        response = self.client.get(f"{self.API}/v1/video_status.get", headers=self._headers(), params={"video_id": job_id})
        body = _json(response)
        if response.status_code >= 400:
            raise VideoRenderError(f"HeyGen status failed ({response.status_code}): {response.text[:300]}")
        data = body.get("data") or {}
        state = str(data.get("status", "")).lower()
        if state == "completed" and data.get("video_url"):
            return VideoJob("ready", url=str(data["video_url"]))
        if state == "failed":
            error = data.get("error")
            return VideoJob("failed", error=str(error.get("message") if isinstance(error, dict) else error)[:500])
        return VideoJob("rendering")


def _json(response: httpx.Response) -> dict:
    try:
        value = response.json()
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def download_video(url: str, *, client: httpx.Client | None = None) -> bytes:
    """Fetch a rendered video from the provider's https URL, size-capped."""
    if urlparse(url).scheme != "https":
        raise VideoRenderError("Video URL must be https.")
    owned = client is None
    client = client or httpx.Client(timeout=120.0, follow_redirects=True)
    try:
        with client.stream("GET", url) as response:
            response.raise_for_status()
            chunks, size = [], 0
            for chunk in response.iter_bytes():
                size += len(chunk)
                if size > MAX_VIDEO_BYTES:
                    raise VideoRenderError("Video too large.")
                chunks.append(chunk)
        return b"".join(chunks)
    finally:
        if owned:
            client.close()


def renderer_from_env() -> VideoRenderer | None:
    key = os.getenv("RKJO_HEYGEN_API_KEY", "").strip()
    if not key:
        return None
    return HeyGenRenderer(
        api_key=key,
        avatar_id=os.getenv("RKJO_HEYGEN_AVATAR_ID", "").strip(),
        voice_id=os.getenv("RKJO_HEYGEN_VOICE_ID", "").strip(),
    )
