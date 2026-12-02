import json

import httpx
import pytest

from rkjo_newsroom.drafts import DraftStatus, InMemoryDraftStore, Platform, Slide
from rkjo_newsroom.publishers import FacebookPagePublisher, TikTokPhotoPublisher
from rkjo_newsroom.service import DraftStateError, NewsroomService
from rkjo_newsroom.sources import NewsSource
from rkjo_newsroom.video import HeyGenRenderer, VideoJob
from rkjo_newsroom.visuals import InMemoryMediaStore

SOURCES = (NewsSource("La Nation", "https://lanation.bj/feed", "https://lanation.bj"),)
SCRIPT = "Bonjour, ici l'actu du Bénin. La route des pêches est ouverte. Sources : La Nation."


class FakeRenderer:
    name = "fake"

    def __init__(self, states):
        self.states = list(states)
        self.started = []

    def start(self, *, script, title):
        self.started.append((script, title))
        return "job-1"

    def status(self, job_id):
        return self.states.pop(0)


class Recorder:
    def __init__(self, platform):
        self.platform = platform
        self.calls = []

    def publish(self, draft, media, urls):
        self.calls.append((draft, media, urls))
        return "ext-1"


def make(renderer, publishers=None, platform=Platform.TIKTOK):
    svc = NewsroomService(
        store=InMemoryDraftStore(), media=InMemoryMediaStore("https://api.example.bj/m"), sources=SOURCES,
        publishers=publishers, video_renderer=renderer, video_downloader=lambda url: b"MP4:" + url.encode(),
    )
    draft = svc.create_draft(
        tenant_id="t1", platform=platform, topic="Route des pêches", text="La route est ouverte.",
        source_urls=["https://lanation.bj/a"], slides=[Slide("A"), Slide("B")], video_script=SCRIPT,
    )
    return svc, draft


def test_tiktok_draft_starts_twin_video_and_waits_for_it_before_approval():
    renderer = FakeRenderer([VideoJob("rendering"), VideoJob("ready", url="https://cdn.heygen.example/v.mp4")])
    publisher = Recorder(Platform.TIKTOK)
    svc, draft = make(renderer, {Platform.TIKTOK: publisher})
    assert draft.video_status == "rendering" and renderer.started == [(SCRIPT, "Route des pêches")]
    with pytest.raises(DraftStateError, match="rendering"):
        svc.approve(draft.draft_id, tenant_id="t1", decided_by="jo")

    assert svc.refresh_pending_videos(tenant_id="t1")[0].video_status == "rendering"
    ready = svc.refresh_video(draft.draft_id, tenant_id="t1")
    assert ready.video_status == "ready" and ready.video_name.endswith(".mp4")
    assert svc.media.get(ready.video_name) == b"MP4:https://cdn.heygen.example/v.mp4"
    assert "Vidéo générée par IA" in ready.caption()

    published = svc.approve(draft.draft_id, tenant_id="t1", decided_by="jo")
    assert published.status == DraftStatus.PUBLISHED
    _, media, urls = publisher.calls[0]
    assert len(media) == 1 and urls == [f"https://api.example.bj/m/{ready.video_name}"]


def test_failed_video_falls_back_to_photos():
    renderer = FakeRenderer([VideoJob("failed", error="avatar not found")])
    publisher = Recorder(Platform.TIKTOK)
    svc, draft = make(renderer, {Platform.TIKTOK: publisher})
    failed = svc.refresh_video(draft.draft_id, tenant_id="t1")
    assert failed.video_status == "failed" and failed.video_error == "avatar not found"
    assert "Vidéo générée par IA" not in failed.caption()
    svc.approve(draft.draft_id, tenant_id="t1", decided_by="jo")
    assert len(publisher.calls[0][1]) == 2  # the two photo cards


def test_facebook_draft_does_not_start_video_automatically():
    renderer = FakeRenderer([])
    svc, draft = make(renderer, platform=Platform.FACEBOOK)
    assert draft.video_status is None and renderer.started == []
    assert svc.request_video(draft.draft_id, tenant_id="t1").video_status == "rendering"


def test_heygen_renderer_payload_and_status():
    seen = []

    def handler(request):
        seen.append(request)
        if request.url.path == "/v2/video/generate":
            return httpx.Response(200, json={"error": None, "data": {"video_id": "vid_9"}})
        return httpx.Response(200, json={"data": {"status": "completed", "video_url": "https://files.heygen.ai/v.mp4"}})

    renderer = HeyGenRenderer(api_key="k", avatar_id="jo_twin", voice_id="jo_voice",
                              client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert renderer.start(script=SCRIPT, title="Route") == "vid_9"
    body = json.loads(seen[0].content)
    assert seen[0].headers["x-api-key"] == "k"
    assert body["dimension"] == {"width": 1080, "height": 1920}
    assert body["video_inputs"][0]["character"]["avatar_id"] == "jo_twin"
    assert body["video_inputs"][0]["voice"] == {"type": "text", "input_text": SCRIPT, "voice_id": "jo_voice"}
    assert renderer.status("vid_9") == VideoJob("ready", url="https://files.heygen.ai/v.mp4")
    assert seen[1].url.params["video_id"] == "vid_9"


def test_platform_video_endpoints():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"id": "v1", "data": {"publish_id": "p1"}, "error": {"code": "ok"}})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    renderer = FakeRenderer([VideoJob("ready", url="https://cdn.example/v.mp4")])
    svc, draft = make(renderer)
    draft = svc.refresh_video(draft.draft_id, tenant_id="t1")

    assert FacebookPagePublisher(page_id="9", page_token="t", client=client).publish(draft, [b"mp4"], []) == "v1"
    assert seen[-1].url.host == "graph-video.facebook.com" and seen[-1].url.path == "/v23.0/9/videos"

    inbox = TikTokPhotoPublisher(access_token="t", client=client)
    assert inbox.publish(draft, [b"mp4"], ["https://api.example.bj/m/x.mp4"]) == "p1"
    assert seen[-1].url.path == "/v2/post/publish/inbox/video/init/"

    direct = TikTokPhotoPublisher(access_token="t", post_mode="DIRECT_POST", client=client)
    direct.publish(draft, [b"mp4"], ["https://api.example.bj/m/x.mp4"])
    payload = json.loads(seen[-1].content)
    assert seen[-1].url.path == "/v2/post/publish/video/init/" and payload["post_info"]["is_aigc"] is True
