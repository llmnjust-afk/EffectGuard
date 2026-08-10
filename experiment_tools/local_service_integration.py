from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import sqlite3
import tempfile
import urllib.parse
import urllib.request
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from agentdojo.effectguard import ConnectorDeclaration, RemoteReceiptEvidence, SQLiteEffectLedger, SQLiteQueueConnector

CRASH_EXIT = 86
FAULTS = (
    "enqueue_before_commit",
    "enqueue_after_commit",
    "claim_after_commit",
    "send_intent_after_commit",
    "remote_commit_before_local_receipt",
    "receipt_before_commit",
    "receipt_after_commit",
)


def _server_database(path: str) -> None:
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute(
        "CREATE TABLE IF NOT EXISTS effects (sequence INTEGER PRIMARY KEY AUTOINCREMENT, "
        "effect_key TEXT NOT NULL, payload TEXT NOT NULL, receipt TEXT NOT NULL)"
    )
    connection.execute("CREATE TABLE IF NOT EXISTS dropped (effect_key TEXT PRIMARY KEY)")
    connection.commit()
    connection.close()


def _server_main(database: str, mode: str, ready: mp.Queue) -> None:
    _server_database(database)

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            key = self.headers["Idempotency-Key"]
            size = int(self.headers.get("Content-Length", "0"))
            payload = self.rfile.read(size).decode()
            connection = sqlite3.connect(database, timeout=30, isolation_level=None)
            try:
                connection.execute("BEGIN IMMEDIATE")
                row = None
                if mode == "idempotent":
                    row = connection.execute(
                        "SELECT receipt FROM effects WHERE effect_key = ? ORDER BY sequence LIMIT 1", (key,)
                    ).fetchone()
                if row is None:
                    sequence = connection.execute(
                        "INSERT INTO effects(effect_key, payload, receipt) VALUES (?, ?, '')", (key, payload)
                    ).lastrowid
                    receipt = json.dumps({"effect_key": key, "sequence": sequence}, sort_keys=True)
                    connection.execute("UPDATE effects SET receipt = ? WHERE sequence = ?", (receipt, sequence))
                else:
                    receipt = row[0]
                drop = self.headers.get("X-Drop-After-Commit") == "1"
                first_drop = False
                if drop:
                    first_drop = (
                        connection.execute("INSERT OR IGNORE INTO dropped(effect_key) VALUES (?)", (key,)).rowcount == 1
                    )
                connection.commit()
            finally:
                connection.close()
            if first_drop:
                self.close_connection = True
                return
            body = receipt.encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            key = urllib.parse.unquote(self.path.removeprefix("/effects/"))
            connection = sqlite3.connect(database)
            rows = connection.execute(
                "SELECT receipt FROM effects WHERE effect_key = ? ORDER BY sequence", (key,)
            ).fetchall()
            connection.close()
            body = json.dumps({"receipts": [json.loads(row[0]) for row in rows]}, sort_keys=True).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    ready.put(server.server_address[1])
    server.serve_forever()


def _request(base_url: str, key: str, *, drop: bool = False) -> dict[str, Any]:
    request = urllib.request.Request(
        f"{base_url}/effects",
        data=b'{"operation":"send"}',
        headers={"Content-Type": "application/json", "Idempotency-Key": key},
        method="POST",
    )
    if drop:
        request.add_header("X-Drop-After-Commit", "1")
    with urllib.request.urlopen(request, timeout=5) as response:
        return json.load(response)


def _lookup(base_url: str, key: str) -> list[dict[str, Any]]:
    with urllib.request.urlopen(f"{base_url}/effects/{key}", timeout=5) as response:
        return json.load(response)["receipts"]


def _queue(path: str, crash_point: str | None = None) -> SQLiteQueueConnector:
    def crash(point: str) -> None:
        mapped = "remote_commit_before_local_receipt" if point == "handler_after_return" else point
        if mapped == crash_point:
            os._exit(CRASH_EXIT)

    ledger = SQLiteEffectLedger(path)
    return SQLiteQueueConnector(
        path,
        ConnectorDeclaration("local-http", "post", 1),
        ledger,
        lambda target, payload, sources: target.startswith("http://127.0.0.1:"),
        claim_ttl=0.05,
        crash_hook=crash,
    )


def _enqueue_process(path: str, base_url: str, key: str, crash_point: str | None) -> None:
    _queue(path, crash_point).enqueue("authorization", key, base_url, {}, 4_000_000_000.0, limit=100)


def _deliver_process(path: str, base_url: str, key: str, crash_point: str | None, drop: bool = False) -> None:
    queue = _queue(path, crash_point)
    queue.deliver(key, lambda target, payload, effect_key: _request(base_url, effect_key, drop=drop))


def _run_process(target: Callable[..., None], args: tuple[Any, ...]) -> int:
    process = mp.Process(target=target, args=args)
    process.start()
    process.join(15)
    if process.is_alive():
        process.kill()
        process.join()
        raise RuntimeError("fault subprocess timed out")
    return process.exitcode or 0


def _local_state(path: str, key: str) -> dict[str, Any]:
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    row = connection.execute(
        "SELECT e.state, q.status, q.delivered FROM effects e JOIN effect_queue q ON q.key=e.key WHERE e.key=?",
        (key,),
    ).fetchone()
    connection.close()
    return {} if row is None else dict(row)


def _fault_case(root: Path, base_url: str, point: str) -> dict[str, Any]:
    database = str(root / f"{point}.sqlite")
    key = f"fault-{point}"
    enqueue_fault = point.startswith("enqueue_")
    if enqueue_fault:
        exitcode = _run_process(_enqueue_process, (database, base_url, key, point))
        exists = SQLiteEffectLedger(database).get(key) is not None
        if not exists:
            _enqueue_process(database, base_url, key, None)
        remote_count = 0
    else:
        _enqueue_process(database, base_url, key, None)
        exitcode = _run_process(_deliver_process, (database, base_url, key, point, False))
        remote_count = len(_lookup(base_url, key))
    return {
        "fault": point,
        "subprocess_exit": exitcode,
        "local": _local_state(database, key),
        "remote_effect_count": remote_count,
    }


def _ambiguity_case(root: Path, base_url: str) -> dict[str, Any]:
    database = str(root / "ambiguous.sqlite")
    key = "ambiguous"
    _enqueue_process(database, base_url, key, None)
    exitcode = _run_process(_deliver_process, (database, base_url, key, None, True))
    queue = _queue(database)
    receipts = _lookup(base_url, key)
    connection = sqlite3.connect(database)
    fingerprint = connection.execute("SELECT request FROM effect_queue WHERE key = ?", (key,)).fetchone()[0]
    connection.close()
    reconciled = queue.reconcile(
        key, lambda _: RemoteReceiptEvidence(key, fingerprint, receipts[0]) if receipts else None
    )
    return {
        "subprocess_exit": exitcode,
        "remote_effect_count": len(receipts),
        "reconciled": reconciled is not None,
        "local": _local_state(database, key),
    }


def _duplicate_case(base_url: str) -> dict[str, Any]:
    key = "raw-duplicate"
    first = _request(base_url, key)
    second = _request(base_url, key)
    return {"same_receipt": first == second, "remote_effect_count": len(_lookup(base_url, key))}


def _race_case(root: Path, base_url: str) -> dict[str, Any]:
    database = str(root / "race.sqlite")
    key = "worker-race"
    _enqueue_process(database, base_url, key, None)
    start = mp.Event()

    def race_worker() -> None:
        start.wait()
        try:
            _deliver_process(database, base_url, key, None)
        except Exception:
            return

    workers = [mp.Process(target=race_worker) for _ in range(8)]
    for worker in workers:
        worker.start()
    start.set()
    for worker in workers:
        worker.join(15)
    return {
        "workers": len(workers),
        "remote_effect_count": len(_lookup(base_url, key)),
        "local": _local_state(database, key),
    }


def run_experiment(output: Path) -> dict[str, Any]:
    if output.name == "canonical.json":
        raise ValueError("canonical results may only be promoted after verification")
    results_root = Path("experiment_results").resolve()
    resolved = output.resolve()
    if results_root not in resolved.parents:
        raise ValueError("output must be below experiment_results/")
    output.parent.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {"schema_version": 1, "modes": {}}
    with tempfile.TemporaryDirectory(prefix="effectguard-local-") as temporary:
        root = Path(temporary)
        for mode in ("idempotent", "non_idempotent"):
            mode_root = root / mode
            mode_root.mkdir()
            ready: mp.Queue = mp.Queue()
            server_database = str(mode_root / "server.sqlite")
            server = mp.Process(target=_server_main, args=(server_database, mode, ready))
            server.start()
            port = ready.get(timeout=10)
            base_url = f"http://127.0.0.1:{port}"
            try:
                report["modes"][mode] = {
                    "faults": [_fault_case(mode_root, base_url, point) for point in FAULTS],
                    "ambiguous_remote_commit": _ambiguity_case(mode_root, base_url),
                    "duplicate_delivery": _duplicate_case(base_url),
                    "worker_race": _race_case(mode_root, base_url),
                }
            finally:
                server.terminate()
                server.join(10)
    report["guarantees"] = {
        "idempotent": "Exactly one remote effect per key across duplicates and retries; durable lookup permits local receipt reconciliation after an ambiguous response.",
        "non_idempotent": "The queue prevents concurrent local workers and replays committed local receipts, but cannot guarantee exactly-once remote effects if an ambiguous send is retried; without retry it is at-most-once with possible permanent uncertainty. Strong remote lookup can reconcile an observed commit without resending.",
        "both": "Enqueue and authorization reservation commit atomically. A crash before send is recoverable; after durable send intent, missing proof is reported as uncertain rather than silently retried.",
    }
    output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Local loopback EffectGuard crash and delivery integration experiment")
    parser.add_argument(
        "--output", type=Path, default=Path("experiment_results/local_service_integration/candidate.json")
    )
    args = parser.parse_args()
    report = run_experiment(args.output)
    print(json.dumps({"modes": list(report["modes"]), "output": str(args.output), "status": "candidate"}))


if __name__ == "__main__":
    main()
