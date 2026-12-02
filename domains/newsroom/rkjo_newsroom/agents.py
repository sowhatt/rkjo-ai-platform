"""The ``benin_news_editor`` agent: read Beninese news, prepare social drafts.

It has no publishing tool. Drafts wait in ``/newsroom/drafts`` until a human
approves each one; only then does the service post to Facebook or TikTok.
"""

from __future__ import annotations

import os
from typing import Any

from pydantic import BaseModel, Field

from rkjo_kernel.harness.agent_loop import AgentSpec
from rkjo_kernel.harness.builtin_tools import current_time
from rkjo_kernel.harness.function_tools import FunctionTool
from rkjo_kernel.harness.runner import AgentCatalog
from rkjo_kernel.tools.context import ToolExecutionContext
from rkjo_newsroom.drafts import Platform, Slide
from rkjo_newsroom.feeds import NewsCollector
from rkjo_newsroom.service import NewsroomService

AGENT_NAME = "benin_news_editor"

EDITOR_INSTRUCTIONS = """\
Tu es le rédacteur en chef numérique d'une page d'actualité béninoise sur Facebook et TikTok.
Tu travailles en français, pour un public béninois, avec un ton clair, neutre et respectueux.

Méthode, à chaque demande :
1. Appelle collect_news (24 h par défaut) pour voir les articles et les sujets regroupés.
2. Choisis les sujets les plus importants pour les Béninois (3 à 5 sauf consigne contraire) :
   priorité aux sujets repris par plusieurs médias (source_count élevé), à l'utilité publique
   (santé, éducation, prix, sécurité routière, emploi, sport, culture, décisions officielles).
3. Pour chaque sujet retenu, lis au moins un article complet avec read_article, deux si
   plusieurs médias le couvrent. N'écris rien qui ne soit pas dans les articles lus.
4. Appelle list_recent_drafts pour ne pas refaire un sujet déjà préparé.
5. Pour chaque sujet, crée un brouillon Facebook ET un brouillon TikTok avec create_post_draft.
6. Termine par un récapitulatif : sujets retenus, brouillons créés (id), points à vérifier.

Règles éditoriales, non négociables :
- Cite toujours les URL des articles utilisés dans source_urls. Attribue les faits (« selon La Nation… »).
- Si un sujet n'est couvert que par une seule source (needs_verification), écris
  « Information à confirmer » dans le texte et explique pourquoi dans verification_note.
- Aucune accusation nominative, aucun jugement sur une personne, aucune rumeur, aucun chiffre
  inventé. Pour une affaire judiciaire, emploie le conditionnel et la présomption d'innocence.
- Pas de prise de position politique ni religieuse. Pas de contenu sensationnaliste.
- Le Code du numérique béninois punit la diffusion de fausses informations : en cas de doute,
  ne fais pas le brouillon et signale-le dans le récapitulatif.
- N'invente jamais de citation entre guillemets.

Formats :
- Facebook : 600 à 1 200 caractères. Une accroche, l'essentiel en 3 ou 4 phrases, pourquoi
  c'est important, une question ouverte pour les commentaires. 1 à 2 visuels (slides).
- TikTok : un carrousel de 3 à 5 slides verticales. Slide 1 = titre choc mais exact
  (heading court, 1 ou 2 lignes), slides suivantes = 2 ou 3 points clés courts chacune,
  dernière slide = « À retenir ». Légende (text) de 150 à 400 caractères.
  Ajoute un video_script de 30 à 45 secondes pour TikTok (80 à 120 mots) : il est lu par
  l'avatar numérique du présentateur, à la première personne, en phrases courtes faciles à
  dire, sans emoji ni hashtag, et se termine par « Sources : » suivi des noms des médias.
- 3 à 6 hashtags pertinents, par exemple #Bénin #ActuBénin #Cotonou + le thème.
- Les sources sont ajoutées automatiquement à la fin de la légende : ne les répète pas dans text.
"""


class SlideInput(BaseModel):
    heading: str = Field(min_length=1, max_length=140, description="Titre de la slide, court.")
    lines: list[str] = Field(default_factory=list, max_length=5, description="Points clés, une phrase courte chacun.")


def _identity(context: ToolExecutionContext | None) -> tuple[str, str | None, str | None]:
    execution = context.metadata.get("execution_context") if context is not None else None
    tenant_id = getattr(execution, "tenant_id", None) or (context.tenant_id if context else None)
    if not tenant_id:
        raise PermissionError("Tenant-bound context required.")
    run_id = (context.metadata.get("run_id") if context is not None else None) or getattr(execution, "mission_id", None)
    return tenant_id, getattr(execution, "user_id", None), run_id


def newsroom_tools(collector: NewsCollector, service: NewsroomService) -> list[FunctionTool]:
    def collect_news(hours: int = 24, query: str = "", limit: int = 40) -> dict[str, Any]:
        """Liste les articles récents des médias béninois configurés et les regroupe par sujet (topics, avec le nombre de médias qui en parlent)."""
        return collector.collect(hours=hours, query=query, limit=limit)

    def read_article(url: str) -> dict[str, Any]:
        """Lit le texte d'un article d'un des médias configurés (URL obtenue via collect_news)."""
        return collector.read_article(url)

    def list_recent_drafts(limit: int = 20, context: ToolExecutionContext | None = None) -> dict[str, Any]:
        """Liste les derniers brouillons (sujet, plateforme, statut) pour éviter les doublons."""
        tenant_id, _, _ = _identity(context)
        return {
            "drafts": [
                {"draft_id": d.draft_id, "platform": d.platform.value, "topic": d.topic,
                 "status": d.status.value, "created_at": d.created_at.isoformat(timespec="minutes")}
                for d in service.list(tenant_id=tenant_id, limit=max(1, min(limit, 50)))
            ]
        }

    def create_post_draft(
        platform: Platform,
        topic: str,
        text: str,
        source_urls: list[str],
        slides: list[SlideInput],
        hashtags: list[str] | None = None,
        video_script: str | None = None,
        verification_note: str | None = None,
        context: ToolExecutionContext | None = None,
    ) -> dict[str, Any]:
        """Crée un brouillon de post (facebook ou tiktok) avec ses visuels. Il ne sera publié qu'après validation humaine."""
        tenant_id, user_id, run_id = _identity(context)
        draft = service.create_draft(
            tenant_id=tenant_id,
            platform=platform,
            topic=topic,
            text=text,
            source_urls=source_urls,
            slides=[Slide(heading=s.heading, lines=tuple(s.lines)) for s in slides],
            hashtags=hashtags,
            video_script=video_script,
            verification_note=verification_note,
            created_by=user_id,
            run_id=run_id,
        )
        return {
            "draft_id": draft.draft_id,
            "platform": draft.platform.value,
            "status": draft.status.value,
            "visuals": len(draft.media_names),
            "caption_chars": len(draft.caption()),
        }

    return [
        FunctionTool.from_callable(collect_news, tags=("newsroom",), timeout_ms=120_000),
        FunctionTool.from_callable(read_article, tags=("newsroom",)),
        FunctionTool.from_callable(list_recent_drafts, tags=("newsroom",)),
        FunctionTool.from_callable(create_post_draft, tags=("newsroom",)),
    ]


def register_newsroom_agents(catalog: AgentCatalog, *, collector: NewsCollector, service: NewsroomService) -> AgentSpec:
    editor = AgentSpec(
        name=AGENT_NAME,
        description="Analyse l'actualité béninoise et prépare des brouillons Facebook et TikTok sourcés, à valider avant publication.",
        instructions=EDITOR_INSTRUCTIONS,
        tools=(*newsroom_tools(collector, service), current_time),
        max_steps=int(os.getenv("RKJO_NEWSROOM_MAX_STEPS", "40")),
    )
    catalog.register(editor, replace_existing=True)
    return editor


def build_newsroom(database_url: str | None = None) -> tuple[NewsCollector, NewsroomService]:
    """Collector + service from the environment (Postgres drafts when a URL is given)."""
    from rkjo_newsroom.drafts import InMemoryDraftStore, PostgresDraftStore
    from rkjo_newsroom.publishers import publishers_from_env
    from rkjo_newsroom.sources import sources_from_env
    from rkjo_newsroom.visuals import InMemoryMediaStore, PostgresMediaStore

    sources = sources_from_env()
    base_url = os.getenv("RKJO_NEWSROOM_MEDIA_BASE_URL") or None
    if database_url:
        import psycopg

        connect = lambda: psycopg.connect(database_url)  # noqa: E731
        store: Any = PostgresDraftStore(connect)
        media: Any = PostgresMediaStore(connect, base_url)
    else:
        store, media = InMemoryDraftStore(), InMemoryMediaStore(base_url)
    from rkjo_newsroom.video import renderer_from_env

    service = NewsroomService(
        store=store, media=media, sources=sources, publishers=publishers_from_env(), video_renderer=renderer_from_env()
    )
    return NewsCollector(sources), service


def catalog_hook(catalog: AgentCatalog, *, database_url: str, search_service: Any | None = None) -> None:
    """Hook for ``rkjo_kernel.harness.factory`` (``RKJO_AGENT_DOMAINS=...,newsroom``)."""
    collector, service = build_newsroom(database_url)
    register_newsroom_agents(catalog, collector=collector, service=service)
