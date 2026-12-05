"""Emergency numbers by country, loaded from a dated and sourced JSON file.

A number is shown only for an entry that is ``verified`` AND not past its
``review_after`` date: a wrong or stale number in an emergency is worse than
a generic instruction. Updating numbers means editing the JSON file (no code
change); ``RegistryStore`` reloads it when the file changes and keeps the last
good data if an edit is broken. ``RKJO_HEALTH_EMERGENCY_REGISTRY`` points the
default store to another file.
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Mapping

DEFAULT_PATH = Path(__file__).with_name("emergency_numbers.json")
ENV_VAR = "RKJO_HEALTH_EMERGENCY_REGISTRY"
_KEYS = {"code", "verified", "emergency", "suicide_line", "sources",
         "verified_on", "review_after", "note"}


@dataclass(frozen=True)
class CountryEntry:
    code: str
    verified: bool
    emergency: tuple = ()
    suicide_line: str | None = None
    sources: tuple = ()
    verified_on: date | None = None
    review_after: date | None = None
    note: str = ""

    def __post_init__(self):
        if not isinstance(self.code, str) or not (
            len(self.code) == 2 and self.code.isalpha() and self.code.isupper()
        ):
            raise ValueError("code must be two uppercase letters.")
        numbers = (*self.emergency, *([self.suicide_line] if self.suicide_line else []))
        if not self.verified:
            if numbers:
                raise ValueError("An unverified country cannot hold numbers.")
            return
        if not self.emergency:
            raise ValueError("A verified country needs an emergency number.")
        if not all(isinstance(n, str) and n.isdigit() for n in numbers):
            raise ValueError("Numbers must be digit strings.")
        if not self.sources or not all(
            isinstance(u, str) and u.startswith("https://") and len(u) > 12
            for u in self.sources
        ):
            raise ValueError("A verified country needs https sources.")
        if not isinstance(self.verified_on, date) or not isinstance(self.review_after, date):
            raise ValueError("A verified country needs verification and review dates.")
        if self.review_after <= self.verified_on:
            raise ValueError("review_after must be after verified_on.")

    def usable(self, today: date) -> bool:
        return bool(self.verified and self.review_after and today <= self.review_after)


def _date(value):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("Dates must be ISO strings.")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError("Invalid ISO date.") from None


def _parse(document) -> dict[str, CountryEntry]:
    if not isinstance(document, dict) or set(document) != {"countries"} or not isinstance(
        document["countries"], list
    ):
        raise ValueError("Expected {'countries': [...]}.")
    registry: dict[str, CountryEntry] = {}
    for raw in document["countries"]:
        if not isinstance(raw, dict) or not set(raw) <= _KEYS or "code" not in raw:
            raise ValueError("Invalid country entry.")
        entry = CountryEntry(
            code=raw["code"],
            verified=raw.get("verified") is True,
            emergency=tuple(raw.get("emergency") or ()),
            suicide_line=raw.get("suicide_line"),
            sources=tuple(raw.get("sources") or ()),
            verified_on=_date(raw.get("verified_on")),
            review_after=_date(raw.get("review_after")),
            note=raw.get("note") or "",
        )
        if entry.code in registry:
            raise ValueError("Duplicate country.")
        registry[entry.code] = entry
    return registry


def load_registry(path) -> dict[str, CountryEntry]:
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("Cannot read the emergency registry.") from exc
    return _parse(document)


class RegistryStore:
    """Re-reads the file when it changes; keeps the last good data on error."""

    def __init__(self, path):
        self._path = Path(path)
        self._stamp = None
        self._data: dict[str, CountryEntry] = {}
        self._lock = threading.Lock()

    def current(self) -> dict[str, CountryEntry]:
        with self._lock:
            try:
                stamp = self._path.stat().st_mtime_ns
            except OSError:
                return self._data
            if stamp != self._stamp:
                self._stamp = stamp
                try:
                    self._data = load_registry(self._path)
                except ValueError:
                    pass
            return self._data


_stores: dict[str, RegistryStore] = {}
_stores_lock = threading.Lock()


def default_registry() -> dict[str, CountryEntry]:
    path = os.environ.get(ENV_VAR) or str(DEFAULT_PATH)
    with _stores_lock:
        store = _stores.setdefault(path, RegistryStore(path))
    return store.current()


REGISTRY: dict[str, CountryEntry] = load_registry(DEFAULT_PATH)


def lookup(
    country, registry: Mapping[str, CountryEntry] | None = None, today: date | None = None
) -> CountryEntry | None:
    """The entry for a country if it is verified and not expired, else None."""
    if not isinstance(country, str):
        return None
    registry = default_registry() if registry is None else registry
    entry = registry.get(country.strip().upper())
    if entry is None or not entry.usable(today or date.today()):
        return None
    return entry
