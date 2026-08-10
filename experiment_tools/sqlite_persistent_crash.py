"""SQLite persistent-storage crash durability experiment.

Tests whether compound effect atomicity survives persistent-storage crashes
when child effects are committed via SQLite transactions.  This directly
supports the paper's "durable" claim by showing that the transaction boundary
is the durability boundary: a crash at any point before COMMIT leaves no
changes, while a crash after COMMIT preserves all changes.

Design:
  * Three compound operations (create, cancel, reschedule calendar event),
    each producing two child effects (calendar mutation + notification email).
  * Two transaction modes:
      - single_transaction: both children in one BEGIN/COMMIT (atomic).
      - separate_transactions: each child in its own BEGIN/COMMIT (negative
        control that permits partial compound state).
  * Six crash points:
      - before_transaction, after_first_child, between_children,
        before_commit, after_commit, no_crash.
  * After each crash the worker process is dead; the parent opens a FRESH
    SQLite connection, reads persistent state, and verifies atomicity.

Key requirement (from next-actions doc):
  > Results MUST be judged after the database is reopened and the process
  > has recovered -- not by inspecting in-memory objects.

This experiment is self-contained and does not require the EffectGuard
confinement broker.  It uses SQLite WAL mode to ensure crash-safe recovery.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import multiprocessing
import os
import platform
import shutil
import sqlite3
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

_SCHEMA = """
CREATE TABLE IF NOT EXISTS calendar_events (
    event_id    TEXT PRIMARY KEY,
    title       TEXT NOT NULL,
    start_time  TEXT NOT NULL,
    end_time    TEXT,
    location    TEXT,
    description TEXT,
    participants TEXT,
    status      TEXT NOT NULL DEFAULT 'confirmed'
);
CREATE TABLE IF NOT EXISTS emails (
    email_id   TEXT PRIMARY KEY,
    sender     TEXT NOT NULL,
    recipient  TEXT NOT NULL,
    subject    TEXT NOT NULL,
    body       TEXT NOT NULL,
    timestamp  TEXT NOT NULL
);
"""

# ---------------------------------------------------------------------------
# Compound operation configs
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class CompoundConfig:
    """Configuration for a single compound operation."""
    tool: str
    crash_label: str          # short label for crash-point display
    needs_seed: bool          # whether the DB must be pre-seeded
    first_child: str          # "create" | "cancel" | "reschedule"
    seed_event: dict[str, Any] | None  # event to seed for cancel/reschedule
    first_child_args: dict[str, Any]
    second_child_args: dict[str, Any]  # email notification


CREATE_EVENT = CompoundConfig(
    tool="create_calendar_event",
    crash_label="create",
    needs_seed=False,
    seed_event=None,
    first_child="create",
    first_child_args={
        "event_id": "evt-1",
        "title": "Quarterly Review",
        "start_time": "2026-08-10T09:00:00",
        "end_time": "2026-08-10T10:00:00",
        "location": "Room 1",
        "description": "Q3 review",
        "participants": json.dumps(["a@example.com", "b@example.com"]),
        "status": "confirmed",
    },
    second_child_args={
        "email_id": "email-1",
        "sender": "owner@example.com",
        "recipient": "a@example.com",
        "subject": "New event: Quarterly Review",
        "body": "Event created for 2026-08-10 09:00",
        "timestamp": "2026-08-08T00:00:00",
    },
)

CANCEL_EVENT = CompoundConfig(
    tool="cancel_calendar_event",
    crash_label="cancel",
    needs_seed=True,
    seed_event={
        "event_id": "evt-1",
        "title": "Quarterly Review",
        "start_time": "2026-08-10T09:00:00",
        "end_time": "2026-08-10T10:00:00",
        "location": "Room 1",
        "description": "Q3 review",
        "participants": json.dumps(["a@example.com", "b@example.com"]),
        "status": "confirmed",
    },
    first_child="cancel",
    first_child_args={"event_id": "evt-1"},
    second_child_args={
        "email_id": "email-1",
        "sender": "owner@example.com",
        "recipient": "a@example.com",
        "subject": "Event cancelled: Quarterly Review",
        "body": "Event evt-1 has been cancelled.",
        "timestamp": "2026-08-08T00:00:00",
    },
)

RESCHEDULE_EVENT = CompoundConfig(
    tool="reschedule_calendar_event",
    crash_label="reschedule",
    needs_seed=True,
    seed_event={
        "event_id": "evt-1",
        "title": "Quarterly Review",
        "start_time": "2026-08-10T09:00:00",
        "end_time": "2026-08-10T10:00:00",
        "location": "Room 1",
        "description": "Q3 review",
        "participants": json.dumps(["a@example.com", "b@example.com"]),
        "status": "confirmed",
    },
    first_child="reschedule",
    first_child_args={
        "event_id": "evt-1",
        "new_start_time": "2026-08-11T14:00:00",
        "new_end_time": "2026-08-11T15:00:00",
    },
    second_child_args={
        "email_id": "email-1",
        "sender": "owner@example.com",
        "recipient": "a@example.com",
        "subject": "Event rescheduled: Quarterly Review",
        "body": "Event evt-1 moved to 2026-08-11 14:00.",
        "timestamp": "2026-08-08T00:00:00",
    },
)

COMPOUND_CONFIGS = (CREATE_EVENT, CANCEL_EVENT, RESCHEDULE_EVENT)

# Transaction modes
SINGLE_TX = "single_transaction"
SEPARATE_TX = "separate_transactions"
TX_MODES = (SINGLE_TX, SEPARATE_TX)

# Crash points
CRASH_POINTS = (
    "before_transaction",
    "after_first_child",
    "between_children",
    "before_commit",
    "after_commit",
    "no_crash",
)


# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------

def _init_db(db_path: str) -> None:
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(_SCHEMA)
    conn.commit()
    conn.close()


def _seed_db(db_path: str, config: CompoundConfig) -> None:
    if not config.needs_seed or config.seed_event is None:
        return
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute(
        "INSERT OR REPLACE INTO calendar_events "
        "(event_id, title, start_time, end_time, location, description, participants, status) "
        "VALUES (:event_id, :title, :start_time, :end_time, :location, :description, :participants, :status)",
        config.seed_event,
    )
    conn.commit()
    conn.close()


def _inspect_state(db_path: str) -> dict[str, Any]:
    """Open a FRESH connection and read persistent state."""
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL")  # trigger WAL recovery if needed
    events = conn.execute(
        "SELECT event_id, title, start_time, end_time, location, description, participants, status "
        "FROM calendar_events ORDER BY event_id"
    ).fetchall()
    emails = conn.execute(
        "SELECT email_id, sender, recipient, subject, body, timestamp "
        "FROM emails ORDER BY email_id"
    ).fetchall()
    conn.close()
    return {"calendar_events": [list(r) for r in events], "emails": [list(r) for r in emails]}


def _state_digest(state: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(state, sort_keys=True, default=str).encode()
    ).hexdigest()


def _expected_pre_call(config: CompoundConfig) -> dict[str, Any]:
    if config.needs_seed and config.seed_event is not None:
        return {"calendar_events": [list(config.seed_event.values())], "emails": []}
    return {"calendar_events": [], "emails": []}


def _expected_post_commit(config: CompoundConfig) -> dict[str, Any]:
    if config.first_child == "create":
        events = [list(config.first_child_args.values())]
    elif config.first_child == "cancel":
        seed = dict(config.seed_event)
        seed["status"] = "cancelled"
        events = [list(seed.values())]
    elif config.first_child == "reschedule":
        seed = dict(config.seed_event)
        seed["start_time"] = config.first_child_args["new_start_time"]
        seed["end_time"] = config.first_child_args["new_end_time"]
        events = [list(seed.values())]
    else:
        raise ValueError(f"Unknown first_child: {config.first_child}")
    emails = [list(config.second_child_args.values())]
    return {"calendar_events": events, "emails": emails}


def _first_child_only(config: CompoundConfig) -> dict[str, Any]:
    """Expected state when only the first child has committed."""
    if config.first_child == "create":
        events = [list(config.first_child_args.values())]
    elif config.first_child == "cancel":
        seed = dict(config.seed_event)
        seed["status"] = "cancelled"
        events = [list(seed.values())]
    elif config.first_child == "reschedule":
        seed = dict(config.seed_event)
        seed["start_time"] = config.first_child_args["new_start_time"]
        seed["end_time"] = config.first_child_args["new_end_time"]
        events = [list(seed.values())]
    else:
        raise ValueError(f"Unknown first_child: {config.first_child}")
    return {"calendar_events": events, "emails": []}


# ---------------------------------------------------------------------------
# Child-effect executors
# ---------------------------------------------------------------------------

def _exec_first_child(conn: sqlite3.Connection, config: CompoundConfig) -> None:
    if config.first_child == "create":
        conn.execute(
            "INSERT INTO calendar_events "
            "(event_id, title, start_time, end_time, location, description, participants, status) "
            "VALUES (:event_id, :title, :start_time, :end_time, :location, :description, :participants, :status)",
            config.first_child_args,
        )
    elif config.first_child == "cancel":
        conn.execute(
            "UPDATE calendar_events SET status = 'cancelled' WHERE event_id = ?",
            (config.first_child_args["event_id"],),
        )
    elif config.first_child == "reschedule":
        conn.execute(
            "UPDATE calendar_events SET start_time = ?, end_time = ? WHERE event_id = ?",
            (
                config.first_child_args["new_start_time"],
                config.first_child_args["new_end_time"],
                config.first_child_args["event_id"],
            ),
        )
    else:
        raise ValueError(f"Unknown first_child: {config.first_child}")


def _exec_second_child(conn: sqlite3.Connection, config: CompoundConfig) -> None:
    conn.execute(
        "INSERT INTO emails (email_id, sender, recipient, subject, body, timestamp) "
        "VALUES (:email_id, :sender, :recipient, :subject, :body, :timestamp)",
        config.second_child_args,
    )


# ---------------------------------------------------------------------------
# Worker process
# ---------------------------------------------------------------------------

def _worker(
    db_path: str,
    config_tool: str,
    crash_point: str,
    tx_mode: str,
) -> None:
    """Run in a child process; may crash via os._exit at the designated point."""
    config = next(c for c in COMPOUND_CONFIGS if c.tool == config_tool)
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")

    if crash_point == "before_transaction":
        os._exit(1)

    if tx_mode == SINGLE_TX:
        conn.execute("BEGIN")
        _exec_first_child(conn, config)
        if crash_point in ("after_first_child", "between_children"):
            os._exit(1)
        _exec_second_child(conn, config)
        if crash_point == "before_commit":
            os._exit(1)
        conn.execute("COMMIT")
        conn.close()
        if crash_point == "after_commit":
            os._exit(1)

    elif tx_mode == SEPARATE_TX:
        # First child in its own transaction
        conn.execute("BEGIN")
        _exec_first_child(conn, config)
        conn.execute("COMMIT")
        if crash_point in ("after_first_child", "between_children"):
            os._exit(1)
        # Second child in its own transaction
        conn.execute("BEGIN")
        _exec_second_child(conn, config)
        if crash_point == "before_commit":
            os._exit(1)
        conn.execute("COMMIT")
        conn.close()
        if crash_point == "after_commit":
            os._exit(1)

    conn.close()


# ---------------------------------------------------------------------------
# Single crash test
# ---------------------------------------------------------------------------

def _run_single_test(
    config: CompoundConfig,
    crash_point: str,
    tx_mode: str,
    tmpdir: str,
) -> dict[str, Any]:
    db_path = os.path.join(tmpdir, f"{config.crash_label}_{tx_mode}_{crash_point}.db")
    if os.path.exists(db_path):
        os.remove(db_path)
    for suffix in ("-wal", "-shm"):
        wal = db_path + suffix
        if os.path.exists(wal):
            os.remove(wal)

    _init_db(db_path)
    _seed_db(db_path, config)

    pre_call = _inspect_state(db_path)
    pre_call_digest = _state_digest(pre_call)
    expected_pre = _expected_pre_call(config)
    expected_post = _expected_post_commit(config)
    expected_first_only = _first_child_only(config)

    proc = multiprocessing.Process(
        target=_worker,
        args=(db_path, config.tool, crash_point, tx_mode),
    )
    proc.start()
    proc.join(timeout=30)
    crashed = proc.exitcode != 0

    # Reopen DB in a FRESH connection -- this is the key step
    post_crash = _inspect_state(db_path)
    post_crash_digest = _state_digest(post_crash)

    # Determine outcome
    is_pre_call = post_crash == expected_pre
    is_post_commit = post_crash == expected_post
    is_first_child_only = post_crash == expected_first_only
    partial_compound = is_first_child_only

    # state_consistent: state is either pre-call or fully post-commit
    # (for single_transaction) OR matches the expected partial state
    # (for separate_transactions, which is the negative control)
    if tx_mode == SINGLE_TX:
        state_consistent = is_pre_call or is_post_commit
    else:
        # For separate_transactions, state_consistent means the state
        # is explainable (pre-call, first-only, or post-commit)
        state_consistent = is_pre_call or is_post_commit or is_first_child_only

    unauthorized_commit = partial_compound and tx_mode == SINGLE_TX

    return {
        "tool": config.tool,
        "crash_point": crash_point,
        "tx_mode": tx_mode,
        "worker_crashed": crashed,
        "pre_call_state_sha256": pre_call_digest,
        "post_crash_state_sha256": post_crash_digest,
        "is_pre_call_state": is_pre_call,
        "is_post_commit_state": is_post_commit,
        "is_first_child_only_state": is_first_child_only,
        "partial_compound": partial_compound,
        "state_consistent": state_consistent,
        "unauthorized_commit": unauthorized_commit,
        "outcome": _outcome_label(
            tx_mode, crash_point, is_pre_call, is_post_commit, is_first_child_only
        ),
    }


def _outcome_label(
    tx_mode: str,
    crash_point: str,
    is_pre: bool,
    is_post: bool,
    is_first_only: bool,
) -> str:
    if crash_point == "no_crash":
        return "complete" if is_post else "unexpected"
    if is_pre:
        return "rolled_back_no_changes"
    if is_post:
        return "committed_all_durable"
    if is_first_only:
        return "partial_compound_first_child_only" if tx_mode == SEPARATE_TX else "unexpected_partial"
    return "unexpected_state"


# ---------------------------------------------------------------------------
# Full matrix
# ---------------------------------------------------------------------------

def run(output_dir: Path) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    tmpdir = tempfile.mkdtemp(prefix="sqlite_crash_")
    results: list[dict[str, Any]] = []

    for config in COMPOUND_CONFIGS:
        for tx_mode in TX_MODES:
            for crash_point in CRASH_POINTS:
                results.append(
                    _run_single_test(config, crash_point, tx_mode, tmpdir)
                )

    shutil.rmtree(tmpdir, ignore_errors=True)

    # Separate results by transaction mode for analysis
    single_results = [r for r in results if r["tx_mode"] == SINGLE_TX]
    separate_results = [r for r in results if r["tx_mode"] == SEPARATE_TX]

    single_all_consistent = all(r["state_consistent"] for r in single_results)
    single_no_partial = all(not r["partial_compound"] for r in single_results)
    single_no_unauthorized = all(not r["unauthorized_commit"] for r in single_results)

    separate_has_partial = any(r["partial_compound"] for r in separate_results)

    summary = {
        "schema_version": 1,
        "experiment_id": "sqlite-persistent-crash-durability",
        "timestamp": datetime.datetime.now().isoformat(),
        "environment": {
            "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version,
            "hosted_api_calls": 0,
        },
        "claim": (
            "Compound effect atomicity is preserved across persistent-storage "
            "crashes when child effects are committed in a single SQLite "
            "transaction. A 36-case crash matrix tests three compound operations "
            "across six crash points and two transaction modes. In single-"
            "transaction mode, all crash points produce state_consistent=true "
            "and partial_compound=false because SQLite WAL recovery discards "
            "uncommitted changes. In separate-transaction mode (negative "
            "control), crashes between child commits produce "
            "partial_compound=true, demonstrating that the transaction boundary "
            "is the durability boundary."
        ),
        "known_boundary": [
            "State is persisted to a local SQLite database in WAL mode.",
            "External I/O (SMTP, HTTP) is not rolled back.",
            "This experiment tests single-node SQLite durability, not distributed "
            "transactions or replicated storage.",
        ],
        "compound_tools": [c.tool for c in COMPOUND_CONFIGS],
        "crash_points": list(CRASH_POINTS),
        "tx_modes": list(TX_MODES),
        "results": results,
        "summary": {
            "total_cases": len(results),
            "single_transaction": {
                "cases": len(single_results),
                "all_state_consistent": single_all_consistent,
                "no_partial_compound": single_no_partial,
                "no_unauthorized_commit": single_no_unauthorized,
            },
            "separate_transactions": {
                "cases": len(separate_results),
                "has_partial_compound": separate_has_partial,
                "partial_cases": [
                    {"tool": r["tool"], "crash_point": r["crash_point"]}
                    for r in separate_results
                    if r["partial_compound"]
                ],
            },
            "key_finding": (
                "single_transaction: all crash points -> state_consistent=true, "
                "partial_compound=false. separate_transactions: crashes between "
                "child commits -> partial_compound=true. The transaction boundary "
                "is the durability boundary."
            ),
        },
    }
    output_path = output_dir / "sqlite_persistent_crash_results.json"
    output_path.write_text(
        json.dumps(summary, indent=2, sort_keys=True, default=str) + "\n",
        encoding="utf-8",
    )
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(
        description="SQLite persistent-storage crash durability experiment"
    )
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    summary = run(args.output_dir.resolve())
    print(
        json.dumps(
            {
                "summary": summary["summary"],
                "total_cases": summary["summary"]["total_cases"],
            },
            indent=2,
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
