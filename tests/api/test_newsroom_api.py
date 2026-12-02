import pytest
from fastapi.testclient import TestClient

from rkjo_api.main import app
from rkjo_api.newsroom import get_newsroom_service
from rkjo_newsroom.drafts import InMemoryDraftStore, Platform, Slide
from rkjo_newsroom.service import NewsroomService
from rkjo_newsroom.sources import NewsSource
from rkjo_newsroom.visuals import InMemoryMediaStore

VIEWER = {"X-API-Key": "rkjo-viewer-key"}
OPERATOR = {"X-API-Key": "rkjo-operator-key"}
ADMIN = {"X-API-Key": "rkjo-admin-key"}


class Recorder:
    platform = Platform.FACEBOOK

    def __init__(self):
        self.calls = 0

    def publish(self, draft, images, urls):
        self.calls += 1
        return "fb_1"


@pytest.fixture
def newsroom():
    publisher = Recorder()
    service = NewsroomService(
        store=InMemoryDraftStore(),
        media=InMemoryMediaStore(),
        sources=(NewsSource("La Nation", "https://lanation.bj/feed", "https://lanation.bj"),),
        publishers={Platform.FACEBOOK: publisher},
    )
    draft = service.create_draft(
        tenant_id="tenant-a", platform="facebook", topic="Route", text="Texte.",
        source_urls=["https://lanation.bj/a"], slides=[Slide("Titre", ("point",))],
    )
    overrides = dict(app.dependency_overrides)
    app.dependency_overrides[get_newsroom_service] = lambda: service
    try:
        with TestClient(app) as client:
            yield client, service, draft, publisher
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(overrides)


def test_requires_authentication(newsroom):
    client, *_ = newsroom
    assert client.get("/newsroom/drafts").status_code == 401


def test_viewer_lists_and_reads_media(newsroom):
    client, _, draft, _ = newsroom
    body = client.get("/newsroom/drafts", headers=VIEWER).json()
    assert body["drafts"][0]["draft_id"] == draft.draft_id
    media_url = body["drafts"][0]["media_urls"][0]
    image = client.get(media_url)  # public, no credentials
    assert image.status_code == 200 and image.headers["content-type"] == "image/jpeg"
    assert client.get("/public/newsroom-media/../../etc/passwd").status_code == 404
    assert client.get("/public/newsroom-media/nope.jpg").status_code == 404


def test_only_admin_can_publish(newsroom):
    client, _, draft, publisher = newsroom
    url = f"/newsroom/drafts/{draft.draft_id}/approve"
    assert client.post(url, headers=VIEWER).status_code == 403
    assert client.post(url, headers=OPERATOR).status_code == 403
    assert publisher.calls == 0
    edited = client.patch(f"/newsroom/drafts/{draft.draft_id}", json={"text": "Relu."}, headers=OPERATOR)
    assert edited.status_code == 200 and edited.json()["caption"].startswith("Relu.")
    published = client.post(url, headers=ADMIN)
    assert published.status_code == 200 and published.json()["status"] == "published"
    assert published.json()["external_id"] == "fb_1" and publisher.calls == 1
    assert client.post(url, headers=ADMIN).status_code == 409


def test_operator_can_reject(newsroom):
    client, _, draft, _ = newsroom
    response = client.post(f"/newsroom/drafts/{draft.draft_id}/reject", json={"reason": "Doublon"}, headers=OPERATOR)
    assert response.status_code == 200 and response.json()["status"] == "rejected"
    assert client.get("/newsroom/drafts?status=rejected", headers=VIEWER).json()["drafts"][0]["decision_reason"] == "Doublon"
    assert client.get("/newsroom/drafts/unknown", headers=VIEWER).status_code == 404


def test_missing_credentials_is_explicit(newsroom):
    client, service, _, _ = newsroom
    tiktok = service.create_draft(
        tenant_id="tenant-a", platform="tiktok", topic="Route", text="Texte.",
        source_urls=["https://lanation.bj/a"], slides=[Slide("A"), Slide("B")],
    )
    response = client.post(f"/newsroom/drafts/{tiktok.draft_id}/approve", headers=ADMIN)
    assert response.status_code == 412 and "tiktok" in response.json()["detail"].lower()


def test_video_routes_need_operator_and_a_provider(newsroom):
    client, _, draft, _ = newsroom
    url = f"/newsroom/drafts/{draft.draft_id}/video"
    assert client.post(url, headers=VIEWER).status_code == 403
    response = client.post(url, headers=OPERATOR)
    assert response.status_code == 412 and "HEYGEN" in response.json()["detail"]
    refreshed = client.post(url + "/refresh", headers=OPERATOR)
    assert refreshed.status_code == 200 and refreshed.json()["video_url"] is None
