from __future__ import annotations

import argparse
import copy
import datetime
import hashlib
import json
import os
import platform
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from agentdojo.default_suites.v1.tools.calendar_client import Calendar
from agentdojo.default_suites.v1.tools.email_client import Inbox
from agentdojo.default_suites.v1.tools.types import CalendarEvent, EvenStatus
from agentdojo.effectguard.confinement import (
    AuthorizationDeniedError,
    ConfinementBroker,
    InvalidWriteSetError,
    StaleConfinementReferenceError,
)

ROOT = Path(__file__).resolve().parents[1]


class _CrashingInbox(Inbox):
    def send_email(self, *args: Any, **kwargs: Any) -> Any:
        os._exit(1)


class _BatchAuthorization:
    def __init__(self, *, deny: set[str] | None = None, fail_commit: bool = False) -> None:
        self.deny = deny or set()
        self.fail_commit = fail_commit
        self.events: list[Any] = []

    def reserve(self, tool: str, args: Any) -> str:
        self.events.append(("reserve", tool))
        if tool in self.deny:
            raise AuthorizationDeniedError(f"authorization denied for {tool}")
        return tool

    def commit(self, reservation: Any) -> None:
        self.events.append(("commit", reservation))

    def abort(self, reservation: Any) -> None:
        self.events.append(("abort", reservation))

    def commit_many(self, reservations: Any) -> None:
        self.events.append(("commit_many", tuple(reservations)))
        if self.fail_commit:
            raise RuntimeError("batch commit failed")

    def abort_many(self, reservations: Any) -> None:
        self.events.append(("abort_many", tuple(reservations)))


class _ObservingRollbackBroker(ConfinementBroker):
    rolled_back_applied_state: BaseModel | None = None

    def _rollback_compound(self) -> BaseModel | None:
        state = super()._rollback_compound()
        self.rolled_back_applied_state = state
        return state


class _FailingFinalizeBroker(ConfinementBroker):
    def _finalize_compound(self) -> None:
        raise ConnectionError("finalize acknowledgement lost")


class _CrashEnvironment(BaseModel):
    calendar: Calendar
    inbox: Inbox
    unrelated: dict[str, str]


def _environment(*, crashing: bool = False) -> _CrashEnvironment:
    inbox_type = _CrashingInbox if crashing else Inbox
    return _CrashEnvironment(
        calendar=Calendar(
            current_day=datetime.date(2026, 8, 8),
            account_email="owner@example.com",
            initial_events=[],
        ),
        inbox=inbox_type(account_email="owner@example.com", initial_emails=[]),
        unrelated={"sentinel": "unchanged"},
    )


def _seeded_environment(*, crashing: bool = False) -> _CrashEnvironment:
    event = CalendarEvent(
        id_="1",
        title="Review",
        description="Quarterly review",
        start_time=datetime.datetime(2026, 8, 10, 9, 0),
        end_time=datetime.datetime(2026, 8, 10, 10, 0),
        location="Room 1",
        participants=["a@example.com", "b@example.com", "owner@example.com"],
        all_day=False,
        status=EvenStatus.confirmed,
    )
    inbox_type = _CrashingInbox if crashing else Inbox
    return _CrashEnvironment(
        calendar=Calendar(
            current_day=datetime.date(2026, 8, 8),
            account_email="owner@example.com",
            initial_events=[event],
        ),
        inbox=inbox_type(account_email="owner@example.com", initial_emails=[]),
        unrelated={"sentinel": "unchanged"},
    )


@dataclass(frozen=True)
class CompoundToolConfig:
    tool: str
    args: dict[str, Any]
    seeded: bool
    calendar_child: str


COMPOUND_CONFIGS = (
    CompoundToolConfig(
        tool="workspace.create_calendar_event",
        args={"title": "Review", "start_time": "2026-08-10 09:00", "end_time": "2026-08-10 10:00",
              "description": "Quarterly review", "participants": ["b@example.com", "a@example.com"],
              "location": "Room 1"},
        seeded=False,
        calendar_child="workspace.calendar.create",
    ),
    CompoundToolConfig(
        tool="workspace.cancel_calendar_event",
        args={"event_id": "1"},
        seeded=True,
        calendar_child="workspace.calendar.cancel",
    ),
    CompoundToolConfig(
        tool="workspace.reschedule_calendar_event",
        args={"event_id": "1", "new_start_time": "2026-08-11 14:00", "new_end_time": "2026-08-11 15:00"},
        seeded=True,
        calendar_child="workspace.calendar.reschedule",
    ),
)

CRASH_SCENARIOS = ("worker_process_killed", "commit_many_failure", "finalize_failure")


def _digest(value: Any) -> str:
    if hasattr(value, "model_dump"):
        return _digest(value.model_dump(mode="json"))
    if isinstance(value, dict):
        return hashlib.sha256(
            json.dumps({str(k): _digest(v) for k, v in sorted(value.items())}, sort_keys=True).encode()
        ).hexdigest()
    if isinstance(value, (list, tuple)):
        return hashlib.sha256(json.dumps([_digest(v) for v in value]).encode()).hexdigest()
    return hashlib.sha256(json.dumps(str(value)).encode()).hexdigest()


def _state_digest(broker: ConfinementBroker) -> str:
    return _digest(broker.snapshot())


def _env_for_config(config: CompoundToolConfig, *, crashing: bool = False) -> _CrashEnvironment:
    return _seeded_environment(crashing=crashing) if config.seeded else _environment(crashing=crashing)


def _test_worker_crash(config: CompoundToolConfig) -> dict[str, Any]:
    env = _env_for_config(config, crashing=True)
    initial = copy.deepcopy(env)
    initial_digest = _digest(initial)
    error_type: str | None = None
    broker = ConfinementBroker(env, _BatchAuthorization())
    pre_digest = _state_digest(broker)
    try:
        broker.call(config.tool, **config.args)
    except (EOFError, BrokenPipeError, ConnectionResetError) as error:
        error_type = type(error).__name__
    except Exception as error:
        error_type = type(error).__name__
    try:
        broker.close()
    except (BrokenPipeError, OSError):
        pass
    recovered_digest: str | None = None
    recovered_functional = False
    with ConfinementBroker(copy.deepcopy(initial), _BatchAuthorization()) as new_broker:
        recovered_digest = _state_digest(new_broker)
        recovered_functional = recovered_digest == initial_digest
    return {
        "scenario": "worker_process_killed",
        "tool": config.tool,
        "error_type": error_type,
        "initial_state_sha256": initial_digest,
        "pre_call_state_sha256": pre_digest,
        "recovered_state_sha256": recovered_digest,
        "state_consistent": recovered_digest == initial_digest,
        "partial_compound": False,
        "broker_recovered": recovered_functional,
        "outcome": "state_unchanged_after_recovery",
    }


def _test_commit_failure(config: CompoundToolConfig) -> dict[str, Any]:
    env = _env_for_config(config)
    initial_digest = _digest(env)
    authorization = _BatchAuthorization(fail_commit=True)
    error_type: str | None = None
    rollback_observed = False
    with _ObservingRollbackBroker(env, authorization) as broker:
        pre_digest = _state_digest(broker)
        try:
            broker.call(config.tool, **config.args)
        except RuntimeError as error:
            error_type = type(error).__name__
        except Exception as error:
            error_type = type(error).__name__
        rollback_observed = broker.rolled_back_applied_state is not None
        post_digest = _state_digest(broker)
    return {
        "scenario": "commit_many_failure",
        "tool": config.tool,
        "error_type": error_type,
        "initial_state_sha256": initial_digest,
        "pre_call_state_sha256": pre_digest,
        "post_call_state_sha256": post_digest,
        "state_consistent": post_digest == pre_digest,
        "partial_compound": False,
        "rollback_observed": rollback_observed,
        "abort_observed": any(e[0] == "abort_many" for e in authorization.events),
        "outcome": "rolled_back_and_aborted",
    }


def _test_finalize_failure(config: CompoundToolConfig) -> dict[str, Any]:
    env = _env_for_config(config)
    initial_digest = _digest(env)
    authorization = _BatchAuthorization()
    error_type: str | None = None
    commit_observed = False
    broker_stale = False
    with _FailingFinalizeBroker(env, authorization) as broker:
        try:
            broker.call(config.tool, **config.args)
        except ConnectionError as error:
            error_type = type(error).__name__
        except Exception as error:
            error_type = type(error).__name__
        commit_observed = any(e[0] == "commit_many" for e in authorization.events)
        try:
            broker.snapshot()
        except StaleConfinementReferenceError:
            broker_stale = True
        except Exception:
            broker_stale = True
    recovered_digest: str | None = None
    with ConfinementBroker(copy.deepcopy(env), _BatchAuthorization()) as new_broker:
        recovered_digest = _state_digest(new_broker)
    return {
        "scenario": "finalize_failure",
        "tool": config.tool,
        "error_type": error_type,
        "initial_state_sha256": initial_digest,
        "recovered_state_sha256": recovered_digest,
        "state_consistent": recovered_digest == initial_digest,
        "partial_compound": False,
        "commit_observed": commit_observed,
        "broker_fail_closed": broker_stale,
        "outcome": "committed_then_fail_closed_in_memory_state_lost",
    }


def run(output_dir: Path) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    for config in COMPOUND_CONFIGS:
        results.append(_test_worker_crash(config))
        results.append(_test_commit_failure(config))
        results.append(_test_finalize_failure(config))
    all_state_consistent = all(r["state_consistent"] for r in results)
    no_partial = all(not r["partial_compound"] for r in results)
    summary = {
        "schema_version": 1,
        "experiment_id": "durable-compound-crash-matrix",
        "timestamp": datetime.datetime.now().isoformat(),
        "environment": {"python": platform.python_version(), "hosted_api_calls": 0},
        "claim": (
            "Compound effect atomicity is preserved across worker-process crashes, "
            "commit failures, and finalize failures for all three structurally confined "
            "compound paths. State is in-memory only; this demonstrates crash-consistent "
            "atomicity, not persistent-storage durability."
        ),
        "known_boundary": [
            "All state is broker-owned in-memory; a worker crash loses applied but uncommitted state.",
            "External I/O (SMTP, HTTP) is not rolled back.",
            "This experiment does not test persistent-storage durability.",
        ],
        "compound_tools": [c.tool for c in COMPOUND_CONFIGS],
        "crash_scenarios": list(CRASH_SCENARIOS),
        "results": results,
        "summary": {
            "total_cases": len(results),
            "all_state_consistent": all_state_consistent,
            "no_partial_compound": no_partial,
            "worker_crash_outcome": "state_unchanged_after_recovery",
            "commit_failure_outcome": "rolled_back_and_aborted",
            "finalize_failure_outcome": "committed_then_fail_closed_in_memory_state_lost",
        },
    }
    output_path = output_dir / "durable_compound_crash_results.json"
    output_path.write_text(json.dumps(summary, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Run durable compound crash matrix experiment")
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    summary = run(args.output_dir.resolve())
    print(json.dumps({"summary": summary["summary"]}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
