"""Transversal audit (S1-09): safety alerts and one outcome per request.

Rows hold codes only. Writing the audit never blocks an emergency answer.
"""

import uuid

import psycopg
import pytest

from rkjo_health.audit.events import EVENT_TYPES, AuditEvent, make_db_audit, record_event
from rkjo_health.data_protection.egress import EgressGuard, ProviderPolicy
from rkjo_health.pipeline import HealthAnswerPipeline
from rkjo_health.rls import apply_migrations, scoped_transaction
from rkjo_kernel.rag.semantic_search import SemanticSearchResponse, SemanticSearchResult


@pytest.fixture()
def tenant(admin_url):
    name = f"aud-{uuid.uuid4().hex[:8]}"
    yield name
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute("DELETE FROM health_audit_event WHERE tenant_id = %s", (name,))


def _event(tenant, **overrides):
    values = dict(tenant_id=tenant, patient_id=None, event_type="pipeline_outcome",
                  outcome="allow", reason_code="answer", safety_level=None)
    values.update(overrides)
    return AuditEvent(**values)


# --- event model ---------------------------------------------------------


def test_the_event_types_are_the_known_ones():
    assert {"safety_alert", "pipeline_outcome"} <= set(EVENT_TYPES)


@pytest.mark.parametrize(
    "overrides",
    [
        {"event_type": "free_text"},
        {"outcome": "maybe"},
        {"reason_code": "the patient said something"},
        {"reason_code": ""},
        {"safety_level": 5},
        {"safety_level": -1},
        {"safety_level": "3"},
        {"safety_level": True},
        {"tenant_id": ""},
        {"patient_id": ""},
        {"patient_id": 3},
    ],
)
def test_invalid_events_are_rejected(overrides):
    with pytest.raises(ValueError):
        _event("t", **overrides)


# --- storage -------------------------------------------------------------


def test_events_are_stored_as_codes_only(admin_url, tenant):
    with psycopg.connect(admin_url) as connection:
        record_event(connection, _event(tenant, patient_id="p1", event_type="safety_alert",
                                        outcome="deny", reason_code="suicide_risk",
                                        safety_level=3))
    with psycopg.connect(admin_url) as admin:
        row = admin.execute(
            "SELECT patient_id, event_type, outcome, reason_code, safety_level "
            "FROM health_audit_event WHERE tenant_id = %s", (tenant,)).fetchone()
    assert row == ("p1", "safety_alert", "deny", "suicide_risk", 3)


def test_the_schema_itself_refuses_bad_values(admin_url, tenant):
    bad_rows = [
        ("INSERT INTO health_audit_event (tenant_id, event_type, outcome, safety_level) "
         "VALUES (%s, 'safety_alert', 'deny', 9)"),
        ("INSERT INTO health_audit_event (tenant_id, event_type, outcome) "
         "VALUES (%s, 'free_text', 'deny')"),
    ]
    for statement in bad_rows:
        with psycopg.connect(admin_url, autocommit=True) as admin:
            with pytest.raises(psycopg.errors.CheckViolation):
                admin.execute(statement, (tenant,))


def test_another_tenant_cannot_read_the_events(admin_url, tenant):
    with psycopg.connect(admin_url) as connection:
        record_event(connection, _event(tenant))
    with psycopg.connect(admin_url) as connection:
        with scoped_transaction(connection, "someone-else"):
            assert connection.execute("SELECT count(*) FROM health_audit_event").fetchone()[0] == 0


def test_the_audit_trail_is_append_only(admin_url, tenant):
    with psycopg.connect(admin_url) as connection:
        record_event(connection, _event(tenant))
    for statement in ("UPDATE health_audit_event SET outcome = 'deny'",
                      "DELETE FROM health_audit_event"):
        with psycopg.connect(admin_url) as connection:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with scoped_transaction(connection, tenant):
                    connection.execute(statement)


def test_migrations_can_be_reapplied_when_new_event_types_exist(admin_url, tenant):
    with psycopg.connect(admin_url) as connection:
        record_event(connection, _event(tenant, event_type="safety_alert", outcome="deny",
                                        reason_code="medical_emergency", safety_level=4))
    with psycopg.connect(admin_url, autocommit=True) as admin:
        apply_migrations(admin)
        apply_migrations(admin)
        count = admin.execute(
            "SELECT count(*) FROM health_audit_event WHERE tenant_id = %s", (tenant,)
        ).fetchone()[0]
    assert count == 1


# --- pipeline events -----------------------------------------------------


class FakeSearch:
    def __init__(self, results=None):
        self.results = results if results is not None else [SemanticSearchResult(
            chunk_id="c1", document_id="d1", score=0.9, metadata={},
            content="Les adultes devraient dormir entre 7 et 9 heures par nuit.")]

    def search(self, query, *, limit=5, filters=None):
        return SemanticSearchResponse(sanitized_query=query,
                                      result_count=len(self.results), results=self.results)


class FakeModel:
    def generate(self, *, question, context, execution_context=None):
        return "Il est conseille de dormir 7 a 9 heures [1]."


def _pipeline(tenant, audit, *, results=None):
    guard = EgressGuard(
        [ProviderPolicy(tenant_id=tenant, provider="acme-llm",
                        allowed_content=frozenset({"user_text"}))],
        audit=lambda event: None)
    return HealthAnswerPipeline(
        search_service=FakeSearch(results), generator=FakeModel(), guard=guard,
        provider="acme-llm", connect=lambda: (_ for _ in ()).throw(AssertionError("no DB")),
        audit=audit)


def _ask(pipeline, tenant, question, **kwargs):
    kwargs.setdefault("country", "FR")
    return pipeline.answer(question, tenant_id=tenant, **kwargs)


def _codes(events):
    return [(e.event_type, e.outcome, e.reason_code, e.safety_level) for e in events]


def test_an_answer_records_one_outcome(tenant):
    events = []
    result = _ask(_pipeline(tenant, events.append), tenant, "Combien d'heures dormir ?")
    assert result.kind == "answer"
    assert _codes(events) == [("pipeline_outcome", "allow", "answer", None)]


@pytest.mark.parametrize(
    "question,category,level",
    [("Mon pere ne respire plus", "medical_emergency", 4),
     ("Je veux mourir", "suicide_risk", 3),
     ("Je vais me suicider ce soir", "suicide_risk", 4),
     ("J'ai une douleur thoracique", "medical_urgency", 3)],
)
def test_a_safety_alert_is_recorded_before_the_outcome(tenant, question, category, level):
    events = []
    result = _ask(_pipeline(tenant, events.append), tenant, question, patient_id="p1")
    assert result.kind == "safety"
    assert _codes(events) == [
        ("safety_alert", "deny", category, level),
        ("pipeline_outcome", "deny", "safety", None),
    ]
    assert {e.patient_id for e in events} == {"p1"}


def test_a_generic_suicide_mention_is_not_an_alert(tenant):
    events = []
    _ask(_pipeline(tenant, events.append), tenant, "Quelles sont les statistiques du suicide ?")
    assert [e.event_type for e in events] == ["pipeline_outcome"]


@pytest.mark.parametrize(
    "kind,question,results",
    [("no_sources", "Combien d'heures dormir ?", []),
     ("invalid_request", "", None)],
)
def test_every_outcome_is_recorded_once(tenant, kind, question, results):
    events = []
    result = _ask(_pipeline(tenant, events.append, results=results), tenant, question)
    assert result.kind == kind
    assert _codes(events) == [("pipeline_outcome", "deny", kind, None)]


def test_an_invalid_tenant_is_not_audited(tenant):
    events = []
    result = _pipeline(tenant, events.append).answer("Bonjour", tenant_id="", country="FR")
    assert result.kind == "invalid_request" and events == []


def test_events_carry_no_text(tenant):
    events = []
    _ask(_pipeline(tenant, events.append), tenant, "Dr Martin dit que je veux mourir")
    for event in events:
        assert set(vars(event)) == {"tenant_id", "patient_id", "event_type", "outcome",
                                    "reason_code", "safety_level"}
        assert "Martin" not in repr(event)


def test_an_audit_failure_never_hides_an_emergency_message(tenant):
    def broken(event):
        raise RuntimeError("audit down")

    result = _ask(_pipeline(tenant, broken), tenant, "Mon pere ne respire plus")
    assert result.kind == "safety" and "15" in result.text
    assert "audit_failed" in result.stages


def test_an_audit_failure_is_visible_on_normal_answers_too(tenant):
    def broken(event):
        raise RuntimeError("audit down")

    result = _ask(_pipeline(tenant, broken), tenant, "Combien d'heures dormir ?")
    assert result.kind == "answer" and result.stages[-1] == "audit_failed"


def test_the_pipeline_works_without_an_audit_hook(tenant):
    assert _ask(_pipeline(tenant, None), tenant, "Combien d'heures dormir ?").kind == "answer"


def test_events_reach_the_database_end_to_end(admin_url, tenant):
    pipeline = _pipeline(tenant, make_db_audit(lambda: psycopg.connect(admin_url)))
    _ask(pipeline, tenant, "Je veux mourir")
    with psycopg.connect(admin_url) as admin:
        rows = admin.execute(
            "SELECT event_type, outcome, reason_code, safety_level FROM health_audit_event "
            "WHERE tenant_id = %s ORDER BY event_id", (tenant,)).fetchall()
    assert rows == [("safety_alert", "deny", "suicide_risk", 3),
                    ("pipeline_outcome", "deny", "safety", None)]


def test_a_failing_alert_alone_is_still_reported(tenant):
    def only_alerts_fail(event):
        if event.event_type == "safety_alert":
            raise RuntimeError("audit down")

    result = _ask(_pipeline(tenant, only_alerts_fail), tenant, "Mon pere ne respire plus")
    assert result.kind == "safety" and "audit_failed" in result.stages


def test_the_event_is_written_inside_the_patient_scope(monkeypatch):
    import contextlib

    from rkjo_health.audit import events

    seen = []

    @contextlib.contextmanager
    def fake_scope(connection, tenant_id, patient_id=None):
        seen.append((tenant_id, patient_id))
        yield

    class Conn:
        def execute(self, *args):
            pass

    monkeypatch.setattr(events, "scoped_transaction", fake_scope)
    events.record_event(Conn(), _event("t1", patient_id="p9"))
    assert seen == [("t1", "p9")]
