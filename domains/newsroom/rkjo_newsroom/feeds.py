"""Fetch RSS/Atom feeds and articles from allow-listed news sites."""

from __future__ import annotations

import hashlib
import re
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from html.parser import HTMLParser
from typing import Callable
from urllib.parse import urljoin, urlparse, urlunparse

from rkjo_newsroom.sources import NewsSource, is_allowed_url

Fetcher = Callable[[str], bytes]

MAX_DOWNLOAD_BYTES = 3_000_000
USER_AGENT = "rkjo-newsroom/1.0 (+news digest; respects robots)"


class SourceNotAllowed(PermissionError):
    """The URL is not on one of the configured news sites."""


def http_fetcher(sources: tuple[NewsSource, ...], *, timeout: float = 15.0) -> Fetcher:
    """GET with manual redirects, each hop re-checked against the allow-list."""
    import httpx

    def fetch(url: str) -> bytes:
        current = url
        with httpx.Client(timeout=timeout, headers={"User-Agent": USER_AGENT}) as client:
            for _ in range(4):
                if not is_allowed_url(current, sources):
                    raise SourceNotAllowed(f"URL not in the newsroom sources: {current}")
                with client.stream("GET", current) as response:
                    if response.is_redirect:
                        current = urljoin(current, response.headers.get("location", ""))
                        continue
                    response.raise_for_status()
                    chunks, size = [], 0
                    for chunk in response.iter_bytes():
                        size += len(chunk)
                        if size > MAX_DOWNLOAD_BYTES:
                            raise ValueError("Response too large.")
                        chunks.append(chunk)
                    return b"".join(chunks)
        raise ValueError("Too many redirects.")

    return fetch


# ----------------------------------------------------------------- parsing
@dataclass(frozen=True, slots=True)
class NewsItem:
    source: str
    title: str
    url: str
    published_at: datetime | None
    summary: str

    @property
    def item_id(self) -> str:
        return hashlib.sha1(canonical_url(self.url).encode()).hexdigest()[:12]

    def to_dict(self) -> dict:
        return {
            "id": self.item_id,
            "source": self.source,
            "title": self.title,
            "url": self.url,
            "published_at": self.published_at.isoformat() if self.published_at else None,
            "summary": self.summary,
        }


class _TextExtractor(HTMLParser):
    SKIP = {"script", "style", "noscript", "nav", "header", "footer", "aside", "form", "figure", "iframe"}
    BLOCK = {"p", "br", "div", "li", "h1", "h2", "h3", "h4", "article", "section", "tr"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip_depth = 0
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip_depth += 1
        elif tag == "title":
            self._in_title = True
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip_depth:
            self.skip_depth -= 1
        elif tag == "title":
            self._in_title = False
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self.skip_depth:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    parser = _TextExtractor()
    parser.feed(html)
    text = "".join(parser.parts)
    lines = [re.sub(r"[ \t ]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def _clean(value: str | None, limit: int) -> str:
    text = html_to_text(unescape(value or "")) if value and "<" in value else unescape(value or "")
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    value = value.strip()
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child_text(node: ET.Element, *names: str) -> str | None:
    for child in node:
        if _local(child.tag) in names and (child.text or "").strip():
            return child.text
    return None


def parse_feed(payload: bytes, *, source: str) -> list[NewsItem]:
    """Parse RSS 2.0 or Atom. Python's expat does not resolve external entities."""
    if b"<!ENTITY" in payload[:4096]:
        raise ValueError("Feeds declaring entities are refused.")
    root = ET.fromstring(payload)
    items: list[NewsItem] = []
    for node in root.iter():
        kind = _local(node.tag)
        if kind not in {"item", "entry"}:
            continue
        title = _clean(_child_text(node, "title"), 300)
        link = _child_text(node, "link") or ""
        if kind == "entry" or not link.strip():
            for child in node:
                if _local(child.tag) == "link" and child.get("href") and child.get("rel", "alternate") == "alternate":
                    link = child.get("href", "")
                    break
        link = link.strip()
        if not title or not link.startswith(("http://", "https://")):
            continue
        published = _parse_date(_child_text(node, "pubDate", "published", "updated", "date"))
        summary = _clean(_child_text(node, "description", "summary", "encoded", "content"), 500)
        items.append(NewsItem(source=source, title=title, url=link, published_at=published, summary=summary))
    return items


# --------------------------------------------------------------- analysis
def canonical_url(url: str) -> str:
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").lower().removeprefix("www.")
    return urlunparse(("https", host, parsed.path.rstrip("/"), "", "", ""))


_STOP = set(
    "le la les un une des du de d l au aux et ou en à a pour par sur dans avec sans ce cette ces qui que quoi "
    "est sont été son sa ses leur leurs il elle ils elles on nous vous plus moins comme après avant contre "
    "entre vers chez lors face bénin benin béninois beninois".split()
)


def _tokens(text: str) -> set[str]:
    folded = unicodedata.normalize("NFKD", text.lower())
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    return {w for w in re.findall(r"[a-z0-9]{3,}", folded) if w not in _STOP}


def _matches(query: str, item: NewsItem) -> bool:
    wanted = _tokens(query)
    return not wanted or bool(wanted & _tokens(f"{item.title} {item.summary}"))


def group_topics(items: list[NewsItem], *, threshold: float = 0.34) -> list[dict]:
    """Greedy clustering of headlines by word overlap, to count independent sources."""
    clusters: list[dict] = []
    for item in items:
        words = _tokens(item.title)
        best, best_score = None, 0.0
        for cluster in clusters:
            union = words | cluster["_words"]
            score = len(words & cluster["_words"]) / len(union) if union else 0.0
            if score > best_score:
                best, best_score = cluster, score
        if best is not None and best_score >= threshold:
            best["item_ids"].append(item.item_id)
            best["sources"].add(item.source)
            best["_words"] |= words
        else:
            clusters.append({"headline": item.title, "item_ids": [item.item_id], "sources": {item.source}, "_words": set(words)})
    topics = [
        {
            "headline": c["headline"],
            "item_ids": c["item_ids"],
            "sources": sorted(c["sources"]),
            "source_count": len(c["sources"]),
            "needs_verification": len(c["sources"]) < 2,
        }
        for c in clusters
    ]
    topics.sort(key=lambda t: (-t["source_count"], -len(t["item_ids"])))
    return topics


class NewsCollector:
    def __init__(self, sources: tuple[NewsSource, ...], fetcher: Fetcher | None = None, *, clock=None) -> None:
        self.sources = sources
        self.fetcher = fetcher or http_fetcher(sources)
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def collect(self, *, hours: int = 24, query: str = "", limit: int = 40) -> dict:
        since = self.clock() - timedelta(hours=max(1, min(hours, 168)))
        seen_urls: set[str] = set()
        seen_titles: set[str] = set()
        items: list[NewsItem] = []
        errors: list[dict] = []
        for source in self.sources:
            try:
                parsed = parse_feed(self.fetcher(source.feed_url), source=source.name)
            except Exception as exc:  # one broken site must not stop the digest
                errors.append({"source": source.name, "error": f"{type(exc).__name__}: {exc}"[:200]})
                continue
            for item in parsed:
                if item.published_at is not None and item.published_at < since:
                    continue
                if not is_allowed_url(item.url, self.sources) or not _matches(query, item):
                    continue
                # Same headline twice in one feed is a duplicate; across media it is
                # a confirmation, kept so group_topics can count the sources.
                key_url = canonical_url(item.url)
                key_title = source.name + "|" + " ".join(sorted(_tokens(item.title)))
                if key_url in seen_urls or key_title in seen_titles:
                    continue
                seen_urls.add(key_url)
                seen_titles.add(key_title)
                items.append(item)
        epoch = datetime.min.replace(tzinfo=timezone.utc)
        items.sort(key=lambda i: i.published_at or epoch, reverse=True)
        items = items[: max(1, min(limit, 100))]
        return {
            "since": since.isoformat(timespec="minutes"),
            "items": [i.to_dict() for i in items],
            "topics": group_topics(items),
            "errors": errors,
        }

    def read_article(self, url: str, *, max_chars: int = 6000) -> dict:
        if not is_allowed_url(url, self.sources):
            raise SourceNotAllowed("Only articles from the configured news sources can be read.")
        html = self.fetcher(url).decode("utf-8", errors="replace")
        parser = _TextExtractor()
        parser.feed(html)
        text = html_to_text(html)
        return {
            "url": url,
            "title": re.sub(r"\s+", " ", parser.title).strip(),
            "text": text[:max_chars],
            "truncated": len(text) > max_chars,
        }
