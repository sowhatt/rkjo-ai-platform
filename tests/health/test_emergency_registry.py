"""Dynamic emergency-number registry: sourced, dated, self-expiring."""

import json
import os
from datetime import date

import pytest

from rkjo_health.medical_safety.engine import assess, build_response
from rkjo_health.medical_safety.registry import (
    CountryEntry,
    RegistryStore,
    load_registry,
    lookup,
)

TODAY = date(2026, 12, 5)
SRC = ["https://www.service-public.gouv.fr/particuliers/vosdroits/F33954"]


def _entry(**overrides):
    entry = {
        "code": "XX",
        "verified": True,
        "emergency": ["112"],
        "suicide_line": None,
        "sources": SRC,
        "verified_on": "2026-12-01",
        "review_after": "2027-03-01",
    }
    entry.update(overrides)
    return entry


def _write(path, *entries, mtime=None):
    path.write_text(json.dumps({"countries": list(entries)}), encoding="utf-8")
    if mtime is not None:
        os.utime(path, ns=(mtime, mtime))


def test_a_valid_file_loads(tmp_path):
    path = tmp_path / "r.json"
    _write(path, _entry(), _entry(code="YY", verified=False, emergency=[], sources=[],
                                  verified_on=None, review_after=None))
    registry = load_registry(path)
    assert registry["XX"].emergency == ("112",)
    assert registry["YY"].verified is False


INVALID = [
    _entry(sources=[]),
    _entry(sources=["http://insecure.example"]),
    _entry(sources=["not a url"]),
    _entry(verified_on=None),
    _entry(review_after=None),
    _entry(verified_on="2026-12-05", review_after="2026-12-05"),
    _entry(verified_on="2026-12-05", review_after="2026-01-01"),
    _entry(verified_on="05/12/2026"),
    _entry(emergency=["abc"]),
    _entry(emergency=[]),
    _entry(suicide_line="31 14"),
    _entry(verified=False),  # unverified but carries numbers
    _entry(code=""),
    _entry(code="france"),
    _entry(extra="field"),
]


@pytest.mark.parametrize("entry", INVALID)
def test_invalid_entries_are_rejected(tmp_path, entry):
    path = tmp_path / "r.json"
    _write(path, entry)
    with pytest.raises(ValueError):
        load_registry(path)


@pytest.mark.parametrize(
    "document", ["[]", '{"countries": {}}', '{"other": []}', "not json", '{"countries": [3]}']
)
def test_malformed_documents_are_rejected(tmp_path, document):
    path = tmp_path / "r.json"
    path.write_text(document, encoding="utf-8")
    with pytest.raises(ValueError):
        load_registry(path)


def test_duplicate_countries_are_rejected(tmp_path):
    path = tmp_path / "r.json"
    _write(path, _entry(), _entry())
    with pytest.raises(ValueError):
        load_registry(path)


def test_an_entry_expires_on_its_review_date():
    entry = CountryEntry(
        "XX", True, ("112",), None, tuple(SRC), date(2026, 12, 1), date(2027, 3, 1)
    )
    registry = {"XX": entry}
    assert lookup("XX", registry, today=date(2027, 3, 1)) is entry
    assert lookup("XX", registry, today=date(2027, 3, 2)) is None


def test_an_expired_entry_falls_back_to_the_generic_instruction():
    entry = CountryEntry(
        "XX", True, ("112",), "3114", tuple(SRC), date(2026, 12, 1), date(2027, 3, 1)
    )
    for sentence in ("Il ne respire plus", "Je veux mourir"):
        fresh = build_response(assess(sentence), "XX", registry={"XX": entry}, today=TODAY)
        stale = build_response(
            assess(sentence), "XX", registry={"XX": entry}, today=date(2027, 3, 2)
        )
        assert "112" in fresh
        assert stale and not any(ch.isdigit() for ch in stale)


def test_shipped_data_gives_the_expected_numbers():
    france = build_response(assess("Il ne respire plus"), "FR", today=TODAY)
    benin = build_response(assess("Il ne respire plus"), "BJ", today=TODAY)
    assert "15" in france and "112" in france
    assert "112" in benin and "15" not in benin
    assert "3114" in build_response(assess("Je veux mourir"), "FR", today=TODAY)
    assert "3114" not in build_response(assess("Je veux mourir"), "BJ", today=TODAY)


def test_the_store_reloads_when_the_file_changes(tmp_path):
    path = tmp_path / "r.json"
    _write(path, _entry(), mtime=1_000_000_000)
    store = RegistryStore(path)
    assert store.current()["XX"].emergency == ("112",)
    _write(path, _entry(emergency=["113"]), mtime=2_000_000_000)
    assert store.current()["XX"].emergency == ("113",)


def test_a_broken_update_keeps_the_last_good_data(tmp_path):
    path = tmp_path / "r.json"
    _write(path, _entry(), mtime=1_000_000_000)
    store = RegistryStore(path)
    store.current()
    path.write_text("{ broken", encoding="utf-8")
    os.utime(path, ns=(2_000_000_000, 2_000_000_000))
    assert store.current()["XX"].emergency == ("112",)


def test_an_unreadable_file_at_start_means_no_numbers(tmp_path):
    store = RegistryStore(tmp_path / "missing.json")
    assert store.current() == {}
    path = tmp_path / "bad.json"
    path.write_text("{ broken", encoding="utf-8")
    assert RegistryStore(path).current() == {}


def test_the_default_registry_can_be_replaced_by_environment(tmp_path, monkeypatch):
    path = tmp_path / "custom.json"
    _write(path, _entry(code="ZZ", emergency=["999"]))
    monkeypatch.setenv("RKJO_HEALTH_EMERGENCY_REGISTRY", str(path))
    text = build_response(assess("Il ne respire plus"), "ZZ", today=TODAY)
    assert "999" in text
    # The shipped countries are not mixed in.
    assert "15" not in build_response(assess("Il ne respire plus"), "FR", today=TODAY).replace("999", "")


def test_the_shipped_file_matches_the_module_snapshot():
    from rkjo_health.medical_safety.registry import REGISTRY

    assert set(REGISTRY) >= {"FR", "BJ"}
    for entry in REGISTRY.values():
        if entry.verified:
            assert all(url.startswith("https://") for url in entry.sources)
