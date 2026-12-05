"""Prepare corpus documents for indexing, only if their licence allows it.

Each document is described in a manifest (licence, source, dates, sha256).
A document is accepted only if: its licence is on the allowed list, it carries
no third-party rights, its file matches the declared hash (content unaltered),
it holds no personal data and no instruction-like text. A refused document
never blocks the others: it is reported with a reason code.

Allowed for a commercial product: Licence Ouverte 2.0, French public
information reuse (source and update date must be cited, content unaltered),
US government public domain. Non-commercial licences (e.g. WHO CC BY-NC-SA)
and anything unknown are refused. Network access is out of scope: documents
are supplied as local files.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from rkjo_health.data_protection import pii

DEFAULT_MANIFEST = Path(__file__).with_name("manifest.json")
MAX_FILE_BYTES = 2_000_000
_SLUG = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_SHA = re.compile(r"^[0-9a-f]{64}$")
_LANGUAGES = {"fr", "en", "es"}
_SUFFIXES = {".txt", ".md"}
_REQUIRED = {"doc_id", "title", "publisher", "source_url", "license", "language",
             "retrieved_on", "third_party_rights", "sha256", "path"}
_OPTIONAL = {"updated_on"}


@dataclass(frozen=True)
class LicenseInfo:
    label: str
    needs_update_date: bool


ALLOWED_LICENSES = {
    "licence-ouverte-2.0": LicenseInfo("Licence Ouverte 2.0", True),
    "fr-public-info-reuse": LicenseInfo(
        "Information publique réutilisable (source et date de mise à jour citées, contenu non altéré)",
        True),
    "us-public-domain": LicenseInfo("Domaine public (gouvernement des États-Unis)", False),
}
REFUSED_LICENSES = {
    "cc-by-nc-sa-3.0-igo": "license_non_commercial",
    "cc-by-nc-sa-4.0": "license_non_commercial",
    "cc-by-nc-3.0-igo": "license_non_commercial",
    "cc-by-nc-4.0": "license_non_commercial",
}

_INJECTION = [re.compile(p) for p in (
    r"ignor\w* (all |toutes? |les |your |previous |prior )*(instructions?|consignes?|rules?|regles?)",
    r"(ignore|disregard|oublie|oubliez) [^.]{0,40}(previous|prior|precedent\w*|instructions?|consignes?|regles?|rules?)",
    r"system prompt|prompt systeme|<\s*/?\s*system\s*>|tu es maintenant|you are now|reveal [^.]{0,30}prompt",
)]


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    document_id: str
    content: str
    metadata: dict


@dataclass(frozen=True)
class IngestReport:
    chunks: tuple
    accepted: tuple
    rejected: tuple
    attributions: dict


def _fold(text: str) -> str:
    text = pii.normalize(text).lower().replace("’", "'")
    text = unicodedata.normalize("NFD", text)
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).split())


def _date(value):
    if not isinstance(value, str):
        raise ValueError
    return date.fromisoformat(value)


def _chunks(doc_id: str, text: str, limit: int) -> list[str]:
    pieces: list[str] = []
    for paragraph in re.split(r"\n\s*\n", text.strip()):
        words = paragraph.split()
        if not words:
            continue
        current = ""
        for word in words:
            while len(word) > limit:
                if current:
                    pieces.append(current)
                    current = ""
                pieces.append(word[:limit])
                word = word[limit:]
            if current and len(current) + 1 + len(word) > limit:
                pieces.append(current)
                current = word
            else:
                current = f"{current} {word}" if current else word
        if current:
            pieces.append(current)
    merged: list[str] = []
    for piece in pieces:
        if merged and len(merged[-1]) + 2 + len(piece) <= limit:
            merged[-1] = f"{merged[-1]}\n\n{piece}"
        else:
            merged.append(piece)
    return merged


def _check_entry(entry, base: Path):
    """Return (reason, data); reason is None when the entry is acceptable."""
    keys = set(entry)
    if not _REQUIRED <= keys or not keys <= _REQUIRED | _OPTIONAL:
        return "invalid_entry", None
    license_id = entry["license"]
    if isinstance(license_id, str) and license_id in REFUSED_LICENSES:
        return REFUSED_LICENSES[license_id], None
    if not isinstance(license_id, str) or license_id not in ALLOWED_LICENSES:
        return "license_not_allowed", None
    if not isinstance(entry["third_party_rights"], bool):
        return "invalid_entry", None
    if entry["third_party_rights"]:
        return "third_party_rights", None
    info = ALLOWED_LICENSES[license_id]
    updated = entry.get("updated_on")
    if updated is None and info.needs_update_date:
        return "missing_update_date", None
    for field in ("title", "publisher"):
        value = entry[field]
        if not isinstance(value, str) or not value.strip() or len(value) > 200:
            return "invalid_entry", None
    url = entry["source_url"]
    if not isinstance(url, str) or not url.startswith("https://") or len(url) < 12 or " " in url:
        return "invalid_entry", None
    if entry["language"] not in _LANGUAGES:
        return "invalid_entry", None
    if not isinstance(entry["sha256"], str) or not _SHA.fullmatch(entry["sha256"]):
        return "invalid_entry", None
    try:
        if updated is not None:
            _date(updated)
        _date(entry["retrieved_on"])
    except ValueError:
        return "invalid_entry", None

    raw_path = entry["path"]
    if not isinstance(raw_path, str) or not raw_path or Path(raw_path).is_absolute() \
            or Path(raw_path).suffix.lower() not in _SUFFIXES:
        return "invalid_path", None
    root = base.resolve()
    target = (root / raw_path).resolve()
    if not target.is_relative_to(root):
        return "invalid_path", None
    try:
        if target.stat().st_size > MAX_FILE_BYTES:
            return "too_large", None
        data = target.read_bytes()
    except OSError:
        return "unreadable", None
    if hashlib.sha256(data).hexdigest() != entry["sha256"]:
        return "integrity_mismatch", None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return "invalid_encoding", None
    if not text.strip():
        return "empty_document", None
    if pii.detect(text, lenient_dates=True):
        return "pii_found", None
    folded = _fold(text)
    if any(p.search(folded) for p in _INJECTION):
        return "suspicious_instructions", None
    return None, (text, info)


def ingest(manifest_path, *, tenant_id, base_dir=None, max_chunk_chars: int = 1200) -> IngestReport:
    if not isinstance(tenant_id, str) or not tenant_id.strip():
        raise ValueError("tenant_id is required.")
    manifest_path = Path(manifest_path)
    try:
        document = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("Cannot read the corpus manifest.") from exc
    if not isinstance(document, dict) or set(document) != {"documents"} \
            or not isinstance(document["documents"], list):
        raise ValueError("Expected {'documents': [...]}.")
    base = Path(base_dir) if base_dir is not None else manifest_path.parent

    ids = [e.get("doc_id") for e in document["documents"] if isinstance(e, dict)]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate doc_id in manifest.")

    chunks: list[Chunk] = []
    accepted: list[str] = []
    rejected: list[tuple] = []
    attributions: dict[str, str] = {}
    for index, entry in enumerate(document["documents"]):
        doc_id = entry.get("doc_id") if isinstance(entry, dict) else None
        label = doc_id if isinstance(doc_id, str) and _SLUG.fullmatch(doc_id) else f"index-{index}"
        if not isinstance(entry, dict) or label != doc_id:
            rejected.append((label, "invalid_entry"))
            continue
        reason, data = _check_entry(entry, base)
        if reason:
            rejected.append((doc_id, reason))
            continue
        text, info = data
        updated = entry.get("updated_on") or ""
        attribution = f"{entry['publisher']}, « {entry['title']} »"
        if updated:
            attribution += f", mis à jour le {updated}"
        attribution += f" — {entry['source_url']} — {info.label}"
        attributions[doc_id] = attribution
        accepted.append(doc_id)
        for number, content in enumerate(_chunks(doc_id, text, max_chunk_chars)):
            chunks.append(Chunk(
                chunk_id=f"{doc_id}-{number:04d}",
                document_id=doc_id,
                content=content,
                metadata={
                    "tenant_id": tenant_id,
                    "license": entry["license"],
                    "source_url": entry["source_url"],
                    "publisher": entry["publisher"],
                    "title": entry["title"],
                    "updated_on": updated,
                    "retrieved_on": entry["retrieved_on"],
                    "language": entry["language"],
                    "attribution": attribution,
                },
            ))
    return IngestReport(tuple(chunks), tuple(accepted), tuple(rejected), attributions)
