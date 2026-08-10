from __future__ import annotations

import argparse
import json
import math
import os
import platform
import resource
import sqlite3
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path
from statistics import median
from typing import Any

from agentdojo.effectguard import (
    AuthorizationManifest,
    ConnectorDeclaration,
    Effect,
    GuardEvent,
    JsonlEventSink,
    Provenanced,
    SQLiteEffectLedger,
    SQLiteQueueConnector,
    canonicalize_value,
    provenance_of,
)


@dataclass(frozen=True)
class BenchmarkProfile:
    workers: tuple[int, ...]
    operations_per_contention_case: int
    backlog_sizes: tuple[int, ...]
    recovery_items: int
    audit_sizes: tuple[int, ...]
    lineage_depths: tuple[int, ...]
    canonical_argument_bytes: tuple[int, ...]
    provenance_label_counts: tuple[int, ...]
    dimension_samples: int


STANDARD_PROFILE = BenchmarkProfile(
    workers=(1, 2, 4, 8, 16),
    operations_per_contention_case=120,
    backlog_sizes=(100, 500, 1_000),
    recovery_items=32,
    audit_sizes=(100, 1_000, 5_000),
    lineage_depths=(1, 8, 32, 128),
    canonical_argument_bytes=(1_024, 16_384, 65_536),
    provenance_label_counts=(1, 16, 64, 256),
    dimension_samples=25,
)

INTENSIVE_PROFILE = BenchmarkProfile(
    workers=(1, 2, 4, 8, 16, 32),
    operations_per_contention_case=500,
    backlog_sizes=(100, 1_000, 5_000),
    recovery_items=128,
    audit_sizes=(1_000, 10_000, 50_000),
    lineage_depths=(1, 16, 64, 256, 1_024),
    canonical_argument_bytes=(1_024, 65_536, 262_144, 1_048_576),
    provenance_label_counts=(1, 32, 128, 512, 2_048),
    dimension_samples=100,
)


def distribution(values: list[int]) -> dict[str, int]:
    if not values:
        raise ValueError("latency distribution requires at least one sample")
    ordered = sorted(values)

    def percentile(fraction: float) -> int:
        return ordered[max(0, math.ceil(fraction * len(ordered)) - 1)]

    return {
        "count": len(values),
        "median_ns": int(median(values)),
        "p95_ns": percentile(0.95),
        "p99_ns": percentile(0.99),
    }


def _timed(call: Any, samples: list[int]) -> Any:
    started = time.perf_counter_ns()
    try:
        return call()
    finally:
        samples.append(time.perf_counter_ns() - started)


def _sqlite_bytes(path: Path) -> int:
    paths = (path, Path(f"{path}-journal"), Path(f"{path}-wal"), Path(f"{path}-shm"))
    return sum(candidate.stat().st_size for candidate in paths if candidate.exists())


def _rss_bytes() -> int | None:
    status = Path("/proc/self/status")
    if not status.is_file():
        return None
    try:
        for line in status.read_text(encoding="ascii").splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) * 1_024
    except (OSError, UnicodeError, ValueError):
        return None
    return None


def _peak_rss_bytes() -> int | None:
    try:
        value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    except (OSError, ValueError):
        return None
    return int(value if platform.system() == "Darwin" else value * 1_024)


def _storage(path: Path, initial: int) -> dict[str, int]:
    final = _sqlite_bytes(path)
    return {"initial_bytes": initial, "final_bytes": final, "growth_bytes": final - initial}


def _contention_case(root: Path, workers: int, operations: int, shared: bool) -> dict[str, Any]:
    path = root / f"contention-{workers}-{'shared' if shared else 'distinct'}.sqlite"
    ledger = SQLiteEffectLedger(path)
    initial = _sqlite_bytes(path)
    latencies: list[int] = []
    outcomes = {"commit": 0, "rollback": 0, "uncertain": 0}

    def lifecycle(index: int) -> str:
        started = time.perf_counter_ns()
        authorization = "shared-authorization" if shared else f"authorization-{index}"
        limit = operations if shared else 1
        key = f"effect-{index}"
        ledger.reserve(key, authorization, limit=limit)
        selector = index % 4
        if selector < 2:
            ledger.mark_in_flight(key)
            ledger.commit(key, {"index": index})
            outcome = "commit"
        elif selector == 2:
            ledger.rollback(key)
            outcome = "rollback"
        else:
            ledger.mark_in_flight(key)
            ledger.uncertain(key)
            outcome = "uncertain"
        latencies.append(time.perf_counter_ns() - started)
        return outcome

    started = time.perf_counter_ns()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for outcome in pool.map(lifecycle, range(operations)):
            outcomes[outcome] += 1
    elapsed = time.perf_counter_ns() - started
    return {
        "workers": workers,
        "authorization_contention": "shared" if shared else "distinct",
        "operations": operations,
        "outcomes": outcomes,
        "lifecycle_latency": distribution(latencies),
        "elapsed_ns": elapsed,
        "throughput_operations_per_second": operations * 1_000_000_000 / elapsed,
        "database": _storage(path, initial),
    }


def _contention_benchmark(root: Path, profile: BenchmarkProfile) -> list[dict[str, Any]]:
    return [
        _contention_case(root, workers, profile.operations_per_contention_case, shared)
        for workers in profile.workers
        for shared in (False, True)
    ]


def _backlog_case(root: Path, size: int) -> dict[str, Any]:
    path = root / f"backlog-{size}.sqlite"
    ledger = SQLiteEffectLedger(path)
    queue = SQLiteQueueConnector(
        path,
        ConnectorDeclaration("scalability-queue", "deliver", 1),
        ledger,
        lambda target, payload, sources: True,
        clock=lambda: 100.0,
    )
    initial = _sqlite_bytes(path)
    enqueue: list[int] = []
    deliver: list[int] = []
    enqueue_started = time.perf_counter_ns()
    for index in range(size):
        _timed(
            lambda i=index: queue.enqueue(f"auth-{i}", f"key-{i}", "mailbox", {"index": i}, 200.0),
            enqueue,
        )
    enqueue_elapsed = time.perf_counter_ns() - enqueue_started
    deliver_started = time.perf_counter_ns()
    for index in range(size):
        _timed(lambda i=index: queue.deliver(f"key-{i}", lambda target, payload, key: payload["index"]), deliver)
    deliver_elapsed = time.perf_counter_ns() - deliver_started
    return {
        "backlog_items": size,
        "enqueue_latency": distribution(enqueue),
        "delivery_latency": distribution(deliver),
        "enqueue_throughput_per_second": size * 1_000_000_000 / enqueue_elapsed,
        "delivery_throughput_per_second": size * 1_000_000_000 / deliver_elapsed,
        "database": _storage(path, initial),
    }


def _backlog_benchmark(root: Path, profile: BenchmarkProfile) -> list[dict[str, Any]]:
    return [_backlog_case(root, size) for size in profile.backlog_sizes]


def _recovery_benchmark(root: Path, items: int) -> dict[str, Any]:
    path = root / "recovery.sqlite"
    now = [10.0]
    crash_point = ["claim_after_commit"]

    def crash(point: str) -> None:
        if point == crash_point[0]:
            raise KeyboardInterrupt(point)

    ledger = SQLiteEffectLedger(path)
    queue = SQLiteQueueConnector(
        path,
        ConnectorDeclaration("recovery-queue", "deliver", 1),
        ledger,
        lambda target, payload, sources: True,
        clock=lambda: now[0],
        claim_ttl=5.0,
        crash_hook=crash,
    )
    for index in range(items):
        queue.enqueue(f"auth-{index}", f"recovery-{index}", "mailbox", {"index": index}, 30.0)
        crash_point[0] = "claim_after_commit" if index % 2 == 0 else "send_intent_after_commit"
        try:
            queue.deliver(f"recovery-{index}", lambda target, payload, key: payload["index"])
        except KeyboardInterrupt:
            pass
    del queue
    del ledger
    now[0] = 20.0
    startup: list[int] = []
    restarted_ledger = _timed(lambda: SQLiteEffectLedger(path), startup)
    restarted_queue = _timed(
        lambda: SQLiteQueueConnector(
            path,
            ConnectorDeclaration("recovery-queue", "deliver", 1),
            restarted_ledger,
            lambda target, payload, sources: True,
            clock=lambda: now[0],
            claim_ttl=5.0,
        ),
        startup,
    )
    recovery: list[int] = []
    counts = _timed(restarted_queue.recover, recovery)
    return {
        "expired_items": items,
        "expected_claimed_and_sending_each": items // 2,
        "restart_component_latency": distribution(startup),
        "total_restart_latency_ns": sum(startup),
        "recovery_scan_latency": distribution(recovery),
        "recovered": counts,
        "database_bytes": _sqlite_bytes(path),
    }


def _audit_benchmark(root: Path, profile: BenchmarkProfile) -> list[dict[str, Any]]:
    results = []
    for size in profile.audit_sizes:
        path = root / f"audit-{size}.jsonl"
        sink = JsonlEventSink(path)
        latencies: list[int] = []
        started = time.perf_counter_ns()
        for index in range(size):
            event = GuardEvent(index + 1, "allow", "scalability", "effectguard", "write", f"n-{index}", None, 1)
            _timed(lambda value=event: sink.append(value), latencies)
        elapsed = time.perf_counter_ns() - started
        byte_count = path.stat().st_size
        results.append(
            {
                "records": size,
                "append_latency": distribution(latencies),
                "throughput_records_per_second": size * 1_000_000_000 / elapsed,
                "growth_bytes": byte_count,
                "bytes_per_record": byte_count / size,
            }
        )
    return results


def _effect(nonce: str, parent: str | None = None, attempt: int = 1) -> Effect:
    return Effect(
        principal="benchmark",
        session="scalability",
        tool="write",
        operation="write",
        target="target",
        canonical_args={"value": "x"},
        credential_scope=("write",),
        cardinality=1,
        policy_version="1",
        provenance=("user",),
        attempt=attempt,
        parent=parent,
        expiry=10_000.0,
        nonce=nonce,
        transformation="initial" if parent is None else "benchmark",
    )


def _lineage_case(depth: int, samples: int) -> dict[str, Any]:
    manifest = AuthorizationManifest(_lineage_key=b"scalability-benchmark-key-32byt")
    current = manifest.add_authorization(_effect("lineage-0"))
    build: list[int] = []
    for level in range(1, depth):
        child = replace(current, nonce=f"lineage-{level}", parent=current.nonce, attempt=level + 1)
        current = _timed(lambda value=child: manifest.add_transformation(value), build)
    root_lookup: list[int] = []
    for _ in range(samples):
        root = _timed(lambda: manifest.root(current), root_lookup)
        if root.nonce != "lineage-0":
            raise RuntimeError("lineage root mismatch")
    return {
        "depth": depth,
        "transformations": depth - 1,
        "add_transformation_latency": distribution(build) if build else None,
        "root_lookup_latency": distribution(root_lookup),
    }


def _dimension_benchmarks(profile: BenchmarkProfile) -> dict[str, Any]:
    lineage = [_lineage_case(depth, profile.dimension_samples) for depth in profile.lineage_depths]
    canonical = []
    for size in profile.canonical_argument_bytes:
        value = {"payload": "x" * size, "metadata": [1, 2, 3]}
        latencies: list[int] = []
        for _ in range(profile.dimension_samples):
            _timed(lambda: canonicalize_value(value), latencies)
        canonical.append({"requested_payload_bytes": size, "latency": distribution(latencies)})
    provenance = []
    for count in profile.provenance_label_counts:
        value = Provenanced("value", frozenset(f"source-{index}" for index in range(count)))
        latencies = []
        for _ in range(profile.dimension_samples):
            labels = _timed(lambda: provenance_of(value), latencies)
            if len(labels) != count:
                raise RuntimeError("provenance label count mismatch")
        provenance.append({"labels": count, "latency": distribution(latencies)})
    return {"manifest_lineage": lineage, "canonical_argument_size": canonical, "provenance_label_count": provenance}


def run(profile: BenchmarkProfile = STANDARD_PROFILE, *, intensive: bool = False) -> dict[str, Any]:
    if not profile.workers or any(type(value) is not int or value < 1 for value in profile.workers):
        raise ValueError("workers must be positive integers")
    started = time.perf_counter_ns()
    rss_before = _rss_bytes()
    peak_before = _peak_rss_bytes()
    with tempfile.TemporaryDirectory(prefix="effectguard-scalability-") as temporary:
        root = Path(temporary)
        result: dict[str, Any] = {
            "schema_version": 1,
            "profile": "intensive" if intensive else "standard",
            "parameters": {
                "workers": profile.workers,
                "operations_per_contention_case": profile.operations_per_contention_case,
                "backlog_sizes": profile.backlog_sizes,
                "recovery_items": profile.recovery_items,
                "audit_sizes": profile.audit_sizes,
                "lineage_depths": profile.lineage_depths,
                "canonical_argument_bytes": profile.canonical_argument_bytes,
                "provenance_label_counts": profile.provenance_label_counts,
                "dimension_samples": profile.dimension_samples,
            },
            "environment": {
                "python": platform.python_version(),
                "platform": platform.platform(),
                "sqlite": sqlite3.sqlite_version,
                "cpu_count": os.cpu_count(),
            },
            "methodology": {
                "timer": "perf_counter_ns wall-clock",
                "percentiles": "nearest-rank p95 and p99; median is statistics.median truncated to integer nanoseconds",
                "reproducibility": "deterministic operation order, keys, payloads, and 50/25/25 commit/rollback/uncertain mix",
                "contention": "threads share one WAL SQLite database; shared cases reuse one authorization budget, distinct cases use one authorization per effect",
                "queue": "each scale enqueues the complete backlog before sequential delivery; schema initialization is excluded from growth",
                "recovery": "half the messages crash after durable claim and half after durable send intent; the clock advances beyond claim TTL before reopening and recovery",
                "storage": "SQLite main, WAL, SHM, and rollback-journal bytes where applicable; audit growth starts from an empty JSONL file",
                "scope": "local synthetic benchmark; excludes agentdojo_api_smoke, network APIs, credentials, and secrets",
                "caveats": "filesystem caches and host load are uncontrolled; peak RSS is process-lifetime high-water mark when available",
            },
            "authorization_contention": _contention_benchmark(root, profile),
            "queue_backlog": _backlog_benchmark(root, profile),
            "restart_recovery": _recovery_benchmark(root, profile.recovery_items),
            "audit_growth": _audit_benchmark(root, profile),
            "scaling_dimensions": _dimension_benchmarks(profile),
        }
        rss_after = _rss_bytes()
        peak_after = _peak_rss_bytes()
    result["elapsed_ns"] = time.perf_counter_ns() - started
    peak_consistent = peak_after is not None and all(
        value is None or peak_after >= value for value in (rss_before, rss_after)
    )
    result["process_memory"] = {
        "endpoint_rss_available": rss_before is not None and rss_after is not None,
        "rss_before_bytes": rss_before,
        "rss_after_bytes": rss_after,
        "rss_delta_bytes": None if rss_before is None or rss_after is None else rss_after - rss_before,
        "peak_rss_available": peak_consistent,
        "peak_rss_before_bytes": peak_before,
        "peak_rss_after_bytes": peak_after if peak_consistent else None,
        "peak_source": "getrusage(RUSAGE_SELF).ru_maxrss",
        "peak_unavailable_reason": None
        if peak_consistent
        else "source unavailable or reported a value below sampled endpoint RSS",
    }
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Reproducible local EffectGuard scalability benchmark")
    parser.add_argument("--intensive", action="store_true", help="include 32 workers and larger practical scales")
    parser.add_argument("--output", default="experiment_results/scalability_benchmark.json")
    args = parser.parse_args()
    destination = Path(args.output)
    results_root = Path("experiment_results").resolve()
    if results_root not in destination.resolve().parents:
        raise ValueError("output must be below experiment_results/")
    destination.parent.mkdir(parents=True, exist_ok=True)
    profile = INTENSIVE_PROFILE if args.intensive else STANDARD_PROFILE
    destination.write_text(json.dumps(run(profile, intensive=args.intensive), indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
