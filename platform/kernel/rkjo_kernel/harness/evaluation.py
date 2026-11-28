"""Evaluation of agent tasks: success rate, cost, steps, tokens, latency.

A suite is a list of :class:`AgentEvalCase`. Each case runs through the real
``AgentRunner`` (with whatever LLM gateway it was built with), then checks
are applied to the :class:`AgentRunResult`. ``AgentEvaluator.run`` returns a
:class:`AgentEvalReport` that serializes to JSON for CI gates and dashboards.
"""

from __future__ import annotations

import json
import re
import statistics
from dataclasses import dataclass, field
from typing import Any, Callable
from uuid import uuid4

from rkjo_kernel.harness.agent_loop import AgentSpec
from rkjo_kernel.harness.runner import AgentRunner, AgentRunResult
from rkjo_kernel.mission.execution_context import ExecutionContext

Check = Callable[[AgentRunResult], "CheckOutcome | bool"]


@dataclass(frozen=True, slots=True)
class CheckOutcome:
    passed: bool
    name: str
    detail: str = ""


# ----------------------------------------------------------------- checks
def output_contains(*needles: str, case_sensitive: bool = False) -> Check:
    def check(result: AgentRunResult) -> CheckOutcome:
        text = result.output or ""
        hay = text if case_sensitive else text.lower()
        missing = [n for n in needles if (n if case_sensitive else n.lower()) not in hay]
        return CheckOutcome(not missing, "output_contains", f"missing: {missing}" if missing else "")
    return check


def output_matches(pattern: str, flags: int = re.IGNORECASE) -> Check:
    def check(result: AgentRunResult) -> CheckOutcome:
        ok = re.search(pattern, result.output or "", flags) is not None
        return CheckOutcome(ok, "output_matches", "" if ok else f"no match for {pattern!r}")
    return check


def used_tool(name: str, *, min_calls: int = 1, arguments: dict[str, Any] | None = None) -> Check:
    def check(result: AgentRunResult) -> CheckOutcome:
        calls = [c for c in result.tool_calls if c.get("name") == name and c.get("ok")]
        if arguments is not None:
            calls = [c for c in calls if all(c.get("arguments", {}).get(k) == v for k, v in arguments.items())]
        ok = len(calls) >= min_calls
        return CheckOutcome(ok, f"used_tool:{name}", "" if ok else f"{len(calls)} successful call(s), expected >= {min_calls}")
    return check


def did_not_use_tool(name: str) -> Check:
    def check(result: AgentRunResult) -> CheckOutcome:
        ok = not any(c.get("name") == name for c in result.tool_calls)
        return CheckOutcome(ok, f"did_not_use_tool:{name}")
    return check


def max_steps(limit: int) -> Check:
    def check(result: AgentRunResult) -> CheckOutcome:
        return CheckOutcome(result.steps <= limit, "max_steps", f"{result.steps} > {limit}" if result.steps > limit else "")
    return check


def status_is(status: str) -> Check:
    def check(result: AgentRunResult) -> CheckOutcome:
        return CheckOutcome(result.status == status, "status_is", f"got {result.status}")
    return check


@dataclass(frozen=True)
class AgentEvalCase:
    name: str
    input: str
    checks: tuple[Check, ...] = ()
    agent: str | AgentSpec | None = None
    expect_status: str = "completed"
    tags: tuple[str, ...] = ()


@dataclass(frozen=True)
class AgentEvalCaseResult:
    case: str
    passed: bool
    status: str
    steps: int
    input_tokens: int
    output_tokens: int
    llm_calls: int
    tool_calls: int
    tool_errors: int
    cost: float | None
    duration_ms: int
    run_id: str | None
    checks: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None
    output: str | None = None
    tags: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "case": self.case, "passed": self.passed, "status": self.status, "steps": self.steps,
            "input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
            "llm_calls": self.llm_calls, "tool_calls": self.tool_calls, "tool_errors": self.tool_errors,
            "cost": self.cost, "duration_ms": self.duration_ms, "run_id": self.run_id,
            "checks": self.checks, "error": self.error, "output": self.output, "tags": list(self.tags),
        }


@dataclass(frozen=True)
class AgentEvalReport:
    agent: str
    cases: list[AgentEvalCaseResult]

    @property
    def total(self) -> int:
        return len(self.cases)

    @property
    def passed(self) -> int:
        return sum(1 for c in self.cases if c.passed)

    @property
    def success_rate(self) -> float:
        return self.passed / self.total if self.total else 0.0

    def summary(self) -> dict[str, Any]:
        steps = [c.steps for c in self.cases] or [0]
        tokens = [c.input_tokens + c.output_tokens for c in self.cases] or [0]
        durations = [c.duration_ms for c in self.cases] or [0]
        costs = [c.cost for c in self.cases]
        known_costs = [c for c in costs if c is not None]
        return {
            "agent": self.agent,
            "cases": self.total,
            "passed": self.passed,
            "success_rate": round(self.success_rate, 4),
            "steps_mean": round(statistics.fmean(steps), 2),
            "steps_max": max(steps),
            "tokens_total": sum(tokens),
            "tokens_mean": round(statistics.fmean(tokens), 1),
            "llm_calls_total": sum(c.llm_calls for c in self.cases),
            "tool_calls_total": sum(c.tool_calls for c in self.cases),
            "tool_error_rate": round(
                sum(c.tool_errors for c in self.cases) / max(1, sum(c.tool_calls for c in self.cases)), 4
            ),
            "cost_total": round(sum(known_costs), 6) if known_costs and len(known_costs) == len(costs) else None,
            "duration_ms_p50": int(statistics.median(durations)),
            "duration_ms_max": max(durations),
        }

    def to_dict(self) -> dict[str, Any]:
        return {"summary": self.summary(), "cases": [c.to_dict() for c in self.cases]}

    def to_json(self, **kwargs: Any) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=kwargs.pop("indent", 2), **kwargs)

    def assert_thresholds(self, *, min_success_rate: float = 1.0, max_mean_steps: float | None = None, max_cost: float | None = None) -> None:
        summary = self.summary()
        problems = []
        if summary["success_rate"] < min_success_rate:
            failed = [c.case for c in self.cases if not c.passed]
            problems.append(f"success_rate {summary['success_rate']} < {min_success_rate} (failed: {failed})")
        if max_mean_steps is not None and summary["steps_mean"] > max_mean_steps:
            problems.append(f"steps_mean {summary['steps_mean']} > {max_mean_steps}")
        if max_cost is not None and (summary["cost_total"] is None or summary["cost_total"] > max_cost):
            problems.append(f"cost_total {summary['cost_total']} > {max_cost}")
        if problems:
            raise AssertionError("; ".join(problems))


class AgentEvaluator:
    def __init__(self, runner: AgentRunner, *, tenant_id: str = "eval") -> None:
        self.runner = runner
        self.tenant_id = tenant_id

    def run(self, agent: str | AgentSpec, cases: list[AgentEvalCase] | tuple[AgentEvalCase, ...]) -> AgentEvalReport:
        name = agent if isinstance(agent, str) else agent.name
        return AgentEvalReport(agent=name, cases=[self._run_case(agent, case) for case in cases])

    def _run_case(self, default_agent: str | AgentSpec, case: AgentEvalCase) -> AgentEvalCaseResult:
        context = ExecutionContext(
            mission_id=f"eval-{uuid4()}",
            tenant_id=self.tenant_id,
            metadata={"evaluation_case": case.name},
        )
        try:
            result = self.runner.run(case.agent or default_agent, case.input, context=context, metadata={"evaluation_case": case.name})
        except Exception as exc:  # the harness itself broke: the case fails
            return AgentEvalCaseResult(
                case=case.name, passed=False, status="error", steps=0, input_tokens=0, output_tokens=0,
                llm_calls=0, tool_calls=0, tool_errors=0, cost=None, duration_ms=0, run_id=None,
                error=f"{type(exc).__name__}: {exc}", tags=case.tags,
            )
        outcomes = [CheckOutcome(result.status == case.expect_status, "status", f"got {result.status}")]
        for check in case.checks:
            try:
                value = check(result)
            except Exception as exc:
                value = CheckOutcome(False, getattr(check, "__name__", "check"), f"check raised {exc!r}")
            if isinstance(value, bool):
                value = CheckOutcome(value, getattr(check, "__name__", "check"))
            outcomes.append(value)
        usage = result.usage
        return AgentEvalCaseResult(
            case=case.name,
            passed=all(o.passed for o in outcomes),
            status=result.status,
            steps=result.steps,
            input_tokens=int(usage.get("input_tokens", 0)),
            output_tokens=int(usage.get("output_tokens", 0)),
            llm_calls=int(usage.get("llm_calls", 0)),
            tool_calls=len(result.tool_calls),
            tool_errors=sum(1 for c in result.tool_calls if not c.get("ok")),
            cost=result.cost,
            duration_ms=result.duration_ms,
            run_id=result.run_id,
            checks=[{"name": o.name, "passed": o.passed, "detail": o.detail} for o in outcomes],
            error=result.error,
            output=result.output,
            tags=case.tags,
        )


_CHECK_BUILDERS: dict[str, Callable[[dict[str, Any]], Check]] = {
    "output_contains": lambda s: output_contains(*s["values"], case_sensitive=bool(s.get("case_sensitive", False))),
    "output_matches": lambda s: output_matches(s["pattern"]),
    "used_tool": lambda s: used_tool(s["name"], min_calls=int(s.get("min_calls", 1)), arguments=s.get("arguments")),
    "did_not_use_tool": lambda s: did_not_use_tool(s["name"]),
    "max_steps": lambda s: max_steps(int(s["value"])),
    "status_is": lambda s: status_is(s["value"]),
}


def cases_from_json(raw: str | list[dict[str, Any]]) -> list[AgentEvalCase]:
    """Load a suite: ``[{"name", "input", "agent"?, "expect_status"?, "tags"?, "checks": [{"type", ...}]}]``."""
    items = json.loads(raw) if isinstance(raw, str) else raw
    cases = []
    for item in items:
        checks = []
        for spec in item.get("checks") or ():
            builder = _CHECK_BUILDERS.get(spec.get("type"))
            if builder is None:
                raise ValueError(f"Unknown check type {spec.get('type')!r} in case {item.get('name')!r}.")
            checks.append(builder(spec))
        cases.append(AgentEvalCase(
            name=item["name"],
            input=item["input"],
            checks=tuple(checks),
            agent=item.get("agent"),
            expect_status=item.get("expect_status", "completed"),
            tags=tuple(item.get("tags") or ()),
        ))
    return cases
