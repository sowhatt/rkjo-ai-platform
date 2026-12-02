import json
from datetime import datetime, timezone

import httpx
import pytest
from PIL import Image
import io

from rkjo_kernel.harness import AgentCatalog, AgentRunner, InMemoryHarnessStateStore
from rkjo_kernel.mission.execution_context import ExecutionContext
from rkjo_newsroom.agents import AGENT_NAME, register_newsroom_agents
from rkjo_newsroom.drafts import DraftStatus, InMemoryDraftStore, Platform, Slide, SocialDraft
from rkjo_newsroom.feeds import NewsCollector, SourceNotAllowed, group_topics, parse_feed
from rkjo_newsroom.publishers import (
    FacebookPagePublisher,
    PublisherNotConfigured,
    TikTokPhotoPublisher,
)
from rkjo_newsroom.service import DraftStateError, NewsroomService
from rkjo_newsroom.sources import NewsSource, is_allowed_url
from rkjo_newsroom.visuals import InMemoryMediaStore

from tests.kernel.harness._scripted_llm import ScriptedLLM, call

NOW = datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc)
SOURCES = (
    NewsSource("La Nation", "https://lanation.bj/feed", "https://lanation.bj"),
    NewsSource("Banouto", "https://www.banouto.bj/feed", "https://www.banouto.bj"),
    NewsSource("Broken", "https://broken.bj/feed", "https://broken.bj"),
)

RSS_NATION = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>
<item><title>Cotonou : la route des pêches ouverte à la circulation</title>
<link>https://lanation.bj/route-des-peches?utm_source=rss</link>
<pubDate>Tue, 01 Dec 2026 09:00:00 +0100</pubDate>
<description><![CDATA[<p>Le gouvernement a inauguré la <b>route des pêches</b>.</p>]]></description></item>
<item><title>Vieille nouvelle</title><link>https://lanation.bj/vieux</link>
<pubDate>Mon, 23 Nov 2026 09:00:00 +0100</pubDate></item>
<item><title>Lien externe</title><link>https://evil.example/x</link>
<pubDate>Tue, 01 Dec 2026 10:00:00 +0100</pubDate></item>
</channel></rss>""".encode()

ATOM_BANOUTO = """<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
<entry><title>Route des pêches à Cotonou : ouverte à la circulation</title>
<link rel="alternate" href="https://www.banouto.bj/article/route-peches"/>
<updated>2026-12-01T11:00:00Z</updated><summary>Ouverture officielle.</summary></entry>
<entry><title>Bac 2027 : le calendrier publié</title>
<link href="https://www.banouto.bj/article/bac-2027"/>
<published>2026-12-01T12:00:00Z</published></entry>
</feed>""".encode()

ARTICLE = b"""<html><head><title>Route des p\xc3\xaaches</title><script>var x=1</script></head>
<body><nav>Menu</nav><article><h1>Route des p\xc3\xaaches</h1><p>Longue de 40 km, la route relie Cotonou \xc3\xa0 Ouidah.</p></article>
<footer>Copyright</footer></body></html>"""


def fake_fetcher(url):
    pages = {
        "https://lanation.bj/feed": RSS_NATION,
        "https://www.banouto.bj/feed": ATOM_BANOUTO,
        "https://lanation.bj/route-des-peches": ARTICLE,
    }
    if url not in pages:
        raise httpx.ConnectError("unreachable")
    return pages[url]


def collector():
    return NewsCollector(SOURCES, fake_fetcher, clock=lambda: NOW)


def service(publishers=None, base_url=None):
    return NewsroomService(
        store=InMemoryDraftStore(),
        media=InMemoryMediaStore(base_url),
        sources=SOURCES,
        publishers=publishers,
        brand="Actu Bénin",
    )


def make_draft(svc, platform=Platform.FACEBOOK, slides=2):
    return svc.create_draft(
        tenant_id="t1",
        platform=platform,
        topic="Route des pêches",
        text="La route des pêches est ouverte.",
        source_urls=["https://lanation.bj/route-des-peches"],
        slides=[Slide("Route des pêches ouverte", ("40 km", "Cotonou–Ouidah"))] * slides,
        hashtags=["#Bénin", "Cotonou"],
    )


# ------------------------------------------------------------------ feeds
def test_parse_rss_and_atom():
    rss = parse_feed(RSS_NATION, source="La Nation")
    assert rss[0].title.startswith("Cotonou") and rss[0].summary == "Le gouvernement a inauguré la route des pêches."
    assert rss[0].published_at.utcoffset().total_seconds() == 3600
    atom = parse_feed(ATOM_BANOUTO, source="Banouto")
    assert [i.url for i in atom] == ["https://www.banouto.bj/article/route-peches", "https://www.banouto.bj/article/bac-2027"]


def test_entity_declarations_are_refused():
    with pytest.raises(ValueError):
        parse_feed(b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><rss/>', source="x")


def test_collect_filters_window_allowlist_and_groups_topics():
    result = collector().collect(hours=24)
    titles = [i["title"] for i in result["items"]]
    assert "Vieille nouvelle" not in titles and "Lien externe" not in titles
    assert len(titles) == 3
    assert result["errors"][0]["source"] == "Broken"
    road = result["topics"][0]
    assert road["source_count"] == 2 and road["needs_verification"] is False
    bac = next(t for t in result["topics"] if "Bac" in t["headline"])
    assert bac["needs_verification"] is True


def test_collect_query_is_accent_insensitive():
    result = collector().collect(hours=24, query="peches")
    assert len(result["items"]) == 2


def test_read_article_only_on_allowed_sites():
    article = collector().read_article("https://lanation.bj/route-des-peches")
    assert "Longue de 40 km" in article["text"] and "Menu" not in article["text"] and "var x" not in article["text"]
    with pytest.raises(SourceNotAllowed):
        collector().read_article("http://169.254.169.254/latest/meta-data")
    assert is_allowed_url("https://sport.lanation.bj/x", SOURCES)
    assert not is_allowed_url("https://lanation.bj.evil.com/x", SOURCES)


def test_group_topics_single_source():
    assert group_topics([]) == []


# ----------------------------------------------------------------- drafts
def test_create_draft_renders_cards_and_caption():
    svc = service()
    draft = make_draft(svc, Platform.TIKTOK, slides=3)
    assert draft.status == DraftStatus.PENDING_REVIEW and len(draft.media_names) == 3
    image = Image.open(io.BytesIO(svc.media.get(draft.media_names[0])))
    assert image.size == (1080, 1920) and image.format == "JPEG"
    assert draft.caption().endswith("Sources : https://lanation.bj/route-des-peches")
    assert "#Bénin #Cotonou" in draft.caption()


def test_draft_requires_allowed_sources_and_slide_count():
    svc = service()
    with pytest.raises(ValueError, match="configured media"):
        svc.create_draft(tenant_id="t1", platform="facebook", topic="x", text="x",
                         source_urls=["https://rumeur.example/x"], slides=[Slide("x")])
    with pytest.raises(ValueError, match="slides"):
        make_draft(svc, Platform.TIKTOK, slides=1)
    with pytest.raises(ValueError):
        SocialDraft(tenant_id="t1", platform="facebook", topic="x", text="x", source_urls=())


def test_draft_roundtrip_dict():
    draft = make_draft(service())
    again = SocialDraft.from_dict(json.loads(json.dumps(draft.to_dict())))
    assert again == draft


class FakePublisher:
    platform = Platform.FACEBOOK

    def __init__(self):
        self.calls = []

    def publish(self, draft, images, urls):
        self.calls.append((draft.caption(), len(images), urls))
        return "page_post_1"


def test_approve_publishes_exact_reviewed_draft_once():
    publisher = FakePublisher()
    svc = service({Platform.FACEBOOK: publisher})
    draft = make_draft(svc)
    svc.edit(draft.draft_id, tenant_id="t1", text="Texte relu par Jo.")
    published = svc.approve(draft.draft_id, tenant_id="t1", decided_by="jo")
    assert published.status == DraftStatus.PUBLISHED and published.external_id == "page_post_1"
    assert publisher.calls[0][0].startswith("Texte relu par Jo.") and publisher.calls[0][1] == 2
    with pytest.raises(DraftStateError):
        svc.approve(draft.draft_id, tenant_id="t1", decided_by="jo")
    assert len(publisher.calls) == 1


def test_approve_without_credentials_keeps_draft_pending():
    svc = service()
    draft = make_draft(svc)
    with pytest.raises(PublisherNotConfigured):
        svc.approve(draft.draft_id, tenant_id="t1", decided_by="jo")
    assert svc.get(draft.draft_id, tenant_id="t1").status == DraftStatus.PENDING_REVIEW


def test_reject_and_tenant_isolation():
    svc = service()
    draft = make_draft(svc)
    with pytest.raises(LookupError):
        svc.reject(draft.draft_id, tenant_id="other", decided_by="x")
    rejected = svc.reject(draft.draft_id, tenant_id="t1", decided_by="jo", reason="Hors sujet")
    assert rejected.status == DraftStatus.REJECTED and rejected.decision_reason == "Hors sujet"


# ------------------------------------------------------------- publishers
def test_facebook_carousel_uses_unpublished_photos_then_feed():
    seen = []

    def handler(request):
        seen.append(request)
        if request.url.path.endswith("/photos"):
            return httpx.Response(200, json={"id": f"photo{len(seen)}"})
        return httpx.Response(200, json={"id": "123_456"})

    publisher = FacebookPagePublisher(page_id="123", page_token="tok", client=httpx.Client(transport=httpx.MockTransport(handler)))
    draft = make_draft(service())
    assert publisher.publish(draft, [b"a", b"b"], []) == "123_456"
    assert [r.url.path for r in seen] == ["/v23.0/123/photos", "/v23.0/123/photos", "/v23.0/123/feed"]
    feed = seen[-1].content.decode()
    assert "attached_media%5B0%5D" in feed and "Sources" in httpx.QueryParams(feed)["message"]


def test_facebook_error_is_reported():
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(400, json={"error": {"message": "bad token"}})))
    publisher = FacebookPagePublisher(page_id="1", page_token="t", client=client)
    svc = service({Platform.FACEBOOK: publisher})
    draft = make_draft(svc, slides=1)
    failed = svc.approve(draft.draft_id, tenant_id="t1", decided_by="jo")
    assert failed.status == DraftStatus.FAILED and "bad token" in failed.error


def test_tiktok_photo_goes_to_inbox_by_default():
    seen = []

    def handler(request):
        seen.append(request)
        if request.url.path.endswith("/oauth/token/"):
            return httpx.Response(200, json={"access_token": "fresh", "refresh_token": "r2"})
        return httpx.Response(200, json={"data": {"publish_id": "p_1"}, "error": {"code": "ok"}})

    publisher = TikTokPhotoPublisher(client_key="k", client_secret="s", refresh_token="r1",
                                     client=httpx.Client(transport=httpx.MockTransport(handler)))
    svc = service({Platform.TIKTOK: publisher}, base_url="https://api.example.bj/public/newsroom-media")
    draft = make_draft(svc, Platform.TIKTOK, slides=3)
    published = svc.approve(draft.draft_id, tenant_id="t1", decided_by="jo")
    assert published.external_id == "p_1"
    body = json.loads(seen[-1].content)
    assert seen[-1].headers["authorization"] == "Bearer fresh"
    assert body["post_mode"] == "MEDIA_UPLOAD" and body["media_type"] == "PHOTO"
    assert len(body["source_info"]["photo_images"]) == 3
    assert body["source_info"]["photo_images"][0].startswith("https://api.example.bj/public/newsroom-media/")
    assert publisher.refresh_token == "r2"


def test_tiktok_needs_public_media_url():
    publisher = TikTokPhotoPublisher(access_token="t", client=httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500))))
    svc = service({Platform.TIKTOK: publisher})
    draft = make_draft(svc, Platform.TIKTOK, slides=2)
    failed = svc.approve(draft.draft_id, tenant_id="t1", decided_by="jo")
    assert failed.status == DraftStatus.FAILED and "RKJO_NEWSROOM_MEDIA_BASE_URL" in failed.error


# ------------------------------------------------------------------ agent
def test_editor_agent_collects_reads_and_drafts_without_publishing():
    svc = service({Platform.FACEBOOK: FakePublisher()})
    catalog = AgentCatalog()
    spec = register_newsroom_agents(catalog, collector=collector(), service=svc)
    assert not any("publish" in t.name for t in spec.tools)
    llm = ScriptedLLM([
        [call("collect_news", "c1", hours=24)],
        [call("read_article", "c2", url="https://lanation.bj/route-des-peches")],
        [call("create_post_draft", "c3", platform="facebook", topic="Route des pêches",
              text="Selon La Nation, la route des pêches est ouverte.",
              source_urls=["https://lanation.bj/route-des-peches", "https://www.banouto.bj/article/route-peches"],
              slides=[{"heading": "Route des pêches ouverte", "lines": ["40 km", "Cotonou–Ouidah"]}],
              hashtags=["Bénin"])],
        "1 brouillon Facebook créé.",
    ])
    runner = AgentRunner(llm=llm, store=InMemoryHarnessStateStore(), catalog=catalog)
    result = runner.run(AGENT_NAME, "Point du jour", context=ExecutionContext(mission_id="m", tenant_id="t1", user_id="jo"))
    assert result.status == "completed", result.error
    assert all(c["ok"] for c in result.tool_calls), result.tool_calls
    drafts = svc.list(tenant_id="t1")
    assert len(drafts) == 1 and drafts[0].status == DraftStatus.PENDING_REVIEW
    assert drafts[0].run_id == result.run_id and drafts[0].created_by == "jo"
    schema = next(t for t in spec.tools if t.name == "create_post_draft").parameters_schema
    assert '"tiktok"' in json.dumps(schema) and "slides" in schema["required"]


def test_editor_rejects_rumour_sources():
    svc = service()
    catalog = AgentCatalog()
    register_newsroom_agents(catalog, collector=collector(), service=svc)
    llm = ScriptedLLM([
        [call("create_post_draft", "c1", platform="facebook", topic="x", text="x",
              source_urls=["https://whatsapp.example/rumeur"], slides=[{"heading": "x"}])],
        "Source refusée.",
    ])
    runner = AgentRunner(llm=llm, store=InMemoryHarnessStateStore(), catalog=catalog)
    result = runner.run(AGENT_NAME, "x", context=ExecutionContext(mission_id="m", tenant_id="t1"))
    assert result.tool_calls[0]["ok"] is False and svc.list(tenant_id="t1") == []
