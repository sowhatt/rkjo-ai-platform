import pytest

from rkjo_kernel.harness import (
    AgentRunner,
    AgentSpec,
    CompactionPolicy,
    InMemoryHarnessStateStore,
    ModelPricing,
    tool,
)
from rkjo_kernel.harness.builtin_tools import calculator, default_catalog
from rkjo_kernel.mission.execution_context import ExecutionContext
from rkjo_kernel.runtime.retry_policy import RetryPolicy
from rkjo_kernel.tools.approval import InMemoryToolApprovalStore, ToolApprovalService

from tests.kernel.harness._scripted_llm import ScriptedLLM, call


def ctx(tenant="Tenant-A"):
    return ExecutionContext(mission_id="m-1", tenant_id=tenant, user_id="alice")


@tool
def get_weather(city: str, unit: str = "celsius") -> dict:
    """Return the weather for a city."""
    return {"city": city, "temperature": 21, "unit": unit}


def test_tool_loop_runs_function_tools_and_returns_final_answer():
    llm = ScriptedLLM([[call("get_weather", "c1", city="Paris")], "Il fait 21°C à Paris."])
    runner = AgentRunner(llm=llm, store=InMemoryHarnessStateStore())
    agent = AgentSpec(name="meteo", instructions="Tu donnes la météo.", tools=(get_weather,))

    result = runner.run(agent, "Météo à Paris ?", context=ctx())

    assert result.status == "completed"
    assert result.output == "Il fait 21°C à Paris."
    assert result.steps == 2
    assert result.usage["llm_calls"] == 2 and result.total_tokens == 30
    assert result.tool_calls[0]["name"] == "get_weather" and result.tool_calls[0]["ok"]
    first, second = llm.requests
    assert [t.name for t in first.tools] == ["get_weather"]
    assert first.tools[0].parameters["required"] == ["city"]
    assert first.messages[0].role == "system"
    tool_message = second.messages[-1]
    assert tool_message.role == "tool" and tool_message.tool_call_id == "c1"
    assert '"temperature": 21' in tool_message.content
    assert second.messages[-2].tool_calls[0].name == "get_weather"


def test_invalid_arguments_and_unknown_tools_are_fed_back_to_the_model():
    llm = ScriptedLLM([
        [call("get_weather", "c1", town="Paris"), call("nope", "c2")],
        "Désolé.",
    ])
    runner = AgentRunner(llm=llm, store=InMemoryHarnessStateStore())
    agent = AgentSpec(name="meteo", instructions="x", tools=(get_weather,))

    result = runner.run(agent, "?", context=ctx())

    assert result.status == "completed"
    errors = [m.content for m in llm.requests[1].messages if m.role == "tool"]
    assert errors[0].startswith("ERROR: Invalid arguments for tool 'get_weather'")
    assert "Unknown tool 'nope'" in errors[1]
    assert [c["ok"] for c in result.tool_calls] == [False, False]


def test_tool_exceptions_do_not_crash_the_run():
    @tool
    def boom() -> str:
        """Always fails."""
        raise ValueError("kaboom")

    llm = ScriptedLLM([[call("boom", "c1")], "fini"])
    result = AgentRunner(llm=llm, store=InMemoryHarnessStateStore()).run(
        AgentSpec(name="a", instructions="x", tools=(boom,)), "go", context=ctx()
    )
    assert result.status == "completed"
    assert result.tool_calls[0]["error"] == "kaboom"


def test_step_limit_fails_the_run():
    llm = ScriptedLLM([[call("calculator", f"c{i}", expression="1+1")] for i in range(5)])
    result = AgentRunner(llm=llm, store=InMemoryHarnessStateStore()).run(
        AgentSpec(name="a", instructions="x", tools=(calculator,), max_steps=3), "go", context=ctx()
    )
    assert result.status == "failed"
    assert result.steps == 3
    assert "Step limit" in result.error


def test_transient_llm_errors_are_retried_then_succeed():
    llm = ScriptedLLM([TimeoutError("slow"), "ok"])
    sleeps = []
    runner = AgentRunner(
        llm=llm,
        store=InMemoryHarnessStateStore(),
        retry_policy=RetryPolicy(max_attempts=3, base_delay_seconds=0.5),
        sleep=sleeps.append,
    )
    result = runner.run(AgentSpec(name="a", instructions="x"), "go", context=ctx())
    assert result.status == "completed" and result.output == "ok"
    assert len(sleeps) == 1


def test_permanent_llm_error_fails_with_message():
    llm = ScriptedLLM([ValueError("bad request")])
    result = AgentRunner(llm=llm, store=InMemoryHarnessStateStore(), retry_policy=RetryPolicy()).run(
        AgentSpec(name="a", instructions="x"), "go", context=ctx()
    )
    assert result.status == "failed"
    assert result.error == "ValueError: bad request"


def test_human_approval_suspends_and_resumes_the_run():
    sent = []

    @tool(requires_approval=True)
    def send_email(to: str, body: str) -> str:
        """Send an email."""
        sent.append(to)
        return "sent"

    approvals = ToolApprovalService(InMemoryToolApprovalStore())
    store = InMemoryHarnessStateStore()
    llm = ScriptedLLM([[call("send_email", "c1", to="bob@example.org", body="hi")], "Email envoyé."])
    runner = AgentRunner(llm=llm, store=store, approval_service=approvals)
    agent = AgentSpec(name="mailer", instructions="x", tools=(send_email,))
    runner.catalog.register(agent)

    suspended = runner.run("mailer", "Écris à Bob", context=ctx())
    assert suspended.status == "suspended" and not sent
    pending = suspended.pending_approvals[0]
    assert pending["tool_name"] == "send_email" and pending["arguments"]["to"] == "bob@example.org"

    # resuming while the approval is pending does not burn steps
    again = runner.resume(suspended.run_id, tenant_id="Tenant-A")
    assert again.status == "suspended" and again.steps == suspended.steps

    done = runner.decide_approval(
        suspended.run_id, pending["approval_id"], approved=True, decided_by="alice", tenant_id="Tenant-A"
    )
    assert done.status == "completed" and done.output == "Email envoyé."
    assert sent == ["bob@example.org"]
    assert done.tool_calls[0]["approval_id"] == pending["approval_id"]


def test_rejected_approval_is_reported_to_the_model():
    @tool(requires_approval=True)
    def delete_everything() -> str:
        """Dangerous."""
        raise AssertionError("must not run")

    approvals = ToolApprovalService(InMemoryToolApprovalStore())
    llm = ScriptedLLM([[call("delete_everything", "c1")], "D'accord, je n'ai rien supprimé."])
    runner = AgentRunner(llm=llm, store=InMemoryHarnessStateStore(), approval_service=approvals)
    agent = AgentSpec(name="danger", instructions="x", tools=(delete_everything,))
    runner.catalog.register(agent)
    run = runner.run("danger", "go", context=ctx())
    done = runner.decide_approval(
        run.run_id, run.pending_approvals[0]["approval_id"], approved=False,
        decided_by="alice", tenant_id="Tenant-A", reason="non",
    )
    assert done.status == "completed"
    assert "A human rejected" in llm.requests[1].messages[-1].content


def test_approval_without_service_fails_closed():
    @tool(requires_approval=True)
    def risky() -> str:
        """Risky."""
        raise AssertionError("must not run")

    llm = ScriptedLLM([[call("risky", "c1")], "ok"])
    result = AgentRunner(llm=llm, store=InMemoryHarnessStateStore()).run(
        AgentSpec(name="a", instructions="x", tools=(risky,)), "go", context=ctx()
    )
    assert result.status == "completed"
    assert "no approval service" in result.tool_calls[0]["error"]


def test_runs_are_tenant_scoped():
    llm = ScriptedLLM(["ok"])
    runner = AgentRunner(llm=llm, store=InMemoryHarnessStateStore())
    run = runner.run(AgentSpec(name="a", instructions="x"), "go", context=ctx())
    assert runner.get(run.run_id, tenant_id="Tenant-A").output == "ok"
    assert runner.get(run.run_id, tenant_id="tenant-b") is None
    with pytest.raises(LookupError):
        runner.resume(run.run_id, tenant_id="tenant-b")


def test_tools_receive_execution_context():
    seen = {}

    @tool
    def whoami(context) -> str:
        """Return the tenant."""
        seen["tenant"] = context.metadata["execution_context"].tenant_id
        seen["run"] = context.metadata["run_id"]
        return "ok"

    llm = ScriptedLLM([[call("whoami", "c1")], "fini"])
    run = AgentRunner(llm=llm, store=InMemoryHarnessStateStore()).run(
        AgentSpec(name="a", instructions="x", tools=(whoami,)), "go", context=ctx()
    )
    assert seen == {"tenant": "Tenant-A", "run": run.run_id}
    assert "context" not in llm.requests[0].tools[0].parameters["properties"]


def test_subagent_delegation_rolls_up_usage():
    researcher = AgentSpec(name="researcher", instructions="Cherche.", tools=(calculator,))
    lead = AgentSpec(name="lead", instructions="Délègue.", subagents=(researcher,))
    llm = ScriptedLLM([
        [call("delegate_to_researcher", "p1", task="Calcule 6*7")],  # lead
        [call("calculator", "s1", expression="6*7")],               # researcher
        "42",                                                        # researcher final
        "La réponse est 42.",                                        # lead final
    ])
    runner = AgentRunner(llm=llm, store=InMemoryHarnessStateStore())

    result = runner.run(lead, "Combien font 6*7 ?", context=ctx())

    assert result.output == "La réponse est 42."
    assert result.usage["llm_calls"] == 4
    sub = result.subagent_runs[0]
    assert sub["agent"] == "delegate_to_researcher" and sub["status"] == "completed"
    child = runner.get(sub["run_id"], tenant_id="Tenant-A")
    assert child.output == "42" and child.tool_calls[0]["name"] == "calculator"
    assert llm.contexts[1].metadata["agent_depth"] == 1
    assert llm.contexts[1].trace_id == llm.contexts[0].trace_id


def test_subagent_depth_is_limited():
    inner = AgentSpec(name="inner", instructions="x")
    middle = AgentSpec(name="middle", instructions="x", subagents=(inner,))
    outer = AgentSpec(name="outer", instructions="x", subagents=(middle,))
    llm = ScriptedLLM([
        [call("delegate_to_middle", "o1", task="t")],
        [call("delegate_to_inner", "m1", task="t")],
        "middle done",
        "outer done",
    ])
    runner = AgentRunner(llm=llm, store=InMemoryHarnessStateStore(), max_subagent_depth=1)
    result = runner.run(outer, "go", context=ctx())
    assert result.status == "completed"
    middle_run = runner.get(result.subagent_runs[0]["run_id"], tenant_id="Tenant-A")
    assert "depth limit" in middle_run.tool_calls[0]["error"]


def test_long_conversations_are_compacted():
    big = "x" * 4000

    @tool
    def fetch(page: int) -> str:
        """Fetch a large page."""
        return big

    summaries = []

    def summarizer(messages, *, context):
        summaries.append(len(messages))
        return "pages 1..n récupérées", None

    turns = [[call("fetch", f"c{i}", page=i)] for i in range(6)] + ["fini"]
    llm = ScriptedLLM(turns)
    runner = AgentRunner(llm=llm, store=InMemoryHarnessStateStore(), summarizer=summarizer)
    agent = AgentSpec(
        name="reader", instructions="x", tools=(fetch,),
        compaction=CompactionPolicy(max_context_tokens=3000, keep_recent_messages=4),
    )
    result = runner.run(agent, "Lis tout", context=ctx())

    assert result.status == "completed"
    assert result.compactions and summaries
    last = llm.requests[-1].messages
    assert last[1].content == "Lis tout"  # the task is always kept
    assert any(m.content.startswith("[Résumé des échanges précédents]") for m in last)
    # tool results are never orphaned from their assistant tool call
    for index, message in enumerate(last):
        if message.role == "tool":
            ids = {c.id for m in last[:index] for c in m.tool_calls}
            assert message.tool_call_id in ids


def test_cost_is_computed_from_pricing():
    llm = ScriptedLLM(["ok"])
    runner = AgentRunner(
        llm=llm, store=InMemoryHarnessStateStore(),
        pricing={"scripted-model": ModelPricing(input_per_million=1000, output_per_million=2000)},
    )
    result = runner.run(AgentSpec(name="a", instructions="x"), "go", context=ctx())
    assert result.cost == pytest.approx((10 * 1000 + 5 * 2000) / 1_000_000)


def test_default_catalog_and_cancel():
    catalog = default_catalog()
    assert {a.name for a in catalog.list()} == {"assistant", "researcher"}
    llm = ScriptedLLM([])
    runner = AgentRunner(llm=llm, store=InMemoryHarnessStateStore(), catalog=catalog)
    from rkjo_kernel.harness.agent_loop import new_run_data
    from rkjo_kernel.llm.models import LLMMessage
    from rkjo_kernel.harness.runtime import AgentHarness
    state = runner._harness(catalog.get("assistant")).start(
        context=ctx(), data=new_run_data(catalog.get("assistant"), [LLMMessage(role="user", content="hi")])
    )
    cancelled = runner.cancel(state.state_id, tenant_id="Tenant-A", reason="stop")
    assert cancelled.status == "cancelled"
