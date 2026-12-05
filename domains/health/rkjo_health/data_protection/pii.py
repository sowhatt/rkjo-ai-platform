"""PII detection for French / Benin health text.

Doubt rule: patterns are deliberately broad. A false positive blocks or
pseudonymizes a harmless text; a false negative leaks. Findings never carry
the matched value, only its kind and position in the normalized text.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

_INVISIBLE = re.compile("[­᠎​-‏‪-‮⁠-⁤﻿]")

_MONTHS = (
    "janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|"
    "septembre|octobre|novembre|d[ée]cembre"
)
_CAP = r"[A-ZÀ-ÖØ-Ý][a-zà-öø-ÿ'’\-]+"
_SEP = r"[\s.\-]?"

_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("email", re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+")),
    ("iban", re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,4})?\b")),
    (
        "nir",
        re.compile(
            r"(?<!\d)[12][\s.]?\d{2}[\s.]?(?:0[1-9]|1[0-2]|[2-9]\d)[\s.]?"
            r"(?:\d{2}|2[AB])[\s.]?\d{3}[\s.]?\d{3}(?:[\s.]?\d{2})?(?!\d)"
        ),
    ),
    (
        "phone",
        re.compile(
            r"(?<![\d+])(?:"
            r"(?:\+|00)33[\s.\-]?[1-9](?:[\s.\-]?\d{2}){4}"
            r"|(?:\+|00)229[\s.\-]?(?:01[\s.\-]?)?\d{2}(?:[\s.\-]?\d{2}){3}"
            r"|0[1-9](?:[\s.\-]?\d{2}){4}"
            r"|\+\d{1,3}[\s.\-]?\d(?:[\s.\-]?\d){6,12}"
            r")(?!\d)"
        ),
    ),
    (
        "ipv4",
        re.compile(r"(?<![\d.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![\d.])"),
    ),
    (
        "birth_date",
        re.compile(
            r"(?<!\d)(?:\d{1,2}[/.\-]\d{1,2}[/.\-](?:19|20)\d{2}"
            r"|(?:19|20)\d{2}-\d{2}-\d{2}"
            rf"|\d{{1,2}}(?:er)?\s+(?i:{_MONTHS})\s+(?:19|20)\d{{2}})(?!\d)"
        ),
    ),
    (
        "address",
        re.compile(
            r"(?<!\d)\d{1,4}(?:\s?(?i:bis|ter))?[\s,]+"
            r"(?i:rue|avenue|av\.?|boulevard|bd|chemin|impasse|all[ée]e|place|route|"
            r"quai|cours|square|passage)\b[^\n,.;]{0,50}"
        ),
    ),
    (
        "name",
        re.compile(
            rf"(?:\b(?i:docteur|dr\.?|professeur|pr\.?|madame|mme|monsieur|mr|m\.|"
            rf"patient|patiente)|(?i:je m['’]appelle|mon nom est|je me nomme))"
            rf"\s+{_CAP}(?:\s+{_CAP})?"
        ),
    ),
    ("number_sequence", re.compile(rf"(?<!\d)\d(?:{_SEP}\d){{8,}}(?!\d)")),
]
_BIRTH_CUE = re.compile(
    r"\bnee? le\b|\bnee? en\b|naissance|\bddn\b|\bborn\b|\bdob\b"
)
_PRIORITY = {kind: i for i, (kind, _) in enumerate(_PATTERNS)}
_TOKEN = {
    "email": "EMAIL", "iban": "IBAN", "nir": "NIR", "phone": "PHONE",
    "ipv4": "IP", "birth_date": "DATE", "address": "ADDRESS",
    "name": "NAME", "number_sequence": "NUMBER",
}


@dataclass(frozen=True)
class Finding:
    kind: str
    start: int
    end: int


def normalize(text: str) -> str:
    """NFKC (full-width, nbsp) then strip invisible characters."""
    return _INVISIBLE.sub("", unicodedata.normalize("NFKC", text))


def _has_birth_cue(normalized: str, start: int) -> bool:
    window = unicodedata.normalize("NFD", normalized[max(0, start - 30):start].lower())
    window = "".join(c for c in window if not unicodedata.combining(c))
    return _BIRTH_CUE.search(window) is not None


def _scan(normalized: str, lenient_dates: bool = False) -> list[Finding]:
    found = []
    for kind, pattern in _PATTERNS:
        for match in pattern.finditer(normalized):
            if (
                lenient_dates
                and kind == "birth_date"
                and not _has_birth_cue(normalized, match.start())
            ):
                continue
            found.append(Finding(kind, match.start(), match.end()))
    found.sort(key=lambda f: (f.start, -(f.end - f.start), _PRIORITY[f.kind]))
    kept: list[Finding] = []
    for finding in found:
        if kept and finding.start < kept[-1].end:
            continue
        kept.append(finding)
    return kept


def detect(text: str, *, lenient_dates: bool = False) -> list[Finding]:
    """Personal data findings. ``lenient_dates`` is for vetted public text only:
    a full date is then ignored unless a birth cue ("né le", "naissance") precedes it."""
    if not isinstance(text, str):
        raise TypeError("text must be a string")
    return _scan(normalize(text), lenient_dates)


def pseudonymize(text: str, *, lenient_dates: bool = False) -> tuple[str, list[Finding]]:
    """Replace each finding by a stable token (same value, same token)."""
    if not isinstance(text, str):
        raise TypeError("text must be a string")
    normalized = normalize(text)
    findings = _scan(normalized, lenient_dates)
    numbers: dict[tuple[str, str], int] = {}
    counters: dict[str, int] = {}
    out, cursor = [], 0
    for finding in findings:
        value = " ".join(normalized[finding.start:finding.end].lower().split())
        key = (finding.kind, value)
        if key not in numbers:
            counters[finding.kind] = counters.get(finding.kind, 0) + 1
            numbers[key] = counters[finding.kind]
        out.append(normalized[cursor:finding.start])
        out.append(f"<{_TOKEN[finding.kind]}_{numbers[key]}>")
        cursor = finding.end
    out.append(normalized[cursor:])
    return "".join(out), findings
