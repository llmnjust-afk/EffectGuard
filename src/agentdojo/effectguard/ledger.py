from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Reservation:
    key: str
    authorization: str
    state: str
    receipt: str | None
    created: bool


class ReservationError(RuntimeError):
    pass


class SQLiteEffectLedger:
    """Durable state machine; BEGIN IMMEDIATE serializes budget decisions across processes."""

    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        self._local = threading.local()
        connection = self._connect()
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute(
            "CREATE TABLE IF NOT EXISTS effects ("
            "key TEXT PRIMARY KEY, authorization TEXT NOT NULL, units INTEGER NOT NULL CHECK(units > 0), "
            "state TEXT NOT NULL CHECK(state IN ('reserved','in_flight','committed','rolled_back','uncertain')), "
            "receipt TEXT, request TEXT)"
        )
        columns = {row[1] for row in connection.execute("PRAGMA table_info(effects)")}
        if "request" not in columns:
            connection.execute("ALTER TABLE effects ADD COLUMN request TEXT")
        connection.close()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout=30000")
        return connection

    def reserve(
        self, key: str, authorization: str, limit: int = 1, units: int = 1, request: str | None = None
    ) -> Reservation:
        if limit < 1 or units < 1:
            raise ValueError("limit and units must be positive")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            reservation = self._reserve_on(connection, key, authorization, limit, units, request)
            connection.commit()
            return reservation
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _reserve_on(
        self,
        connection: sqlite3.Connection,
        key: str,
        authorization: str,
        limit: int,
        units: int,
        request: str | None,
    ) -> Reservation:
        """Reserve using the caller's transaction (used by the unified queue)."""
        row = connection.execute("SELECT * FROM effects WHERE key = ?", (key,)).fetchone()
        if row is not None:
            if row["authorization"] != authorization:
                raise ReservationError("idempotency key belongs to another authorization")
            if row["units"] != units or row["request"] != request:
                raise ReservationError("idempotency key was reused for a different request")
            if row["state"] != "rolled_back":
                return Reservation(key, authorization, row["state"], row["receipt"], False)
        used = connection.execute(
            "SELECT COALESCE(SUM(units), 0) FROM effects "
            "WHERE authorization = ? AND state != 'rolled_back'",
            (authorization,),
        ).fetchone()[0]
        if used + units > limit:
            raise ReservationError("authorization cardinality exhausted")
        if row is None:
            connection.execute(
                "INSERT INTO effects(key, authorization, units, state, request) VALUES (?, ?, ?, 'reserved', ?)",
                (key, authorization, units, request),
            )
        else:
            connection.execute(
                "UPDATE effects SET units = ?, state = 'reserved', receipt = NULL WHERE key = ?",
                (units, key),
            )
        return Reservation(key, authorization, "reserved", None, True)

    def _transition(self, key: str, allowed: tuple[str, ...], state: str, receipt: Any = None) -> Reservation:
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM effects WHERE key = ?", (key,)).fetchone()
            if row is None:
                raise ReservationError("unknown reservation")
            if row["state"] == "committed":
                connection.commit()
                return Reservation(key, row["authorization"], "committed", row["receipt"], False)
            if row["state"] not in allowed:
                raise ReservationError(f"invalid transition from {row['state']} to {state}")
            encoded = row["receipt"] if receipt is None else json.dumps(receipt, sort_keys=True, separators=(",", ":"))
            changed = row["state"] != state
            connection.execute("UPDATE effects SET state = ?, receipt = ? WHERE key = ?", (state, encoded, key))
            connection.commit()
            return Reservation(key, row["authorization"], state, encoded, changed)
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def mark_in_flight(self, key: str) -> Reservation:
        return self._transition(key, ("reserved", "in_flight"), "in_flight")

    def commit(self, key: str, receipt: Any) -> Reservation:
        return self._transition(key, ("reserved", "in_flight", "uncertain"), "committed", receipt)

    def rollback(self, key: str) -> Reservation:
        return self._transition(key, ("reserved",), "rolled_back")

    def uncertain(self, key: str) -> Reservation:
        return self._transition(key, ("in_flight", "uncertain"), "uncertain")

    def get(self, key: str) -> Reservation | None:
        connection = self._connect()
        try:
            row = connection.execute("SELECT * FROM effects WHERE key = ?", (key,)).fetchone()
            return None if row is None else Reservation(key, row["authorization"], row["state"], row["receipt"], False)
        finally:
            connection.close()
