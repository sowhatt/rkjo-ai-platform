"""News sources the newsroom agent may read (an allow-list)."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from urllib.parse import urlparse


@dataclass(frozen=True, slots=True)
class NewsSource:
    name: str
    feed_url: str
    homepage: str

    @property
    def host(self) -> str:
        return normalize_host(urlparse(self.homepage).hostname or "")


def normalize_host(host: str) -> str:
    host = host.strip().lower().rstrip(".")
    return host[4:] if host.startswith("www.") else host


# Beninese media publishing an RSS feed (WordPress ``/feed`` or SPIP backend).
# Override with RKJO_NEWSROOM_SOURCES (JSON list of {name, feed_url, homepage}).
BENIN_SOURCES: tuple[NewsSource, ...] = (
    NewsSource("La Nation", "https://lanation.bj/feed", "https://lanation.bj"),
    NewsSource("Banouto", "https://www.banouto.bj/feed", "https://www.banouto.bj"),
    NewsSource("Bénin Web TV", "https://beninwebtv.com/feed/", "https://beninwebtv.com"),
    NewsSource("La Nouvelle Tribune", "https://lanouvelletribune.info/feed/", "https://lanouvelletribune.info"),
    NewsSource("Fraternité", "https://fraternitebj.info/feed", "https://fraternitebj.info"),
    NewsSource("ORTB", "https://ortb.bj/feed/", "https://ortb.bj"),
    NewsSource("Matin Libre", "https://www.matinlibre.com/feed", "https://www.matinlibre.com"),
    NewsSource("24 Heures au Bénin", "https://www.24haubenin.info/spip.php?page=backend", "https://www.24haubenin.info"),
)


def sources_from_env() -> tuple[NewsSource, ...]:
    raw = os.getenv("RKJO_NEWSROOM_SOURCES", "").strip()
    if not raw:
        return BENIN_SOURCES
    items = json.loads(raw)
    sources = tuple(
        NewsSource(str(i["name"]), str(i["feed_url"]), str(i.get("homepage") or i["feed_url"]))
        for i in items
    )
    for source in sources:
        for url in (source.feed_url, source.homepage):
            if urlparse(url).scheme != "https":
                raise ValueError(f"Newsroom source '{source.name}' must use https.")
    return sources


def is_allowed_url(url: str, sources: tuple[NewsSource, ...]) -> bool:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    host = normalize_host(parsed.hostname)
    return any(host == s.host or host.endswith("." + s.host) for s in sources)
