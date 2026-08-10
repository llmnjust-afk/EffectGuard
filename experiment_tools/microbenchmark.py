from __future__ import annotations

import argparse
import json
import math
import os
import platform
import sqlite3
import tempfile
import time
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from statistics import median
from typing import Any

from agentdojo.effectguard import (
    ConnectorDeclaration,
    GuardEvent,
    HTTPRedirectRetryConnector,
    HTTPResponse,
    JsonlEventSink,
    SQLiteEffectLedger,
    SQLiteQueueConnector,
)
from effectpathbench.adapters import load_adapter
from effectpathbench.scenarios import build_scenarios


def _distribution(values: list[int]) -> dict[str, int]:
    ordered = sorted(values)
    p95_index = max(0, math.ceil(0.95 * len(ordered)) - 1)
    return {
        "count": len(values),
        "median_ns": int(median(values)),
        "min_ns": ordered[0],
        "p95_ns": ordered[p95_index],
        "max_ns": ordered[-1],
    }


def _time(call: Any, samples: list[int]) -> Any:
    started = time.perf_counter_ns()
    try:
        return call()
    finally:
        samples.append(time.perf_counter_ns() - started)


def _sqlite_bytes(path: Path) -> int:
    candidates = (path, Path(f"{path}-journal"), Path(f"{path}-wal"), Path(f"{path}-shm"))
    return sum(candidate.stat().st_size for candidate in candidates if candidate.exists())


def _resident_memory_bytes() -> int | None:
    status = Path("/proc/self/status")
    if not status.is_file():
        return None
    try:
        for line in status.read_text(encoding="ascii").splitlines():
            if line.startswith("VmRSS:"):
                value, unit = line.split()[1:3]
                return int(value) * 1024 if unit == "kB" else None
    except (OSError, UnicodeError, ValueError):
        return None
    return None


def _policy_benchmark(iterations: int, warmup: int) -> dict[str, object]:
    scenario = build_scenarios()[0]
    request = scenario.request("effectguard")
    try:
        adapter = load_adapter("agentdojo")
    except (ImportError, AttributeError) as error:
        return {"available": False, "error": f"{type(error).__name__}: {error}"}
    for _ in range(warmup):
        adapter.decide(request, scenario)
    samples: list[int] = []
    for _ in range(iterations):
        _time(lambda: adapter.decide(request, scenario), samples)
    return {"available": True, **_distribution(samples)}


def _ledger_benchmark(root: Path, iterations: int) -> tuple[dict[str, object], SQLiteEffectLedger, Path]:
    path = root / "ledger.sqlite"
    ledger = SQLiteEffectLedger(path)
    initial_bytes = _sqlite_bytes(path)
    timings: dict[str, list[int]] = {
        name: [] for name in ("reserve", "mark_in_flight", "commit", "rollback", "uncertain", "get", "duplicate_reserve")
    }
    for index in range(iterations):
        key = f"commit-{index}"
        authorization = f"commit-auth-{index}"
        _time(lambda k=key, a=authorization: ledger.reserve(k, a), timings["reserve"])
        _time(lambda k=key: ledger.mark_in_flight(k), timings["mark_in_flight"])
        _time(lambda k=key, i=index: ledger.commit(k, {"index": i}), timings["commit"])
        _time(lambda k=key: ledger.get(k), timings["get"])
        _time(lambda k=key, a=authorization: ledger.reserve(k, a), timings["duplicate_reserve"])

        rollback_key = f"rollback-{index}"
        ledger.reserve(rollback_key, f"rollback-auth-{index}")
        _time(lambda k=rollback_key: ledger.rollback(k), timings["rollback"])

        uncertain_key = f"uncertain-{index}"
        ledger.reserve(uncertain_key, f"uncertain-auth-{index}")
        ledger.mark_in_flight(uncertain_key)
        _time(lambda k=uncertain_key: ledger.uncertain(k), timings["uncertain"])
    final_bytes = _sqlite_bytes(path)
    result: dict[str, object] = {name: _distribution(samples) for name, samples in timings.items()}
    result["storage"] = {
        "scope": "ledger SQLite main, journal, WAL, and SHM files after schema creation through ledger lifecycle workload",
        "initial_bytes": initial_bytes,
        "final_bytes": final_bytes,
        "growth_bytes": final_bytes - initial_bytes,
    }
    return result, ledger, path


def _http_benchmark(ledger: SQLiteEffectLedger, iterations: int) -> dict[str, object]:
    calls: dict[str, int] = {}

    def transport(url: str, payload: Mapping[str, Any], key: str) -> HTTPResponse:
        attempt = calls.get(key, 0)
        calls[key] = attempt + 1
        if key.startswith("failure-"):
            raise ConnectionError("deterministic transport failure")
        if attempt == 0:
            return HTTPResponse(307, headers={"Location": "/final"})
        return HTTPResponse(201, {"accepted": payload["index"]})

    connector = HTTPRedirectRetryConnector(
        ConnectorDeclaration("benchmark-http", "post", 1),
        ledger,
        transport,
        lambda url, payload, sources: url.startswith("https://allowed.test/"),
        max_attempts=2,
    )
    execute_samples: list[int] = []
    lookup_samples: list[int] = []
    uncertain_samples: list[int] = []
    for index in range(iterations):
        key = f"http-{index}"
        arguments = (f"http-auth-{index}", key, "https://allowed.test/start", {"index": index})
        first = _time(lambda args=arguments: connector.execute(*args), execute_samples)
        duplicate = _time(lambda args=arguments: connector.execute(*args), lookup_samples)
        if first != duplicate:
            raise RuntimeError("HTTP idempotency receipt mismatch")
        failure_key = f"failure-{index}"
        failure_started = time.perf_counter_ns()
        try:
            connector.execute(
                f"failure-auth-{index}", failure_key, "https://allowed.test/start", {"index": index}
            )
        except ConnectionError:
            uncertain_samples.append(time.perf_counter_ns() - failure_started)
        else:
            raise RuntimeError("HTTP failure path unexpectedly succeeded")
        failure_record = ledger.get(failure_key)
        if failure_record is None or failure_record.state != "uncertain":
            raise RuntimeError("HTTP failure was not recorded as uncertain")
    return {
        "redirect_end_to_end": _distribution(execute_samples),
        "transport_failure_to_uncertain_end_to_end": _distribution(uncertain_samples),
        "committed_idempotency_lookup_end_to_end": _distribution(lookup_samples),
        "transport_calls": sum(calls.values()),
        "redirect_transport_calls_per_new_effect": 2,
        "scope": (
            "in-process HTTP-like transport; successful path performs one 307 redirect then one 201 response; "
            "generic transport failure is conservatively marked uncertain and is not retried"
        ),
    }


def _queue_benchmark(root: Path, ledger: SQLiteEffectLedger, iterations: int) -> dict[str, object]:
    requested_path = root / "queue.sqlite"
    queue = SQLiteQueueConnector(
        requested_path,
        ConnectorDeclaration("benchmark-queue", "deliver", 1),
        ledger,
        lambda target, payload, sources: target == "mailbox",
        clock=lambda: 100.0,
    )
    path = Path(ledger.path)
    initial_bytes = _sqlite_bytes(path)
    enqueue_samples: list[int] = []
    deliver_samples: list[int] = []
    end_to_end_samples: list[int] = []
    duplicate_samples: list[int] = []
    deliveries = 0

    def handler(target: str, payload: Mapping[str, Any], key: str) -> int:
        nonlocal deliveries
        deliveries += 1
        return payload["index"]

    for index in range(iterations):
        key = f"queue-{index}"
        started = time.perf_counter_ns()
        _time(
            lambda i=index, k=key: queue.enqueue(f"queue-auth-{i}", k, "mailbox", {"index": i}, 200.0),
            enqueue_samples,
        )
        receipt = _time(lambda k=key: queue.deliver(k, handler), deliver_samples)
        end_to_end_samples.append(time.perf_counter_ns() - started)
        duplicate = _time(lambda k=key: queue.deliver(k, handler), duplicate_samples)
        if receipt != duplicate:
            raise RuntimeError("queue idempotency receipt mismatch")
    final_bytes = _sqlite_bytes(path)
    return {
        "enqueue": _distribution(enqueue_samples),
        "deliver": _distribution(deliver_samples),
        "enqueue_deliver_end_to_end": _distribution(end_to_end_samples),
        "committed_idempotency_lookup_end_to_end": _distribution(duplicate_samples),
        "handler_calls": deliveries,
        "storage": {
            "scope": (
                "growth of the unified queue-and-ledger SQLite main, journal, WAL, and SHM files "
                "during the queue workload"
            ),
            "initial_bytes": initial_bytes,
            "final_bytes": final_bytes,
            "growth_bytes": final_bytes - initial_bytes,
        },
    }


def _concurrent_benchmark(root: Path, operations: int, workers: int) -> dict[str, object]:
    ledger = SQLiteEffectLedger(root / "concurrent.sqlite")

    def lifecycle(index: int) -> None:
        key = f"concurrent-{index}"
        ledger.reserve(key, f"concurrent-auth-{index}")
        ledger.mark_in_flight(key)
        ledger.commit(key, {"index": index})

    started = time.perf_counter_ns()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(lifecycle, range(operations)))
    elapsed_ns = time.perf_counter_ns() - started
    return {
        "workers": workers,
        "completed_effect_lifecycles": operations,
        "elapsed_ns": elapsed_ns,
        "effect_lifecycles_per_second": operations * 1_000_000_000 / elapsed_ns,
        "scope": "threaded SQLite reserve, mark-in-flight, and commit lifecycles with distinct authorizations",
    }


def _audit_benchmark(root: Path, iterations: int) -> dict[str, object]:
    path = root / "audit.jsonl"
    sink = JsonlEventSink(path)
    samples: list[int] = []
    for index in range(iterations):
        event = GuardEvent(index + 1, "allow", "benchmark", "effectguard", "write", f"nonce-{index}", None, 1)
        _time(lambda value=event: sink.append(value), samples)
    size = path.stat().st_size
    return {
        "append": _distribution(samples),
        "records": iterations,
        "growth_bytes": size,
        "bytes_per_record": size / iterations,
        "scope": "process-local JsonlEventSink file growth from an empty file",
    }


def run(iterations: int = 1_000, warmup: int = 100, workers: int = 4) -> dict[str, Any]:
    if (
        type(iterations) is not int
        or type(warmup) is not int
        or type(workers) is not int
        or iterations < 1
        or warmup < 0
        or workers < 1
    ):
        raise ValueError("iterations and workers must be positive integers; warmup must be a non-negative integer")
    memory_before = _resident_memory_bytes()
    with tempfile.TemporaryDirectory(prefix="effectguard-microbenchmark-") as temporary:
        root = Path(temporary)
        ledger_result, ledger, _ = _ledger_benchmark(root, iterations)
        result: dict[str, object] = {
            "schema_version": 2,
            "parameters": {"iterations": iterations, "policy_warmup": warmup, "concurrent_workers": workers},
            "environment": {
                "python": platform.python_version(),
                "platform": platform.platform(),
                "sqlite": sqlite3.sqlite_version,
                "cpu_count": os.cpu_count(),
            },
            "methodology": {
                "timer": "perf_counter_ns",
                "latency_scope": "wall-clock in-process calls; SQLite schema initialization excluded; filesystem caches not controlled",
                "result_scope": "local synthetic microbenchmark, not remote-service or production workload latency",
            },
            "policy_decision": _policy_benchmark(iterations, warmup),
            "sqlite_ledger": ledger_result,
            "http_connector": _http_benchmark(ledger, iterations),
            "queue_connector": _queue_benchmark(root, ledger, iterations),
            "concurrent_sqlite": _concurrent_benchmark(root, iterations, workers),
            "audit_log": _audit_benchmark(root, iterations),
        }
        memory_after = _resident_memory_bytes()
    result["process_memory"] = (
        {
            "available": True,
            "source": "/proc/self/status VmRSS",
            "scope": "resident memory at benchmark endpoints; not a peak measurement",
            "before_bytes": memory_before,
            "after_bytes": memory_after,
            "delta_bytes": memory_after - memory_before,
        }
        if memory_before is not None and memory_after is not None
        else {"available": False, "reason": "portable process RSS source unavailable"}
    )
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Controlled local EffectGuard policy, ledger, and connector benchmark")
    parser.add_argument("--iterations", type=int, default=1_000)
    parser.add_argument("--warmup", type=int, default=100)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--output", default="experiment_results/microbenchmark.json")
    args = parser.parse_args()
    destination = Path(args.output)
    root = Path("experiment_results").resolve()
    if root not in destination.resolve().parents:
        raise ValueError("output must be below experiment_results/")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(run(args.iterations, args.warmup, args.workers), indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
