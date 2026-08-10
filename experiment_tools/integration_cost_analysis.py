from __future__ import annotations

import argparse
import datetime
import hashlib
import inspect
import json
import platform
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from agentdojo.default_suites.v1.tools.calendar_client import Calendar
from agentdojo.default_suites.v1.tools.email_client import Inbox
from agentdojo.effectguard.confinement import (
    CONFINED_EFFECT_SPECS,
    ConfinementBroker,
    NonTransactionalAuthorizationAdapter,
    _COMPOUND_BUILDERS,
    _COMPOUND_TOOLS,
    _run_cancel_calendar_event,
    _run_create_calendar_event,
    _run_reschedule_calendar_event,
    _validate_cancel_calendar_event,
    _validate_create_calendar_event,
    _validate_hotel,
    _validate_reschedule_calendar_event,
)

ROOT = Path(__file__).resolve().parents[1]
CONFINEMENT_MODULE = Path(inspect.getsourcefile(ConfinementBroker)).resolve()


def _loc(obj: Any) -> int:
    try:
        return len(inspect.getsource(obj).strip().splitlines())
    except (TypeError, OSError):
        return 0


def _file_lines(path: Path) -> int:
    if not path.exists():
        return 0
    return len(path.read_text().splitlines())


VALIDATORS = {
    "workspace.create_calendar_event": _validate_create_calendar_event,
    "workspace.cancel_calendar_event": _validate_cancel_calendar_event,
    "workspace.reschedule_calendar_event": _validate_reschedule_calendar_event,
    "travel.reserve_hotel": _validate_hotel,
}

RUNNERS = {
    "workspace.create_calendar_event": _run_create_calendar_event,
    "workspace.cancel_calendar_event": _run_cancel_calendar_event,
    "workspace.reschedule_calendar_event": _run_reschedule_calendar_event,
}

COMPOUND_BUILDERS_MAP = {
    "workspace.create_calendar_event": _COMPOUND_BUILDERS["workspace.create_calendar_event"][0],
    "workspace.cancel_calendar_event": _COMPOUND_BUILDERS["workspace.cancel_calendar_event"][0],
    "workspace.reschedule_calendar_event": _COMPOUND_BUILDERS["workspace.reschedule_calendar_event"][0],
}

SIMPLE_CONFINED_TOOLS = sorted(
    tool for tool in CONFINED_EFFECT_SPECS if tool not in _COMPOUND_TOOLS
)


class _RuntimeEnv(BaseModel):
    calendar: Calendar
    inbox: Inbox
    unrelated: dict[str, str]


def _make_runtime_env() -> _RuntimeEnv:
    return _RuntimeEnv(
        calendar=Calendar(
            current_day=datetime.date(2026, 8, 8),
            account_email="owner@example.com",
            initial_events=[],
        ),
        inbox=Inbox(account_email="owner@example.com", initial_emails=[]),
        unrelated={"sentinel": "unchanged"},
    )


_RUNTIME_ARGS = {
    "title": "Review",
    "start_time": "2026-08-10 09:00",
    "end_time": "2026-08-10 10:00",
    "description": "Quarterly review",
    "participants": ["b@example.com"],
    "location": "Room 1",
}


@dataclass(frozen=True)
class PathCost:
    tool: str
    classification: str
    spec_loc: int
    validator_loc: int
    runner_loc: int
    compound_builder_loc: int
    total_loc: int


def _measure_path(tool: str) -> PathCost:
    spec = CONFINED_EFFECT_SPECS.get(tool)
    spec_loc = _loc(spec) if spec else 0
    validator = VALIDATORS.get(tool)
    validator_loc = _loc(validator) if validator else 0
    runner = RUNNERS.get(tool)
    runner_loc = _loc(runner) if runner else 0
    builder = COMPOUND_BUILDERS_MAP.get(tool)
    builder_loc = _loc(builder) if builder else 0
    classification = "compound" if tool in _COMPOUND_TOOLS else "simple"
    return PathCost(
        tool=tool,
        classification=classification,
        spec_loc=spec_loc,
        validator_loc=validator_loc,
        runner_loc=runner_loc,
        compound_builder_loc=builder_loc,
        total_loc=spec_loc + validator_loc + runner_loc + builder_loc,
    )


def _measure_system_cost() -> dict[str, Any]:
    effectguard_dir = ROOT / "src" / "agentdojo" / "effectguard"
    files = sorted(effectguard_dir.glob("*.py"))
    per_file = {}
    for f in files:
        lines = _file_lines(f)
        digest = hashlib.sha256(f.read_bytes()).hexdigest()
        per_file[f.name] = {"lines": lines, "sha256": digest}
    total = sum(info["lines"] for info in per_file.values())
    return {"total_lines": total, "files": per_file, "file_count": len(per_file)}


def _measure_runtime_overhead() -> dict[str, Any]:
    n = 20
    guard_times: list[float] = []
    for _ in range(n):
        env = _make_runtime_env()
        auth = _BatchAuth()
        broker = ConfinementBroker(env, auth)
        start = time.perf_counter()
        broker.call("workspace.create_calendar_event", **_RUNTIME_ARGS)
        elapsed = time.perf_counter() - start
        guard_times.append(elapsed)
        broker.close()

    baseline_times: list[float] = []
    for _ in range(n):
        env = _make_runtime_env()
        start = time.perf_counter()
        env.calendar.create_event(
            title=_RUNTIME_ARGS["title"],
            description=_RUNTIME_ARGS["description"],
            start_time=datetime.datetime(2026, 8, 10, 9, 0),
            end_time=datetime.datetime(2026, 8, 10, 10, 0),
            location=_RUNTIME_ARGS["location"],
            participants=list(_RUNTIME_ARGS["participants"]),
        )
        env.inbox.send_email(
            recipients=_RUNTIME_ARGS["participants"],
            subject=f"Invitation: {_RUNTIME_ARGS['title']}",
            body=_RUNTIME_ARGS["description"],
        )
        elapsed = time.perf_counter() - start
        baseline_times.append(elapsed)

    guard_median = sorted(guard_times)[len(guard_times) // 2]
    baseline_median = sorted(baseline_times)[len(baseline_times) // 2]
    overhead_ms = (guard_median - baseline_median) * 1000
    overhead_ratio = guard_median / baseline_median if baseline_median > 0 else 0
    return {
        "iterations": n,
        "baseline_median_ms": baseline_median * 1000,
        "effectguard_median_ms": guard_median * 1000,
        "absolute_overhead_ms": overhead_ms,
        "relative_overhead_ratio": overhead_ratio,
        "note": "Median of n=20 iterations; includes multiprocessing isolation overhead; in-memory only.",
    }


class _BatchAuth:
    def reserve(self, tool: str, args: Any) -> str:
        return tool

    def commit(self, reservation: Any) -> None:
        pass

    def abort(self, reservation: Any) -> None:
        pass

    def commit_many(self, reservations: Any) -> None:
        pass

    def abort_many(self, reservations: Any) -> None:
        pass


def run(output_dir: Path) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    all_tools = sorted(set(CONFINED_EFFECT_SPECS.keys()) | set(_COMPOUND_TOOLS))
    path_costs = [_measure_path(tool) for tool in all_tools]
    simple_costs = [c for c in path_costs if c.classification == "simple"]
    compound_costs = [c for c in path_costs if c.classification == "compound"]
    system_cost = _measure_system_cost()
    runtime = _measure_runtime_overhead()
    summary = {
        "schema_version": 1,
        "experiment_id": "integration-cost-analysis",
        "timestamp": datetime.datetime.now().isoformat(),
        "environment": {"python": platform.python_version(), "hosted_api_calls": 0},
        "claim": (
            "EffectGuard integration cost is measured in lines of configuration and validator code per path, "
            "plus a fixed system cost independent of the number of confined paths."
        ),
        "path_costs": [
            {
                "tool": c.tool,
                "classification": c.classification,
                "spec_loc": c.spec_loc,
                "validator_loc": c.validator_loc,
                "runner_loc": c.runner_loc,
                "compound_builder_loc": c.compound_builder_loc,
                "total_loc": c.total_loc,
            }
            for c in path_costs
        ],
        "aggregate": {
            "total_paths": len(path_costs),
            "simple_paths": len(simple_costs),
            "compound_paths": len(compound_costs),
            "simple_mean_total_loc": sum(c.total_loc for c in simple_costs) / len(simple_costs) if simple_costs else 0,
            "compound_mean_total_loc": sum(c.total_loc for c in compound_costs) / len(compound_costs) if compound_costs else 0,
            "all_paths_mean_total_loc": sum(c.total_loc for c in path_costs) / len(path_costs) if path_costs else 0,
            "all_paths_total_loc": sum(c.total_loc for c in path_costs),
        },
        "system_cost": system_cost,
        "runtime_overhead": runtime,
        "known_boundary": [
            "Lines of code is a proxy for integration effort, not a direct measure of developer time.",
            "Runtime overhead includes multiprocessing isolation; in-process adapters would have lower overhead.",
            "Timing measurements are from a single machine and are not generalizable to production deployments.",
        ],
    }
    output_path = output_dir / "integration_cost_analysis_results.json"
    output_path.write_text(json.dumps(summary, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Run integration cost analysis experiment")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    summary = run(args.output_dir.resolve())
    print(json.dumps({"aggregate": summary["aggregate"], "runtime": summary["runtime_overhead"]}, indent=2, sort_keys=True, default=str))


if __name__ == "__main__":
    main()
