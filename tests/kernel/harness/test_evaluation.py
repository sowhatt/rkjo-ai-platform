import json

from rkjo_kernel.harness import AgentEvalCase, AgentEvaluator, AgentRunner, AgentSpec, InMemoryHarnessStateStore, ModelPricing
from rkjo_kernel.harness.builtin_tools import calculator
from rkjo_kernel.harness.evaluation import max_steps, output_contains, used_tool

from tests.kernel.harness._scripted_llm import ScriptedLLM, call


def test_evaluator_reports_success_rate_cost_and_steps():
    llm = ScriptedLLM([
        [call("calculator", "a1", expression="6*7")], "42",   # case 1 passes
        "Je ne sais pas.",                                     # case 2 fails (no tool, wrong answer)
    ])
    runner = AgentRunner(
        llm=llm, store=InMemoryHarnessStateStore(),
        pricing={"scripted-model": ModelPricing(1.0, 2.0)},
    )
    agent = AgentSpec(name="math", instructions="x", tools=(calculator,))
    cases = [
        AgentEvalCase("multiplication", "6*7 ?", checks=(output_contains("42"), used_tool("calculator"), max_steps(3))),
        AgentEvalCase("division", "84/2 ?", checks=(output_contains("42"), used_tool("calculator"))),
    ]

    report = AgentEvaluator(runner).run(agent, cases)
    summary = report.summary()

    assert summary["cases"] == 2 and summary["passed"] == 1
    assert summary["success_rate"] == 0.5
    assert summary["steps_mean"] == 1.5 and summary["steps_max"] == 2
    assert summary["tokens_total"] == 45
    assert summary["llm_calls_total"] == 3
    assert summary["cost_total"] is not None
    failed = report.cases[1]
    assert not failed.passed
    assert {c["name"]: c["passed"] for c in failed.checks}["used_tool:calculator"] is False
    assert json.loads(report.to_json())["summary"]["passed"] == 1

    try:
        report.assert_thresholds(min_success_rate=0.9)
    except AssertionError as exc:
        assert "division" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("threshold should fail")


def test_harness_crash_counts_as_failed_case():
    class Broken:
        def run(self, *args, **kwargs):
            raise RuntimeError("db down")

    report = AgentEvaluator(Broken()).run("x", [AgentEvalCase("c", "go")])
    assert report.cases[0].status == "error" and report.success_rate == 0.0


def test_shipped_suite_loads_and_scores_with_a_scripted_model():
    from pathlib import Path

    from rkjo_kernel.harness.builtin_tools import default_catalog
    from rkjo_kernel.harness.evaluation import cases_from_json

    cases = cases_from_json(Path("evaluation/agents/assistant_suite.json").read_text(encoding="utf-8"))
    assert [c.name for c in cases] == ["calcul_simple", "calcul_enchaine", "date_du_jour", "pas_d_outil_inutile"]
    llm = ScriptedLLM([
        [call("calculator", "a", expression="1234*5678")], "7006652",
        [call("calculator", "b", expression="80*0.85*1.2")], "Prix final : 81,6 €",
        [call("current_time", "c")], "Nous sommes le 28 novembre.",
        "Bonjour !",
    ])
    runner = AgentRunner(llm=llm, store=InMemoryHarnessStateStore(), catalog=default_catalog())
    report = AgentEvaluator(runner).run("assistant", cases)
    report.assert_thresholds(min_success_rate=1.0, max_mean_steps=2)


def test_unknown_check_type_is_rejected():
    import pytest

    from rkjo_kernel.harness.evaluation import cases_from_json

    with pytest.raises(ValueError):
        cases_from_json('[{"name": "x", "input": "y", "checks": [{"type": "magic"}]}]')
