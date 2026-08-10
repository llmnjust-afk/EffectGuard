import multiprocessing as mp
import sqlite3

import pytest

from agentdojo.effectguard import (
    CalendarConflictError,
    CalendarHTTPConnector,
    EffectMayHaveOccurred,
    SMTPAcceptanceConnector,
)
from experiment_tools.commit_boundary_services import calendar_server_main, smtp_server_main


def _start(target, database):
    ready = mp.Queue()
    process = mp.Process(target=target, args=(str(database), ready))
    process.start()
    return process, ready.get(timeout=5)


def _stop(process):
    if process.is_alive():
        process.terminate()
    process.join(5)


def test_smtp_acceptance_is_durable_non_idempotent_and_ambiguous(tmp_path):
    database = tmp_path / "smtp.sqlite"
    process, port = _start(smtp_server_main, database)
    connector = SMTPAcceptanceConnector("127.0.0.1", port)
    try:
        connector.send("a@example.test", "b@example.test", "s", "body")
        connector.send("a@example.test", "b@example.test", "s", "body")
        with pytest.raises(EffectMayHaveOccurred):
            connector.send("a@example.test", "b@example.test", "s", "body", fault="disconnect_after_commit")
    finally:
        _stop(process)
    connection = sqlite3.connect(database)
    assert connection.execute("SELECT COUNT(*) FROM accepted").fetchone()[0] == 3
    connection.close()


def test_calendar_key_is_fingerprint_bound_and_survives_restart(tmp_path):
    database = tmp_path / "calendar.sqlite"
    process, port = _start(calendar_server_main, database)
    connector = CalendarHTTPConnector(f"http://127.0.0.1:{port}")
    try:
        first = connector.create("key", {"title": "one"})
        assert connector.create("key", {"title": "one"}) == first
        with pytest.raises(CalendarConflictError):
            connector.create("key", {"title": "two"})
    finally:
        _stop(process)
    process, port = _start(calendar_server_main, database)
    try:
        restarted = CalendarHTTPConnector(f"http://127.0.0.1:{port}")
        assert restarted.lookup("key") == first
        assert restarted.create("key", {"title": "one"}) == first
    finally:
        _stop(process)
