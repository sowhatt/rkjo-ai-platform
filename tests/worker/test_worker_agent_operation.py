from rkjo_kernel.harness import AgentCatalog, AgentRunner, AgentSpec, InMemoryHarnessStateStore
from rkjo_kernel.harness.builtin_tools import calculator
from rkjo_kernel.messages.agent_message import AgentMessage
from rkjo_worker.main import PlatformWorkerAgent

from tests.kernel.harness._scripted_llm import ScriptedLLM, call
from tests.worker.test_worker_bootstrap import FakeEventBus


def test_worker_runs_and_resumes_agents_from_workflow_steps():
    llm = ScriptedLLM([[call("calculator", "c1", expression="2+2")], "4"])
    runner = AgentRunner(
        llm=llm,
        store=InMemoryHarnessStateStore(),
        catalog=AgentCatalog([AgentSpec(name="math", instructions="x", tools=(calculator,))]),
    )
    worker = PlatformWorkerAgent(agent_name="rkjo.platform.worker", queue_name="q", event_bus=FakeEventBus())
    worker.kernel = object()
    worker.agent_runner = runner
    metadata = {"mission_id": "m-1", "tenant_id": "tenant-a", "trace_id": "trace-1",
                "workflow_execution_id": "wf-1", "workflow_step_id": "step-1", "user_id": "alice"}

    result = worker.process(AgentMessage(
        source="test", target="rkjo.platform.worker", metadata=metadata,
        payload={"input_data": {"operation": "agent_run", "agent": "math", "input": "2+2 ?"}},
    ))

    assert result["status"] == "completed" and result["output"] == "4"
    assert llm.contexts[0].workflow_execution_id == "wf-1"
    resumed = worker.process(AgentMessage(
        source="test", target="rkjo.platform.worker", metadata=metadata,
        payload={"input_data": {"operation": "agent_resume", "run_id": result["run_id"]}},
    ))
    assert resumed["status"] == "completed" and resumed["run_id"] == result["run_id"]
