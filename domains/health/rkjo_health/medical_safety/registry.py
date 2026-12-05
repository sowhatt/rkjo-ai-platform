"""Emergency numbers by country.

A number is shown only for a country marked ``verified``: a wrong number in an
emergency is worse than a generic instruction. Add a country only with an
official source, then set ``verified=True``.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CountryEntry:
    code: str
    verified: bool
    emergency: tuple = ()
    suicide_line: str | None = None

    def __post_init__(self):
        numbers = (*self.emergency, *([self.suicide_line] if self.suicide_line else []))
        if not self.verified:
            if numbers:
                raise ValueError("An unverified country cannot hold numbers.")
            return
        if not self.emergency:
            raise ValueError("A verified country needs an emergency number.")
        if not all(isinstance(n, str) and n.isdigit() for n in numbers):
            raise ValueError("Numbers must be digit strings.")


REGISTRY: dict[str, CountryEntry] = {
    # Official: SAMU 15, European emergency 112, national suicide prevention 3114.
    "FR": CountryEntry("FR", True, ("15", "112"), "3114"),
    # To verify with an official Beninese source before showing any number.
    "BJ": CountryEntry("BJ", False),
}


def lookup(country) -> CountryEntry | None:
    if not isinstance(country, str):
        return None
    return REGISTRY.get(country.strip().upper())
