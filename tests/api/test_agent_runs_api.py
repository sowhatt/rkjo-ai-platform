import pytest
from fastapi.testclient import TestClient

from rkjo_api.agents import get_agent_runner
from rkjo_api.main import app
from rkjo_kernel.harness import AgentCatalog, AgentRunner, AgentSpec, InMemoryHarnessStateStore, tool
from rkjo_kernel.harness.builtin_tools import calculator
from rkjo_kernel.tools.approval import InMemoryToolApprovalStore, ToolApprovalService

from tests.kernel.harness._scripted_llm import ScriptedLLM, call

OPERATOR = {"X-API-Key": "rkjo-operator-key"}
VIEWER = {"X-API-Key": "rkjo-viewer-key"}


@tool(requires_approval=True)
def publish(text: str) -> str:
    """Publish a message."""
    return "published"


@pytest.fixture
def harness():
    llm = ScriptedLLM([])
    runner = AgentRunner(
        llm=llm,
        store=InMemoryHarnessStateStore(),
        catalog=AgentCatalog([
            AgentSpec(name="math", instructions="x", tools=(calculator,), description="Calcule."),
            AgentSpec(name="publisher", instructions="x", tools=(publish,)),
        ]),
        approval_service=ToolApprovalService(InMemoryToolApprovalStore()),
    )
    overrides = dict(app.dependency_overrides)
    app.dependency_overrides[get_agent_runner] = lambda: runner
    try:
        with TestClient(app) as client:
            yield client, llm
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(overrides)


def test_requires_authentication(harness):
    client, _ = harness
    assert client.get("/agents").status_code == 401


def test_viewer_cannot_start_runs(harness):
    client, _ = harness
    assert client.get("/agents", headers=VIEWER).status_code == 200
    assert client.post("/agents/runs", json={"agent": "math", "input": "1+1"}, headers=VIEWER).status_code == 403


def test_run_lifecycle(harness):
    client, llm = harness
    llm.turns.extend([[call("calculator", "c1", expression="6*7")], "42"])

    response = client.post("/agents/runs", json={"agent": "math", "input": "6*7 ?"}, headers=OPERATOR)

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "completed" and body["output"] == "42"
    assert body["steps"] == 2 and body["usage"]["total_tokens"] == 30
    assert body["tool_calls"][0]["name"] == "calculator"
    assert llm.contexts[0].tenant_id == "tenant-a"

    fetched = client.get(f"/agents/runs/{body['run_id']}", headers=VIEWER)
    assert fetched.status_code == 200 and fetched.json()["output"] == "42"
    assert client.get("/agents/runs/unknown", headers=VIEWER).status_code == 404


def test_unknown_agent_and_bad_payload(harness):
    client, _ = harness
    assert client.post("/agents/runs", json={"agent": "nope", "input": "x"}, headers=OPERATOR).status_code == 404
    assert client.post("/agents/runs", json={"agent": "math"}, headers=OPERATOR).status_code == 422
    assert client.post(
        "/agents/runs",
        json={"agent": "math", "messages": [{"role": "assistant", "content": "hi"}]},
        headers=OPERATOR,
    ).status_code == 422


def test_human_approval_over_http(harness):
    client, llm = harness
    llm.turns.extend([[call("publish", "c1", text="hello")], "Publié."])
    run = client.post("/agents/runs", json={"agent": "publisher", "input": "publie"}, headers=OPERATOR).json()
    assert run["status"] == "suspended"
    approval_id = run["pending_approvals"][0]["approval_id"]

    done = client.post(
        f"/agents/runs/{run['run_id']}/approvals/{approval_id}", json={"approved": True}, headers=OPERATOR
    )
    assert done.status_code == 200
    assert done.json()["status"] == "completed" and done.json()["output"] == "Publié."
    again = client.post(
        f"/agents/runs/{run['run_id']}/approvals/{approval_id}", json={"approved": True}, headers=OPERATOR
    )
    assert again.status_code == 409
