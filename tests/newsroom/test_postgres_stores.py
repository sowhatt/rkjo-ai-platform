import os
import uuid

import psycopg
import pytest

from rkjo_newsroom.drafts import DraftStatus, PostgresDraftStore, Slide, SocialDraft
from rkjo_newsroom.visuals import PostgresMediaStore

DATABASE_URL = os.getenv("RKJO_DATABASE_URL", "postgresql://rkjo:rkjo_password@localhost:5432/rkjo")


@pytest.fixture()
def connect():
    try:
        with psycopg.connect(DATABASE_URL) as connection:
            connection.execute("SELECT 1")
    except psycopg.OperationalError:
        pytest.skip("PostgreSQL is unavailable.")
    return lambda: psycopg.connect(DATABASE_URL)


def test_drafts_survive_store_recreation_and_stay_tenant_scoped(connect):
    tenant = f"newsroom-{uuid.uuid4().hex[:8]}"
    draft = SocialDraft(
        tenant_id=tenant, platform="tiktok", topic="Bac 2027", text="Le calendrier est publié.",
        source_urls=("https://www.banouto.bj/article/bac-2027",), slides=(Slide("Bac 2027", ("Juin",)),),
        hashtags=("Bénin",), media_names=("a" * 32 + ".jpg",),
    )
    PostgresDraftStore(connect).save(draft)
    store = PostgresDraftStore(connect)
    assert store.get(draft.draft_id, tenant_id=tenant) == draft
    assert store.get(draft.draft_id, tenant_id="other") is None
    store.save(draft.evolve(status=DraftStatus.REJECTED))
    assert [d.status for d in store.list(tenant_id=tenant)] == [DraftStatus.REJECTED]
    assert store.list(tenant_id=tenant, status=DraftStatus.PENDING_REVIEW) == []
    with pytest.raises(ValueError):
        store.save(SocialDraft.from_dict({**draft.to_dict(), "tenant_id": "other"}))


def test_media_roundtrip(connect):
    media = PostgresMediaStore(connect, "https://api.example.bj/m")
    name = media.put(b"\xff\xd8jpeg")
    assert PostgresMediaStore(connect).get(name) == b"\xff\xd8jpeg"
    assert media.get("../x") is None and media.public_url(name) == f"https://api.example.bj/m/{name}"
