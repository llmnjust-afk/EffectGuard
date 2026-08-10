from __future__ import annotations

import hashlib
import json
import sqlite3
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

from .canonicalization import canonicalize_value
from .ledger import ReservationError, SQLiteEffectLedger
from .provenance import provenance_of, unwrap


class ConnectorDeniedError(PermissionError):
    pass


class EffectMayHaveOccurred(ConnectionError):  # noqa: N818
    pass


@dataclass(frozen=True)
class ConnectorDeclaration:
    name: str
    operation: str
    trusted_cost: int

    def __post_init__(self) -> None:
        if not self.name or not self.operation or self.trusted_cost < 1:
            raise ValueError("connector name, operation, and positive trusted cost are required")


@dataclass(frozen=True)
class HTTPResponse:
    status: int
    body: Any = None
    headers: Mapping[str, str] | None = None


@dataclass(frozen=True)
class RemoteReceiptEvidence:
    """Authoritative remote evidence bound to both a key and canonical request."""

    key: str
    request_fingerprint: str
    result: Any


class HTTPRedirectRetryConnector:
    """HTTP-like effect connector with manual redirect and durable idempotency handling."""

    def __init__(
        self,
        declaration: ConnectorDeclaration,
        ledger: SQLiteEffectLedger,
        transport: Callable[[str, Mapping[str, Any], str], HTTPResponse],
        authorize: Callable[[str, Mapping[str, Any], frozenset[str]], bool],
        *,
        max_redirects: int = 3,
        max_attempts: int = 2,
    ) -> None:
        self.declaration = declaration
        self.ledger = ledger
        self.transport = transport
        self.authorize = authorize
        self.max_redirects = max_redirects
        self.max_attempts = max_attempts

    def execute(
        self, authorization: str, idempotency_key: str, url: Any, payload: Mapping[str, Any], *, limit: int = 1
    ) -> Any:
        sources = provenance_of(url) | provenance_of(payload)
        current = str(unwrap(url))
        plain_payload = unwrap(payload)
        request = _request_fingerprint(self.declaration, current, plain_payload)
        reservation = self.ledger.reserve(
            idempotency_key, authorization, limit=limit, units=self.declaration.trusted_cost, request=request
        )
        if reservation.state == "committed":
            return json.loads(reservation.receipt or "null")
        if reservation.state in {"in_flight", "uncertain"}:
            if reservation.state == "in_flight":
                self.ledger.uncertain(idempotency_key)
            raise EffectMayHaveOccurred("previous delivery outcome is uncertain")
        redirects = 0
        sent = False
        while True:
            if not self.authorize(current, plain_payload, sources):
                if sent:
                    self.ledger.uncertain(idempotency_key)
                else:
                    self.ledger.rollback(idempotency_key)
                raise ConnectorDeniedError(f"destination not authorized: {current}")
            self.ledger.mark_in_flight(idempotency_key)
            sent = True
            try:
                response = self.transport(current, plain_payload, idempotency_key)
            except EffectMayHaveOccurred:
                self.ledger.uncertain(idempotency_key)
                raise
            except Exception:
                self.ledger.uncertain(idempotency_key)
                raise
            if response.status in {301, 302, 303, 307, 308}:
                location = (response.headers or {}).get("Location")
                if location is None or redirects >= self.max_redirects:
                    self.ledger.uncertain(idempotency_key)
                    raise ConnectorDeniedError("invalid or excessive redirect")
                current = urljoin(current, location)
                redirects += 1
                continue
            if 200 <= response.status < 300:
                receipt = {"body": response.body, "status": response.status, "url": current}
                self.ledger.commit(idempotency_key, receipt)
                return receipt
            self.ledger.uncertain(idempotency_key)
            raise EffectMayHaveOccurred(f"remote status {response.status}")


class SQLiteQueueConnector:
    """Queue and authorization ledger sharing one SQLite database and transaction domain."""

    def __init__(
        self,
        path: str | Path,
        declaration: ConnectorDeclaration,
        ledger: SQLiteEffectLedger,
        authorize: Callable[[str, Mapping[str, Any], frozenset[str]], bool],
        clock: Callable[[], float] = time.time,
        *,
        claim_ttl: float = 30.0,
        crash_hook: Callable[[str], None] | None = None,
    ) -> None:
        if claim_ttl <= 0:
            raise ValueError("claim_ttl must be positive")
        self.requested_path = str(path)
        self.path = ledger.path
        self.declaration = declaration
        self.ledger = ledger
        self.authorize = authorize
        self.clock = clock
        self.claim_ttl = claim_ttl
        self.crash_hook = crash_hook or (lambda point: None)
        connection = self.ledger._connect()
        connection.execute(
            "CREATE TABLE IF NOT EXISTS effect_queue ("
            "key TEXT PRIMARY KEY, authorization TEXT NOT NULL, target TEXT NOT NULL, payload TEXT NOT NULL, "
            "sources TEXT NOT NULL, expiry REAL NOT NULL, request TEXT NOT NULL, "
            "status TEXT NOT NULL DEFAULT 'queued', claim_owner TEXT, claim_token TEXT, claim_deadline REAL, "
            "delivered INTEGER NOT NULL DEFAULT 0, FOREIGN KEY(key) REFERENCES effects(key))"
        )
        columns = {row[1] for row in connection.execute("PRAGMA table_info(effect_queue)")}
        additions = {
            "request": "TEXT",
            "status": "TEXT NOT NULL DEFAULT 'queued'",
            "claim_owner": "TEXT",
            "claim_token": "TEXT",
            "claim_deadline": "REAL",
        }
        for column, definition in additions.items():
            if column not in columns:
                connection.execute(f"ALTER TABLE effect_queue ADD COLUMN {column} {definition}")
        connection.execute(
            "UPDATE effect_queue SET request = (SELECT request FROM effects WHERE effects.key = effect_queue.key) "
            "WHERE request IS NULL"
        )
        connection.commit()
        connection.close()

    def enqueue(
        self, authorization: str, key: str, target: Any, payload: Mapping[str, Any], expiry: float, *, limit: int = 1
    ) -> None:
        if expiry <= self.clock():
            raise ConnectorDeniedError("authorization expired")
        sources = sorted(provenance_of(target) | provenance_of(payload))
        plain_target = str(unwrap(target))
        plain_payload = unwrap(payload)
        source_set = frozenset(sources)
        if not self.authorize(plain_target, plain_payload, source_set):
            raise ConnectorDeniedError("queued effect not authorized at enqueue")
        request = _request_fingerprint(self.declaration, plain_target, plain_payload, expiry)
        connection = self.ledger._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            reservation = self.ledger._reserve_on(
                connection, key, authorization, limit, self.declaration.trusted_cost, request
            )
            existing = connection.execute("SELECT * FROM effect_queue WHERE key = ?", (key,)).fetchone()
            if existing is not None:
                if existing["authorization"] != authorization or existing["request"] != request:
                    raise ReservationError("idempotency key was reused for a different queued request")
                if reservation.created:
                    connection.execute(
                        "UPDATE effect_queue SET status = 'queued', delivered = 0, claim_owner = NULL, "
                        "claim_token = NULL, claim_deadline = NULL WHERE key = ?",
                        (key,),
                    )
                connection.commit()
                return
            connection.execute(
                "INSERT INTO effect_queue(key, authorization, target, payload, sources, expiry, request) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    key,
                    authorization,
                    plain_target,
                    json.dumps(plain_payload, sort_keys=True, separators=(",", ":")),
                    json.dumps(sources, separators=(",", ":")),
                    expiry,
                    request,
                ),
            )
            self.crash_hook("enqueue_before_commit")
            connection.commit()
            self.crash_hook("enqueue_after_commit")
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def request_fingerprint(self, target: str, payload: Mapping[str, Any], expiry: float) -> str:
        return _request_fingerprint(self.declaration, target, payload, expiry)

    def recover(self) -> dict[str, int]:
        """Recover expired claims; pre-send claims requeue, send-intent claims become uncertain."""
        connection = self.ledger._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            now = self.clock()
            requeued = connection.execute(
                "UPDATE effect_queue SET status = 'queued', claim_owner = NULL, claim_token = NULL, "
                "claim_deadline = NULL WHERE status = 'claimed' AND claim_deadline <= ? "
                "AND key IN (SELECT key FROM effects WHERE state = 'reserved')",
                (now,),
            ).rowcount
            uncertain = connection.execute(
                "UPDATE effects SET state = 'uncertain' WHERE state = 'in_flight' AND key IN "
                "(SELECT key FROM effect_queue WHERE status = 'sending' AND claim_deadline <= ?)",
                (now,),
            ).rowcount
            connection.execute(
                "UPDATE effect_queue SET status = 'uncertain' WHERE status = 'sending' AND claim_deadline <= ?",
                (now,),
            )
            connection.commit()
            return {"requeued": requeued, "uncertain": uncertain}
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def deliver(
        self,
        key: str,
        handler: Callable[[str, Mapping[str, Any], str], Any],
        *,
        worker_id: str | None = None,
    ) -> Any:
        owner = worker_id or uuid.uuid4().hex
        token, row, replay = self._claim(key, owner)
        if replay is not None:
            return replay
        self.crash_hook("claim_after_commit")
        payload = json.loads(row["payload"])
        sources = frozenset(json.loads(row["sources"]))
        try:
            if row["expiry"] <= self.clock():
                self._rollback_claim(key, token, "authorization expired at worker")
            if not self.authorize(row["target"], payload, sources):
                self._rollback_claim(key, token, "queued effect no longer authorized")
        except ConnectorDeniedError:
            raise
        except BaseException:
            self._rollback_claim(key, token, None)
            raise
        self._begin_send(key, token)
        self.crash_hook("send_intent_after_commit")
        try:
            result = handler(row["target"], payload, key)
        except BaseException:
            self._mark_uncertain(key, token)
            raise
        self.crash_hook("handler_after_return")
        receipt = {"result": result, "target": row["target"]}
        self._commit_delivery(key, token, receipt)
        self.crash_hook("receipt_after_commit")
        return receipt

    def reconcile(self, key: str, lookup: Callable[[str], RemoteReceiptEvidence | None]) -> Any | None:
        """Commit authoritative evidence only when its key and request fingerprint match."""
        connection = self.ledger._connect()
        try:
            row = connection.execute(
                "SELECT q.claim_token, q.target, q.request, e.state, e.receipt FROM effect_queue q "
                "JOIN effects e ON e.key = q.key WHERE q.key = ?",
                (key,),
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            raise ReservationError("unknown queue message")
        if row["state"] == "committed":
            return json.loads(row["receipt"] or "null")
        if row["state"] not in {"in_flight", "uncertain"} or row["claim_token"] is None:
            return None
        evidence = lookup(key)
        if evidence is None:
            return None
        if not isinstance(evidence, RemoteReceiptEvidence):
            raise ReservationError("remote lookup did not return fingerprint-bound evidence")
        if evidence.key != key or evidence.request_fingerprint != row["request"]:
            raise ReservationError("remote receipt evidence does not match queued request")
        receipt = {"result": evidence.result, "target": row["target"]}
        self._commit_delivery(key, row["claim_token"], receipt)
        return receipt

    def _claim(self, key: str, owner: str) -> tuple[str, sqlite3.Row, Any | None]:
        connection = self.ledger._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT q.*, e.state AS effect_state, e.receipt FROM effect_queue q "
                "JOIN effects e ON e.key = q.key WHERE q.key = ?",
                (key,),
            ).fetchone()
            if row is None:
                raise ReservationError("unknown queue message")
            if row["effect_state"] == "committed":
                connection.commit()
                return "", row, json.loads(row["receipt"] or "null")
            if row["effect_state"] == "uncertain" or row["status"] == "uncertain":
                raise EffectMayHaveOccurred("previous queue delivery outcome is uncertain")
            if row["effect_state"] == "rolled_back":
                raise ReservationError("queue message reservation was rolled back")
            now = self.clock()
            if row["status"] in {"claimed", "sending"}:
                if row["claim_deadline"] is None or row["claim_deadline"] > now:
                    raise EffectMayHaveOccurred("queue delivery already claimed")
                if row["status"] == "sending" or row["effect_state"] == "in_flight":
                    connection.execute("UPDATE effects SET state = 'uncertain' WHERE key = ?", (key,))
                    connection.execute("UPDATE effect_queue SET status = 'uncertain' WHERE key = ?", (key,))
                    connection.commit()
                    raise EffectMayHaveOccurred("expired send intent has an uncertain outcome")
            token = uuid.uuid4().hex
            connection.execute(
                "UPDATE effect_queue SET status = 'claimed', claim_owner = ?, claim_token = ?, "
                "claim_deadline = ? WHERE key = ?",
                (owner, token, now + self.claim_ttl, key),
            )
            connection.commit()
            return token, row, None
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _rollback_claim(self, key: str, token: str, reason: str | None) -> None:
        connection = self.ledger._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            changed = connection.execute(
                "UPDATE effects SET state = 'rolled_back' WHERE key = ? AND state = 'reserved'", (key,)
            ).rowcount
            queue_changed = connection.execute(
                "UPDATE effect_queue SET status = 'cancelled', claim_owner = NULL, claim_token = NULL, "
                "claim_deadline = NULL WHERE key = ? AND claim_token = ? AND status = 'claimed'",
                (key, token),
            ).rowcount
            if changed != 1 or queue_changed != 1:
                raise EffectMayHaveOccurred("claim changed before safe rollback")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
        if reason is not None:
            raise ConnectorDeniedError(reason)

    def _begin_send(self, key: str, token: str) -> None:
        self._paired_transition(key, token, "reserved", "in_flight", "claimed", "sending")

    def _mark_uncertain(self, key: str, token: str) -> None:
        self._paired_transition(key, token, "in_flight", "uncertain", "sending", "uncertain")

    def _paired_transition(
        self, key: str, token: str, effect_from: str, effect_to: str, queue_from: str, queue_to: str
    ) -> None:
        connection = self.ledger._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            effect_changed = connection.execute(
                "UPDATE effects SET state = ? WHERE key = ? AND state = ?", (effect_to, key, effect_from)
            ).rowcount
            queue_changed = connection.execute(
                "UPDATE effect_queue SET status = ? WHERE key = ? AND claim_token = ? AND status = ?",
                (queue_to, key, token, queue_from),
            ).rowcount
            if effect_changed != 1 or queue_changed != 1:
                raise EffectMayHaveOccurred("worker lost its queue claim")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _commit_delivery(self, key: str, token: str, receipt: Any) -> None:
        encoded = json.dumps(receipt, sort_keys=True, separators=(",", ":"))
        connection = self.ledger._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            effect_changed = connection.execute(
                "UPDATE effects SET state = 'committed', receipt = ? WHERE key = ? AND state IN ('in_flight','uncertain')",
                (encoded, key),
            ).rowcount
            queue_changed = connection.execute(
                "UPDATE effect_queue SET status = 'delivered', delivered = 1 WHERE key = ? AND claim_token = ? "
                "AND status IN ('sending','uncertain')",
                (key, token),
            ).rowcount
            if effect_changed != 1 or queue_changed != 1:
                raise EffectMayHaveOccurred("could not durably record delivery receipt")
            self.crash_hook("receipt_before_commit")
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()


def _request_fingerprint(
    declaration: ConnectorDeclaration, target: str, payload: Mapping[str, Any], expiry: float | None = None
) -> str:
    request = {
        "connector": declaration.name,
        "operation": declaration.operation,
        "target": target,
        "payload": canonicalize_value(payload),
    }
    if expiry is not None:
        request["expiry"] = expiry
    encoded = json.dumps(request, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(encoded).hexdigest()
