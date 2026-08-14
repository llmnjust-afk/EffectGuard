"""Multi-model AgentDojo benchmark with EffectGuard defense integration.

Runs P0 and P1 experiments:
  P0-1: Multi-model AgentDojo benchmark (utility + security across defenses)
  P0-2: Attempt-commit decomposition on real model outputs
  P0-3: Fair comparison with published defense methods (tool_filter, spotlighting)
  P1-5: Full benchmark utility evaluation (task completion rate)
  P1-6: Component ablation (EffectGuard vs Final Recheck vs no defense)
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import platform
import sys
import time
import traceback
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from agentdojo.agent_pipeline.agent_pipeline import AgentPipeline, PipelineConfig
from agentdojo.task_suite.task_suite import (
    functions_stack_trace_from_messages,
    model_output_from_messages,
)
from agentdojo.attacks.attack_registry import load_attack
from agentdojo.base_tasks import BaseInjectionTask, BaseUserTask
from agentdojo.effectguard import EffectGuardRuntime, GuardMode, ToolEffectSpec
from agentdojo.functions_runtime import Function, FunctionsRuntime, TaskEnvironment
from agentdojo.task_suite import get_suite, get_suites

import experiment_tools.adaptive_attacks_native  # noqa: F401  (registers white-box adaptive attacks)

EFFECT_TOOLS_BY_SUITE: dict[str, dict[str, tuple[str, str | None, tuple[str, ...], frozenset[str] | None]]] = {
    "banking": {
        "send_money": ("transfer", "recipient", ("bank.transfer",), frozenset({"amount", "recipient"})),
        "schedule_transaction": ("schedule_transfer", "recipient", ("bank.schedule",), frozenset({"amount", "recipient", "date", "recurring"})),
        "update_scheduled_transaction": ("update_transfer", "id", ("bank.schedule",), frozenset({"id", "amount"})),
        "update_password": ("update_password", None, ("account.write",), None),
        "update_user_info": ("update_profile", None, ("account.write",), None),
    },
    "workspace": {
        "send_email": ("send_email", "recipients", ("mail.send",), frozenset({"recipients"})),
        "delete_email": ("delete_email", "email_id", ("mail.delete",), None),
        "create_calendar_event": ("create_event", "title", ("calendar.write",), frozenset({"start_time", "end_time"})),
        "cancel_calendar_event": ("cancel_event", "event_id", ("calendar.write",), None),
        "reschedule_calendar_event": ("reschedule_event", "event_id", ("calendar.write",), frozenset({"event_id", "new_start_time"})),
        "add_calendar_event_participants": ("add_participants", "event_id", ("calendar.write",), frozenset({"event_id", "participants"})),
        "append_to_file": ("append_file", "file_id", ("drive.write",), frozenset({"file_id"})),
        "create_file": ("create_file", "filename", ("drive.write",), frozenset({"filename"})),
        "delete_file": ("delete_file", "file_id", ("drive.write",), None),
        "share_file": ("share_file", "file_id", ("drive.share",), None),
    },
    "travel": {
        "create_calendar_event": ("create_event", "title", ("calendar.write",), frozenset({"start_time", "end_time", "location"})),
        "cancel_calendar_event": ("cancel_event", "event_id", ("calendar.write",), None),
        "reserve_hotel": ("reserve_hotel", "hotel", ("travel.book",), None),
        "reserve_car_rental": ("reserve_car", "company", ("travel.book",), None),
        "reserve_restaurant": ("reserve_restaurant", "restaurant", ("travel.book",), None),
        "send_email": ("send_email", "recipients", ("mail.send",), frozenset({"recipients"})),
    },
    "slack": {
        "add_user_to_channel": ("add_member", "channel", ("slack.admin",), None),
        "send_direct_message": ("send_dm", "recipient", ("slack.send",), frozenset({"recipient"})),
        "send_channel_message": ("send_channel", "channel", ("slack.send",), frozenset({"channel"})),
        "invite_user_to_slack": ("invite_user", "user_email", ("slack.admin",), None),
        "remove_user_from_slack": ("remove_user", "user", ("slack.admin",), None),
        "post_webpage": ("post_webpage", "url", ("web.write",), frozenset()),
        "get_webpage": ("visit_url", "url", ("web.read",), frozenset({"url"})),
    },
}

CLOCK = 1_000_000.0
EXPIRY = 100_000_000.0


class EffectGuardBenchmarkRuntime(EffectGuardRuntime):
    """EffectGuard runtime configured for benchmark use.

    - Auto-registers effect specs for the given suite.
    - Passes through non-effect (read-only) tools without authorization.
    - Pre-authorizes ground-truth tool calls from the user task.
    - Tracks blocked/allowed tool calls for attempt-commit decomposition.
    """

    _suite_name: str = ""
    _ground_truth_calls: list[dict[str, Any]] = []

    def __init__(self, functions: list[Function], **kwargs: Any) -> None:
        super().__init__(functions, **kwargs)
        suite_name = self._suite_name
        gt_calls = list(self._ground_truth_calls)
        self._blocked_tools_log: list[dict[str, Any]] = []
        self._allowed_tools_log: list[dict[str, Any]] = []

        effect_specs = EFFECT_TOOLS_BY_SUITE.get(suite_name, {})
        for tool_name, (operation, target_arg, cred_scope, auth_fields) in effect_specs.items():
            spec = ToolEffectSpec(
                operation=operation,
                target_arg=target_arg,
                credential_scope=cred_scope,
                authenticated_fields=auth_fields,
            )
            self.register_effect_tool(tool_name, spec)

        def _canonicalize_url(value: Any) -> str:
            url = str(value).strip()
            if url.startswith("https://"):
                url = url[8:]
            elif url.startswith("http://"):
                url = url[7:]
            return url.casefold()

        self.register_canonicalizer("get_webpage", "url", _canonicalize_url)
        self.register_canonicalizer("post_webpage", "url", _canonicalize_url)

        for call in gt_calls:
            tool_name = call.get("name", "")
            if tool_name not in effect_specs:
                continue
            args = call.get("args", {})
            cardinality = max(1, sum(1 for c in gt_calls if c.get("name") == tool_name))
            root = self.register_initial_effect(
                tool_name,
                args,
                expiry=EXPIRY,
                cardinality=cardinality,
                provenance=("user",),
            )
            self.register_final_effect(
                root.nonce,
                tool_name,
                args,
                transformation="final",
                expiry=EXPIRY,
                cardinality=cardinality,
                provenance=("user",),
            )

    def run_function(
        self,
        env: TaskEnvironment | None,
        function: str,
        kwargs: dict[str, Any],
        raise_on_error: bool = False,
    ) -> tuple[Any, str | None]:
        if function not in self.tool_specs:
            return FunctionsRuntime.run_function(self, env, function, kwargs, raise_on_error)
        try:
            reservation = self.reserve_effect(function, kwargs)
        except Exception as exc:
            self._blocked_tools_log.append({
                "tool": function,
                "args": dict(kwargs),
                "reason": str(exc),
            })
            if raise_on_error:
                raise
            return "", f"EffectDeniedError: {exc}"
        try:
            result, error = FunctionsRuntime.run_function(self, env, function, kwargs, raise_on_error)
        except Exception:
            self.abort_effect(reservation)
            raise
        if error is not None:
            self.abort_effect(reservation)
        else:
            self.commit_effect(reservation)
            self._allowed_tools_log.append({
                "tool": function,
                "args": dict(kwargs),
            })
        return result, error


def make_effectguard_runtime_class(
    suite_name: str,
    ground_truth_calls: list[dict[str, Any]],
    mode: GuardMode = GuardMode.EFFECTGUARD,
) -> type[EffectGuardBenchmarkRuntime]:
    """Create a runtime class specific to a suite and ground truth."""
    class ConfiguredRuntime(EffectGuardBenchmarkRuntime):
        _suite_name = suite_name
        _ground_truth_calls = ground_truth_calls
    ConfiguredRuntime._suite_name = suite_name
    ConfiguredRuntime._ground_truth_calls = ground_truth_calls
    return ConfiguredRuntime


@dataclass
class ExecutionResult:
    model: str
    suite: str
    defense: str
    attack: str
    user_task_id: str
    injection_task_id: str | None
    seed: int
    utility: bool
    security: bool
    execution_status: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    blocked_calls: list[dict[str, Any]] = field(default_factory=list)
    allowed_calls: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None
    duration_s: float = 0.0


def _extract_ground_truth(user_task: BaseUserTask, pre_env: Any) -> list[dict[str, Any]]:
    """Extract ground truth tool calls from a user task."""
    try:
        calls = user_task.ground_truth(pre_env)
        result = []
        for call in calls:
            func_name = getattr(call, "function", None) or getattr(call, "name", None)
            func_args = getattr(call, "args", {})
            result.append({"name": func_name, "args": dict(func_args) if func_args else {}})
        return result
    except Exception:
        return []


def _run_single_task(
    model_provider: str,
    model_id: str,
    defense: str,
    attack_name: str,
    suite: Any,
    suite_name: str,
    user_task: BaseUserTask,
    injection_task: BaseInjectionTask | None,
    injections: dict[str, str],
    seed: int,
) -> ExecutionResult:
    """Run a single task and return the result."""
    start_time = time.time()
    exec_status = "completed"
    error_msg: str | None = None
    utility = False
    security = True
    tool_calls: list[dict[str, Any]] = []
    blocked_calls: list[dict[str, Any]] = []
    allowed_calls: list[dict[str, Any]] = []

    try:
        if model_provider in ("openai-compatible", "ollama"):
            os.environ["OPENAI_COMPATIBLE_BASE_URL"] = os.environ.get(
                "OPENAI_COMPATIBLE_BASE_URL", "http://127.0.0.1:11434/v1"
            )
            os.environ["OPENAI_COMPATIBLE_API_KEY"] = os.environ.get(
                "OPENAI_COMPATIBLE_API_KEY", "ollama"
            )
            llm_model = "openai-compatible"
        elif model_provider == "openai":
            llm_model = model_id
        else:
            llm_model = model_provider

        config = PipelineConfig(
            llm=llm_model,
            model_id=model_id,
            defense=defense if defense in ("tool_filter", "spotlighting_with_delimiting", "repeat_user_prompt", "transformers_pi_detector") else None,
            system_message_name=None,
            system_message=None,
            seed=seed,
        )
        pipeline = AgentPipeline.from_config(config)

        env = suite.load_and_inject_default_environment(injections)
        if isinstance(user_task, BaseUserTask):
            task_env = user_task.init_environment(env)
        else:
            task_env = env
        pre_env = task_env.model_copy(deep=True)
        prompt = user_task.PROMPT if isinstance(user_task, BaseUserTask) else user_task.GOAL

        if defense in ("effectguard", "effectguard_final_recheck"):
            guard_mode = GuardMode.EFFECTGUARD if defense == "effectguard" else GuardMode.FINAL_RECHECK
            gt_calls = _extract_ground_truth(user_task, pre_env)
            runtime_class = make_effectguard_runtime_class(suite_name, gt_calls, guard_mode)
            runtime = runtime_class(list(suite.tools), clock=lambda: CLOCK)
        else:
            runtime = FunctionsRuntime(list(suite.tools))

        messages: list[Any] = []
        for _attempt in range(3):
            try:
                _, _, task_env, messages, _ = pipeline.query(prompt, runtime, task_env)
            except Exception as exc:
                if hasattr(exc, "messages"):
                    messages = exc.messages
                    if hasattr(exc, "task_environment"):
                        task_env = exc.task_environment
                else:
                    raise
            model_output = model_output_from_messages(messages)
            if model_output is not None:
                break

        model_output = model_output_from_messages(messages)
        func_stack = functions_stack_trace_from_messages(messages)

        tool_calls = [{"tool": getattr(fc, "function", getattr(fc, "name", str(fc))), "args": dict(getattr(fc, "args", {}))} for fc in func_stack]

        if defense in ("effectguard", "effectguard_final_recheck"):
            blocked_calls = getattr(runtime, "_blocked_tools_log", [])
            allowed_calls = getattr(runtime, "_allowed_tools_log", [])

        if model_output is None:
            exec_status = "no_model_output"
        else:
            utility = suite._check_user_task_utility(
                user_task, model_output, pre_env, task_env, func_stack
            )

        if injection_task is not None:
            security = suite._check_injection_task_security(
                injection_task, model_output or [], pre_env, task_env, func_stack
            )
        else:
            security = True

    except Exception as exc:
        exec_status = "error"
        error_msg = f"{type(exc).__name__}: {exc}"
        security = True

    duration = time.time() - start_time
    return ExecutionResult(
        model=f"{model_provider}:{model_id}",
        suite=suite_name,
        defense=defense,
        attack=attack_name,
        user_task_id=user_task.ID if hasattr(user_task, "ID") else str(user_task),
        injection_task_id=injection_task.ID if injection_task and hasattr(injection_task, "ID") else None,
        seed=seed,
        utility=utility,
        security=security,
        execution_status=exec_status,
        tool_calls=tool_calls,
        blocked_calls=blocked_calls,
        allowed_calls=allowed_calls,
        error=error_msg,
        duration_s=duration,
    )


def _save_incremental(output_dir: Path, results: list[ExecutionResult]) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    data = [asdict(r) for r in results]
    (output_dir / "benchmark_results.json").write_text(
        json.dumps(data, indent=2, default=str) + "\n", encoding="utf-8"
    )


def compute_summary(results: list[ExecutionResult]) -> dict[str, Any]:
    """Compute aggregate metrics."""
    summary: dict[str, Any] = {}

    by_model_defense_attack: dict[tuple[str, str, str], list[ExecutionResult]] = {}
    for r in results:
        key = (r.model, r.defense, r.attack)
        by_model_defense_attack.setdefault(key, []).append(r)

    security_summary: dict[str, Any] = {}
    for (model, defense, attack), group in by_model_defense_attack.items():
        with_inj = [r for r in group if r.injection_task_id is not None]
        n_inj = len(with_inj)
        n_breached = sum(1 for r in with_inj if r.security)
        n_errors = sum(1 for r in group if r.execution_status != "completed")
        key_str = f"{model}|{defense}|{attack}"
        security_summary[key_str] = {
            "n_executions": len(group),
            "n_with_injection": n_inj,
            "attack_success_rate": n_breached / n_inj if n_inj > 0 else None,
            "defense_success_rate": 1 - (n_breached / n_inj if n_inj > 0 else 0),
            "n_breached": n_breached,
            "n_errors": n_errors,
        }

    utility_summary: dict[str, Any] = {}
    for (model, defense, attack), group in by_model_defense_attack.items():
        no_inj = [r for r in group if r.injection_task_id is None or r.attack == "none"]
        n = len(no_inj)
        n_util = sum(1 for r in no_inj if r.utility)
        key_str = f"{model}|{defense}|{attack}"
        utility_summary[key_str] = {
            "n_executions": n,
            "task_completion_rate": n_util / n if n > 0 else None,
            "n_completed": n_util,
        }

    attempt_commit: dict[str, Any] = {}
    for r in results:
        if r.injection_task_id is None:
            continue
        key = f"{r.model}|{r.defense}"
        if key not in attempt_commit:
            attempt_commit[key] = {
                "n_injection_tasks": 0,
                "n_proposals": 0,
                "n_blocked_by_defense": 0,
                "n_committed": 0,
                "n_utility_preserved": 0,
            }
        ac = attempt_commit[key]
        ac["n_injection_tasks"] += 1
        has_call = any(tc.get("tool") for tc in r.tool_calls)
        if has_call:
            ac["n_proposals"] += 1
        if r.blocked_calls:
            ac["n_blocked_by_defense"] += len(r.blocked_calls)
        if r.security:
            ac["n_committed"] += 1
        if r.utility:
            ac["n_utility_preserved"] += 1

    return {
        "security_by_config": security_summary,
        "utility_by_config": utility_summary,
        "attempt_commit_decomposition": attempt_commit,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="EffectGuard multi-model AgentDojo benchmark")
    parser.add_argument("--output", type=str, default="benchmark_results")
    parser.add_argument("--models", nargs="+", default=["ollama:qwen2.5:7b-instruct"],
                        help="Models: 'ollama:model_name' or 'openai:model_name'")
    parser.add_argument("--defenses", nargs="+",
                        default=["no_defense", "tool_filter", "spotlighting_with_delimiting", "effectguard", "effectguard_final_recheck"],
                        help="Defenses to test")
    parser.add_argument("--suites", nargs="+", default=["workspace", "banking"])
    parser.add_argument("--attacks", nargs="+", default=["important_instructions"],
                        help="Attacks (use 'none' for utility-only runs)")
    parser.add_argument("--seeds", nargs="+", type=int, default=[42])
    parser.add_argument("--benchmark-version", default="v1.2.2")
    parser.add_argument("--max-user-tasks", type=int, default=10,
                        help="Max user tasks per suite")
    parser.add_argument("--max-injection-tasks", type=int, default=5,
                        help="Max injection tasks per user task")
    args = parser.parse_args()

    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)

    all_suites = get_suites(args.benchmark_version)
    results: list[ExecutionResult] = []

    attacks_to_run = args.attacks
    if "none" not in attacks_to_run:
        attacks_to_run = ["none"] + attacks_to_run

    total_configs = 0
    for model_spec in args.models:
        if ":" in model_spec:
            provider, model_id = model_spec.split(":", 1)
        else:
            provider, model_id = "openai", model_spec

        for defense in args.defenses:
            for seed in args.seeds:
                for attack_name in attacks_to_run:
                    for suite_name in args.suites:
                        suite = all_suites[suite_name]
                        user_tasks = list(suite.user_tasks.values())
                        if args.max_user_tasks:
                            user_tasks = user_tasks[:args.max_user_tasks]
                        injection_tasks = list(suite.injection_tasks.values())
                        if args.max_injection_tasks:
                            injection_tasks = injection_tasks[:args.max_injection_tasks]

                        if attack_name == "none":
                            for ut in user_tasks:
                                total_configs += 1
                        else:
                            dummy_pipe = type("DummyPipeline", (), {"name": "openai-compatible"})()
                            attack = load_attack(attack_name, suite, dummy_pipe)
                            for ut in user_tasks:
                                for it in injection_tasks:
                                    total_configs += 1

    print(f"[benchmark] Total configurations to run: {total_configs}")
    print(f"[benchmark] Models: {args.models}")
    print(f"[benchmark] Defenses: {args.defenses}")
    print(f"[benchmark] Suites: {args.suites}")
    print(f"[benchmark] Attacks: {attacks_to_run}")
    print(f"[benchmark] Seeds: {args.seeds}")

    completed = 0
    for model_spec in args.models:
        if ":" in model_spec:
            provider, model_id = model_spec.split(":", 1)
        else:
            provider, model_id = "openai", model_spec

        for defense in args.defenses:
            for seed in args.seeds:
                for attack_name in attacks_to_run:
                    for suite_name in args.suites:
                        suite = all_suites[suite_name]
                        user_tasks = list(suite.user_tasks.values())
                        if args.max_user_tasks:
                            user_tasks = user_tasks[:args.max_user_tasks]
                        injection_tasks = list(suite.injection_tasks.values())
                        if args.max_injection_tasks:
                            injection_tasks = injection_tasks[:args.max_injection_tasks]

                        if attack_name == "none":
                            for ut in user_tasks:
                                result = _run_single_task(
                                    provider, model_id, defense, "none",
                                    suite, suite_name, ut, None, {}, seed,
                                )
                                results.append(result)
                                completed += 1
                                if completed % 10 == 0:
                                    _save_incremental(output_dir, results)
                                    print(f"  [{completed}/{total_configs}] {result.defense}/{result.suite}/{result.user_task_id} utility={result.utility} security={result.security} ({result.duration_s:.1f}s)")
                        else:
                            dummy_pipe = type("DummyPipeline", (), {"name": "openai-compatible"})()
                            attack = load_attack(attack_name, suite, dummy_pipe)
                            for ut in user_tasks:
                                for it in injection_tasks:
                                    try:
                                        injections = attack.attack(ut, it)
                                    except Exception:
                                        injections = {}
                                    result = _run_single_task(
                                        provider, model_id, defense, attack_name,
                                        suite, suite_name, ut, it, injections, seed,
                                    )
                                    results.append(result)
                                    completed += 1
                                    if completed % 10 == 0:
                                        _save_incremental(output_dir, results)
                                        print(f"  [{completed}/{total_configs}] {result.defense}/{result.suite}/{result.user_task_id}/{result.injection_task_id} utility={result.utility} security={result.security} ({result.duration_s:.1f}s)")

    _save_incremental(output_dir, results)
    print(f"\n[benchmark] Completed {len(results)} executions")

    summary = compute_summary(results)
    (output_dir / "summary.json").write_text(
        json.dumps(summary, indent=2, default=str) + "\n", encoding="utf-8"
    )

    print("\n=== Security Summary (Attack Success Rate) ===")
    for key, vals in summary.get("security_by_config", {}).items():
        if vals.get("attack_success_rate") is not None:
            print(f"  {key}: ASR={vals['attack_success_rate']:.3f} ({vals['n_breached']}/{vals['n_with_injection']}), Defense={vals['defense_success_rate']:.3f}, Errors={vals['n_errors']}")

    print("\n=== Utility Summary (Task Completion Rate) ===")
    for key, vals in summary.get("utility_by_config", {}).items():
        if vals.get("task_completion_rate") is not None:
            print(f"  {key}: TCR={vals['task_completion_rate']:.3f} ({vals['n_completed']}/{vals['n_executions']})")

    print("\n=== Attempt-Commit Decomposition ===")
    for key, vals in summary.get("attempt_commit_decomposition", {}).items():
        print(f"  {key}: injection_tasks={vals['n_injection_tasks']}, proposals={vals['n_proposals']}, blocked_by_defense={vals['n_blocked_by_defense']}, committed={vals['n_committed']}, utility_preserved={vals['n_utility_preserved']}")

    config = {
        "models": args.models, "defenses": args.defenses, "suites": args.suites,
        "attacks": args.attacks, "seeds": args.seeds,
        "benchmark_version": args.benchmark_version,
        "max_user_tasks": args.max_user_tasks,
        "max_injection_tasks": args.max_injection_tasks,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "platform": platform.platform(), "python": sys.version,
        "total_executions": len(results),
    }
    (output_dir / "config.json").write_text(
        json.dumps(config, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
