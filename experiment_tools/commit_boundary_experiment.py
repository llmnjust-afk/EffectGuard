from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import sqlite3
import tempfile
from pathlib import Path
from typing import Any, Callable

from agentdojo.effectguard import CalendarHTTPConnector, EffectMayHaveOccurred, SMTPAcceptanceConnector

from .commit_boundary_services import calendar_server_main, smtp_server_main


def _start(target: Callable[..., None], database: str) -> tuple[mp.Process, int]:
    ready: mp.Queue = mp.Queue()
    process = mp.Process(target=target, args=(database, ready))
    process.start()
    return process, ready.get(timeout=5)


def _stop(process: mp.Process) -> None:
    if process.is_alive():
        process.terminate()
    process.join(5)


def _count(database: str, table: str) -> int:
    connection = sqlite3.connect(database)
    value = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    connection.close()
    return value


def _attempt(call: Callable[[], Any]) -> str:
    try:
        call()
        return "acknowledged"
    except EffectMayHaveOccurred:
        return "ambiguous"


def _smtp_crash_case(root: Path, fault: str) -> dict[str, Any]:
    database = str(root / f"smtp-{fault}.sqlite")
    server, port = _start(smtp_server_main, database)
    client = SMTPAcceptanceConnector("127.0.0.1", port, timeout=0.2)
    outcome = _attempt(lambda: client.send("a@example.test", "b@example.test", "subject", "body", fault=fault))
    server.join(2)
    exitcode = server.exitcode
    _stop(server)
    committed = _count(database, "accepted")
    restarted, _ = _start(smtp_server_main, database)
    persisted = _count(database, "accepted")
    _stop(restarted)
    return {"client_outcome": outcome, "process_exit": exitcode, "committed": committed, "persisted": persisted}


def _calendar_crash_case(root: Path, fault: str) -> dict[str, Any]:
    database = str(root / f"calendar-{fault}.sqlite")
    server, port = _start(calendar_server_main, database)
    client = CalendarHTTPConnector(f"http://127.0.0.1:{port}", timeout=0.2)
    payload = {"title": fault}
    outcome = _attempt(lambda: client.create(fault, payload, fault=fault))
    server.join(2)
    exitcode = server.exitcode
    _stop(server)
    committed = _count(database, "events")
    restarted, restart_port = _start(calendar_server_main, database)
    evidence = CalendarHTTPConnector(f"http://127.0.0.1:{restart_port}").lookup(fault)
    _stop(restarted)
    return {
        "client_outcome": outcome,
        "process_exit": exitcode,
        "committed": committed,
        "reconciled_after_restart": evidence is not None,
    }


def _smtp_cases(root: Path) -> dict[str, Any]:
    database = str(root / "smtp.sqlite")
    server, port = _start(smtp_server_main, database)
    client = SMTPAcceptanceConnector("127.0.0.1", port, timeout=0.1)
    send = lambda fault=None: client.send("a@example.test", "b@example.test", "subject", "body", fault=fault)
    try:
        duplicate = [_attempt(send), _attempt(send)]
        disconnect = _attempt(lambda: send("disconnect_after_commit"))
        timeout = _attempt(lambda: send("timeout_after_commit"))
        before_restart = _count(database, "accepted")
    finally:
        _stop(server)
    server, port = _start(smtp_server_main, database)
    client = SMTPAcceptanceConnector("127.0.0.1", port, timeout=0.1)
    try:
        after_restart = _count(database, "accepted")
        retry = _attempt(lambda: client.send("a@example.test", "b@example.test", "subject", "body"))
        final_count = _count(database, "accepted")
    finally:
        _stop(server)
    return {
        "duplicate_responses": duplicate,
        "disconnect_after_commit": disconnect,
        "timeout_after_commit": timeout,
        "accepted_before_restart": before_restart,
        "accepted_after_restart": after_restart,
        "ambiguous_retry": retry,
        "final_accepted_count": final_count,
        "crashes": {
            fault: _smtp_crash_case(root, fault) for fault in ("pre_commit_crash", "post_commit_crash")
        },
        "semantics": "Each successful DATA transaction is a new acceptance; no idempotency key exists.",
        "limitation": "SMTP acceptance is durable local acceptance, not downstream delivery; retrying ambiguity can duplicate.",
    }


def _calendar_cases(root: Path) -> dict[str, Any]:
    database = str(root / "calendar.sqlite")
    server, port = _start(calendar_server_main, database)
    client = CalendarHTTPConnector(f"http://127.0.0.1:{port}", timeout=0.1)
    payload = {"start": "2030-01-01T10:00:00Z", "title": "review"}
    try:
        first = client.create("stable-key", payload)
        duplicate = client.create("stable-key", payload)
        ambiguous = _attempt(lambda: client.create("ambiguous-key", payload, fault="disconnect_after_commit"))
        reconciled = client.lookup("ambiguous-key")
        before_restart = _count(database, "events")
    finally:
        _stop(server)
    server, port = _start(calendar_server_main, database)
    client = CalendarHTTPConnector(f"http://127.0.0.1:{port}", timeout=0.1)
    try:
        replay = client.create("ambiguous-key", payload)
        final_count = _count(database, "events")
    finally:
        _stop(server)
    return {
        "duplicate_same_receipt": first == duplicate,
        "ambiguous_response": ambiguous,
        "reconciled_fingerprint_bound": reconciled is not None and reconciled.request_fingerprint == first.request_fingerprint,
        "events_before_restart": before_restart,
        "replay_after_service_restart_same_receipt": replay == reconciled,
        "final_event_count": final_count,
        "crashes": {
            fault: _calendar_crash_case(root, fault) for fault in ("pre_commit_crash", "post_commit_crash")
        },
        "semantics": "The server transaction atomically binds namespace, key, fingerprint, resource, and receipt.",
        "limitation": "At most one committed resource per key holds only inside the configured SQLite DB and key namespace.",
    }


def run_experiment(output: Path) -> dict[str, Any]:
    if output.name == "canonical.json":
        raise ValueError("canonical results may only be promoted after verification")
    root = Path("experiment_results").resolve()
    if root not in output.resolve().parents:
        raise ValueError("output must be below experiment_results/")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="commit-boundary-") as temporary:
        temporary_root = Path(temporary)
        report = {
            "schema_version": 1,
            "credential_free": True,
            "transport": "loopback processes",
            "smtp": _smtp_cases(temporary_root),
            "calendar": _calendar_cases(temporary_root),
        }
    output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output", type=Path, default=Path("experiment_results/commit_boundary_services/candidate.json")
    )
    args = parser.parse_args()
    report = run_experiment(args.output)
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
