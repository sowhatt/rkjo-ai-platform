#!/usr/bin/env python3
"""Evaluate an RKJO agent on a task suite (success rate, cost, steps, tokens).

Live run against the configured governed gateway (needs RKJO_DATABASE_URL,
RKJO_LLM_PROVIDER, RKJO_LLM_MODEL; optional RKJO_AGENT_PRICING):

    python scripts/evaluate_agents.py --agent assistant \
        --suite evaluation/agents/assistant_suite.json \
        --out .test-results/agents-eval.json --min-success-rate 0.75

Exit code 1 when a threshold is not met, so it can gate CI or a release.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--agent", default="assistant")
    parser.add_argument("--suite", required=True, type=Path)
    parser.add_argument("--tenant", default="eval")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--min-success-rate", type=float, default=0.0)
    parser.add_argument("--max-mean-steps", type=float)
    parser.add_argument("--max-cost", type=float)
    args = parser.parse_args(argv)

    from rkjo_kernel.harness.evaluation import AgentEvaluator, cases_from_json
    from rkjo_kernel.harness.factory import open_agent_runner

    cases = cases_from_json(args.suite.read_text(encoding="utf-8"))
    with open_agent_runner() as runner:
        report = AgentEvaluator(runner, tenant_id=args.tenant).run(args.agent, cases)

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(report.to_json(), encoding="utf-8")
    print(json.dumps(report.summary(), ensure_ascii=False, indent=2))
    for case in report.cases:
        mark = "PASS" if case.passed else "FAIL"
        failed = [c["name"] + (f" ({c['detail']})" if c["detail"] else "") for c in case.checks if not c["passed"]]
        print(f"{mark} {case.case}: steps={case.steps} tokens={case.input_tokens + case.output_tokens}"
              + (f" cost={case.cost}" if case.cost is not None else "") + (f" failed={failed}" if failed else ""))
    try:
        report.assert_thresholds(
            min_success_rate=args.min_success_rate, max_mean_steps=args.max_mean_steps, max_cost=args.max_cost,
        )
    except AssertionError as exc:
        print(f"Threshold failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
