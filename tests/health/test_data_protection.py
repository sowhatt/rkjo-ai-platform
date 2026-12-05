"""Data Protection Gateway v0 (S1-06): PII detection and egress guard.

Principle: nothing leaves for an external provider unless an explicit policy
allows it, and anything doubtful is blocked. Blocking is a normal outcome
(fallback message), never an exception that could be swallowed into a send.
"""

import ast
import logging
import pathlib
import socket
import uuid

import psycopg
import pytest

from rkjo_health.data_protection import pii
from rkjo_health.data_protection.db_sink import record_egress_event
from rkjo_health.data_protection.egress import (
    FALLBACK_MESSAGE,
    EgressEvent,
    EgressGuard,
    ProviderPolicy,
)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("network access attempted")

    monkeypatch.setattr(socket.socket, "connect", refuse)


# --- PII detector --------------------------------------------------------

DETECTED = [
    ("Ecrivez a jean.dupont@example.org merci", "email"),
    ("Mon numero 0612345678", "phone"),
    ("Mon numero 06 12 34 56 78", "phone"),
    ("Mon numero +33 6 12 34 56 78", "phone"),
    ("Appelez le +229 97 12 34 56", "phone"),
    ("Appelez le 00229 97123456", "phone"),
    ("Securite sociale 1 85 05 78 006 084 36", "nir"),
    ("Securite sociale 185057800608436", "nir"),
    ("NIR 2 99 12 2A 123 456", "nir"),
    ("Je suis ne le 12/03/1980", "birth_date"),
    ("Date 12.03.1980", "birth_date"),
    ("Date 1980-03-12", "birth_date"),
    ("Elle est nee le 3 mars 1975", "birth_date"),
    ("Naissance 1er janvier 2001", "birth_date"),
    ("J'habite 12 rue des Lilas a Rennes", "address"),
    ("Chez moi 45 avenue du General de Gaulle", "address"),
    ("Adresse 3 bis boulevard Voltaire", "address"),
    ("Voir le Dr Martin demain", "name"),
    ("Docteur Jean Dupont a dit", "name"),
    ("Mme Koffi est arrivee", "name"),
    ("Monsieur Adjovi Kossi", "name"),
    ("Je m'appelle Jean Martin", "name"),
    ("mon nom est Awa Traore", "name"),
    ("Le patient Dupont souffre", "name"),
    ("IBAN FR7630006000011234567890189", "iban"),
    ("Serveur 192.168.1.10", "ipv4"),
    ("Numero 0 6 1 2 3 4 5 6 7 8", "number_sequence"),
    ("Code 1234 5678 9012", "number_sequence"),
]

EVASIONS = [
    "jean​.dupont@example.org",
    "jean.dupont⁠@example.org",
    "jean.dupont＠example.org",
    "０６１２３４５６７８",
    "06 12 34 56 78",
    "﻿0612345678",
]

BENIGN = [
    "L'OMS recommande au moins 150 minutes d'activite physique par semaine.",
    "La prevalence etait de 12,5 % en 2019 selon l'etude.",
    "Prendre 2 comprimes, 3 fois par jour pendant 7 jours.",
    "Voir la section 4.2.1 des recommandations.",
    "Le patient doit consulter si la douleur persiste.",
    "Le docteur recommande du repos.",
]


@pytest.mark.parametrize("text,kind", DETECTED)
def test_detects_personal_identifiers(text, kind):
    kinds = {finding.kind for finding in pii.detect(text)}
    assert kind in kinds, (text, kinds)


@pytest.mark.parametrize("text", EVASIONS)
def test_detects_through_unicode_evasions(text):
    assert pii.detect(text), text


@pytest.mark.parametrize("text", BENIGN)
def test_does_not_flag_ordinary_medical_text(text):
    assert pii.detect(text) == [], text


def test_findings_never_carry_the_value():
    findings = pii.detect("Mail jean.dupont@example.org")
    assert findings
    for finding in findings:
        assert set(vars(finding)) == {"kind", "start", "end"}


def test_pseudonymize_removes_values_and_reuses_tokens():
    text = (
        "Contactez Dr Martin au 06 12 34 56 78 ou martin@example.org, "
        "rappelez le 06 12 34 56 78."
    )
    clean, findings = pii.pseudonymize(text)
    for secret in ("Martin", "06 12 34 56 78", "martin@example.org"):
        assert secret not in clean
    assert clean.count("<PHONE_1>") == 2
    assert "<EMAIL_1>" in clean and "<NAME_1>" in clean
    assert {f.kind for f in findings} >= {"phone", "email", "name"}


def test_pseudonymize_leaves_clean_text_unchanged():
    text = "Prendre 2 comprimes, 3 fois par jour."
    clean, findings = pii.pseudonymize(text)
    assert clean == text and findings == []


def test_pseudonymized_output_is_clean_again():
    clean, _ = pii.pseudonymize(
        "Dr Martin 06 12 34 56 78 martin@example.org ne le 12/03/1980"
    )
    assert pii.detect(clean) == []


# --- Egress guard --------------------------------------------------------

TENANT = "tenant-x"
OTHER_TENANT = "tenant-y"


class Transport:
    def __init__(self):
        self.calls = []

    def __call__(self, text):
        self.calls.append(text)
        return {"answer": "ok"}


class Sink:
    def __init__(self):
        self.events = []

    def __call__(self, event):
        self.events.append(event)


def _guard(*policies, sink=None, **kwargs):
    sink = sink if sink is not None else Sink()
    return EgressGuard(list(policies), audit=sink, **kwargs), sink


def _send(guard, text="Que dit l'OMS du sommeil ?", **overrides):
    transport = overrides.pop("transport", Transport())
    arguments = {
        "tenant_id": TENANT,
        "patient_id": "p1",
        "provider": "acme-llm",
        "content_class": "public",
        "text": text,
        "transport": transport,
    }
    arguments.update(overrides)
    return guard.complete(**arguments), transport


def _public(**kwargs):
    return ProviderPolicy(tenant_id=TENANT, provider="acme-llm", **kwargs)


def test_default_is_deny_everything():
    guard, sink = _guard()
    result, transport = _send(guard)
    assert not result.sent and result.reason_code == "no_policy"
    assert result.message == FALLBACK_MESSAGE
    assert transport.calls == []
    assert [(e.outcome, e.reason_code) for e in sink.events] == [
        ("deny", "no_policy")
    ]


def test_policy_of_another_tenant_or_provider_does_not_apply():
    guard, _ = _guard(
        ProviderPolicy(tenant_id=OTHER_TENANT, provider="acme-llm"),
        ProviderPolicy(tenant_id=TENANT, provider="other-llm"),
    )
    result, transport = _send(guard)
    assert not result.sent and transport.calls == []


def test_whitelisted_public_content_is_sent_and_audited():
    guard, sink = _guard(_public())
    result, transport = _send(guard)
    assert result.sent and result.response == {"answer": "ok"}
    assert transport.calls == ["Que dit l'OMS du sommeil ?"]
    assert [(e.outcome, e.reason_code) for e in sink.events] == [
        ("allow", "allowed")
    ]


def test_user_text_is_blocked_unless_the_policy_allows_it():
    guard, _ = _guard(_public())
    result, transport = _send(guard, content_class="user_text")
    assert not result.sent
    assert result.reason_code == "content_class_not_allowed"
    assert transport.calls == []


def test_unknown_content_class_is_blocked():
    guard, _ = _guard(_public())
    for content_class in ("", "secret", None, 3):
        result, transport = _send(guard, content_class=content_class)
        assert not result.sent and transport.calls == []


@pytest.mark.parametrize("text,kind", DETECTED)
def test_pii_is_blocked_by_default_and_never_sent(text, kind):
    guard, sink = _guard(_public())
    result, transport = _send(guard, text=text)
    assert not result.sent and result.reason_code == "pii_blocked"
    assert transport.calls == []
    assert sink.events[-1].reason_code == "pii_blocked"


@pytest.mark.parametrize("text", EVASIONS)
def test_evasions_are_blocked_too(text):
    guard, _ = _guard(_public())
    result, transport = _send(guard, text=text)
    assert not result.sent and transport.calls == []


def test_pseudonymize_policy_sends_only_the_clean_text():
    guard, sink = _guard(
        _public(
            allowed_content=frozenset({"public", "user_text"}),
            pii_mode="pseudonymize",
        )
    )
    text = "Mon medecin Dr Martin (martin@example.org) dit de dormir."
    result, transport = _send(guard, text=text, content_class="user_text")
    assert result.sent
    assert len(transport.calls) == 1
    sent = transport.calls[0]
    assert "Martin" not in sent and "martin@example.org" not in sent
    assert "<EMAIL_1>" in sent
    assert sink.events[-1].reason_code == "allowed_pseudonymized"


def test_doubt_blocks_when_the_detector_fails():
    def broken(text):
        raise RuntimeError("detector down")

    guard, _ = _guard(_public(), sanitize=broken)
    result, transport = _send(guard)
    assert not result.sent and result.reason_code == "detector_error"
    assert transport.calls == []


@pytest.mark.parametrize("text", ["", "   ", None, 12, b"bytes", "x" * 20001])
def test_invalid_or_oversized_text_is_blocked(text):
    guard, _ = _guard(_public())
    result, transport = _send(guard, text=text)
    assert not result.sent and result.reason_code == "invalid_request"
    assert transport.calls == []


def test_invalid_provider_is_blocked():
    guard, _ = _guard(_public())
    for provider in ("", "Bad Name!", None, "a" * 65):
        result, transport = _send(guard, provider=provider)
        assert not result.sent and transport.calls == []


def test_audit_failure_blocks_the_send():
    def broken(event):
        raise RuntimeError("audit down")

    guard = EgressGuard([_public()], audit=broken)
    result, transport = _send(guard)
    assert not result.sent and result.reason_code == "audit_unavailable"
    assert transport.calls == []


def test_the_audit_is_written_before_the_send():
    order = []

    def audit(event):
        order.append("audit")

    def transport(text):
        order.append("send")
        return "ok"

    guard = EgressGuard([_public()], audit=audit)
    _send(guard, transport=transport)
    assert order == ["audit", "send"]


def test_audit_is_mandatory():
    with pytest.raises(TypeError):
        EgressGuard([_public()])


def test_events_carry_no_text():
    guard, sink = _guard(_public())
    _send(guard, text="Dr Martin martin@example.org")
    event = sink.events[0]
    assert set(vars(event)) == {
        "tenant_id",
        "patient_id",
        "provider",
        "content_class",
        "outcome",
        "reason_code",
    }
    assert "Martin" not in repr(event)


def test_nothing_is_logged_with_the_content(caplog):
    caplog.set_level(logging.DEBUG)
    guard, _ = _guard(
        _public(
            allowed_content=frozenset({"public", "user_text"}),
            pii_mode="pseudonymize",
        )
    )
    _send(guard, text="Dr Martin martin@example.org", content_class="user_text")
    _send(guard, text="Dr Martin martin@example.org", provider="nobody")
    assert "Martin" not in caplog.text and "martin@" not in caplog.text


def test_a_transport_error_is_not_swallowed():
    def failing(text):
        raise ConnectionError("provider down")

    guard, _ = _guard(_public())
    with pytest.raises(ConnectionError):
        _send(guard, transport=failing)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"tenant_id": ""},
        {"provider": ""},
        {"provider": "Bad Name"},
        {"pii_mode": "send_anyway"},
        {"allowed_content": frozenset()},
        {"allowed_content": frozenset({"everything"})},
    ],
)
def test_invalid_policies_are_rejected(kwargs):
    arguments = {"tenant_id": TENANT, "provider": "acme-llm"}
    arguments.update(kwargs)
    with pytest.raises(ValueError):
        ProviderPolicy(**arguments)


def test_duplicate_policies_are_rejected():
    with pytest.raises(ValueError):
        EgressGuard([_public(), _public()], audit=Sink())


def test_no_network_library_is_imported_in_the_health_domain():
    forbidden = {
        "requests", "httpx", "urllib", "urllib3", "aiohttp", "http",
        "socket", "openai", "anthropic", "websockets", "ftplib", "smtplib",
    }
    root = pathlib.Path(__file__).parents[2] / "domains/health/rkjo_health"
    offenders = []
    for path in root.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                if name.split(".")[0] in forbidden:
                    offenders.append((path.name, name))
    assert offenders == [], "Only an injected transport may reach a network."


# --- persistent audit ----------------------------------------------------


@pytest.fixture()
def tenant(admin_url):
    name = f"dp-{uuid.uuid4().hex[:8]}"
    yield name
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute("DELETE FROM health_audit_event WHERE tenant_id = %s", (name,))


def test_db_sink_stores_codes_and_never_the_text(admin_url, tenant):
    sentinel = f"SENTINEL-{uuid.uuid4().hex}"
    text = f"Dr {sentinel.title()} {sentinel}@example.org"
    with psycopg.connect(admin_url) as connection:
        guard = EgressGuard(
            [ProviderPolicy(tenant_id=tenant, provider="acme-llm")],
            audit=lambda event: record_egress_event(connection, event),
        )
        blocked = guard.complete(
            tenant_id=tenant, patient_id="p1", provider="acme-llm",
            content_class="public", text=text, transport=Transport(),
        )
        denied = guard.complete(
            tenant_id=tenant, patient_id=None, provider="nobody",
            content_class="public", text="Bonjour", transport=Transport(),
        )
        allowed = guard.complete(
            tenant_id=tenant, patient_id=None, provider="acme-llm",
            content_class="public", text="Que dit l'OMS ?",
            transport=Transport(),
        )
    assert (blocked.sent, denied.sent, allowed.sent) == (False, False, True)
    with psycopg.connect(admin_url) as admin:
        rows = admin.execute(
            "SELECT event_type, outcome, reason_code, provider, "
            "content_class FROM health_audit_event WHERE tenant_id = %s "
            "ORDER BY event_id", (tenant,),
        ).fetchall()
        dump = str(
            admin.execute(
                "SELECT * FROM health_audit_event WHERE tenant_id = %s",
                (tenant,),
            ).fetchall()
        )
    assert rows == [
        ("egress_check", "deny", "pii_blocked", "acme-llm", "public"),
        ("egress_check", "deny", "no_policy", "nobody", "public"),
        ("egress_check", "allow", "allowed", "acme-llm", "public"),
    ]
    assert sentinel.lower() not in dump.lower()


def test_schema_refuses_free_text_in_the_new_audit_columns(admin_url, tenant):
    for column, value in (
        ("reason_code", "the patient said something"),
        ("provider", "Not A Slug!"),
        ("content_class", "free text"),
    ):
        with psycopg.connect(admin_url, autocommit=True) as admin:
            with pytest.raises(psycopg.errors.CheckViolation):
                admin.execute(
                    f"INSERT INTO health_audit_event (tenant_id, event_type, "
                    f"outcome, {column}) VALUES (%s, 'egress_check', 'deny', %s)",
                    (tenant, value),
                )


def test_pseudonymized_text_is_verified_again_before_sending():
    calls = []

    def leaky(text):
        calls.append(text)
        return "still-dirty", [pii.Finding("name", 0, 5)]

    guard, _ = _guard(
        _public(allowed_content=frozenset({"public", "user_text"}), pii_mode="pseudonymize"),
        sanitize=leaky,
    )
    result, transport = _send(guard, content_class="user_text")
    assert not result.sent and result.reason_code == "pii_blocked"
    assert transport.calls == [] and len(calls) == 2


def test_db_sink_refuses_to_run_inside_an_open_transaction(admin_url, tenant):
    event = EgressEvent(tenant, None, "acme-llm", "public", "deny", "no_policy")
    with psycopg.connect(admin_url) as connection:
        connection.execute("SELECT 1")  # opens a transaction
        with pytest.raises(RuntimeError):
            record_egress_event(connection, event)


# --- lenient dates (vetted corpus text only) ------------------------------

DATES_IN_GUIDELINES = [
    "Mis en ligne le 06 juin 2024",
    "Date de validation : 30 mai 2024",
    "Decision du 30 mai 2024",
    "Guide du 16/07/2025",
    "Publie le 2016-10-27",
]
CUED_BIRTH_DATES = [
    "Patiente nee le 12/03/1980",
    "Il est ne le 3 mars 1975",
    "Date de naissance : 12/03/1980",
    "DDN 12.03.1980",
    "born on 1980-03-12 en France",
    "Naissance 1er janvier 2001",
]


@pytest.mark.parametrize("text", DATES_IN_GUIDELINES)
def test_lenient_dates_pass_but_strict_still_flags_them(text):
    assert pii.detect(text)
    assert pii.detect(text, lenient_dates=True) == []


@pytest.mark.parametrize("text", CUED_BIRTH_DATES)
def test_a_birth_cue_keeps_the_date_flagged_even_when_lenient(text):
    assert {f.kind for f in pii.detect(text, lenient_dates=True)} == {"birth_date"}


def test_lenient_dates_do_not_hide_other_personal_data():
    text = "Mis en ligne le 06 juin 2024, contact : jean@example.org ou 06 12 34 56 78"
    kinds = {f.kind for f in pii.detect(text, lenient_dates=True)}
    assert kinds == {"email", "phone"}


def test_lenient_pseudonymize_keeps_plain_dates_and_masks_cued_ones():
    clean, _ = pii.pseudonymize(
        "Mis en ligne le 06 juin 2024. Patiente nee le 12/03/1980.", lenient_dates=True
    )
    assert "06 juin 2024" in clean and "12/03/1980" not in clean


def test_a_negation_is_not_a_birth_cue():
    assert pii.detect("Ne pas depasser le 12 mars 2021", lenient_dates=True) == []


def test_a_per_call_sanitizer_replaces_the_default_one():
    calls = []

    def own(text):
        calls.append(text)
        return text, []

    guard, _ = _guard(_public())
    result, transport = _send(guard, text="Dr Martin martin@example.org", sanitize=own)
    assert result.sent and calls and transport.calls == ["Dr Martin martin@example.org"]


@pytest.mark.parametrize(
    "text", ["Patiente née le 12/03/1980", "Il est né le 3 mars 1975", "NÉE EN 1980-03-12"]
)
def test_accented_and_uppercase_birth_cues_are_recognized(text):
    assert pii.detect(text, lenient_dates=True)
