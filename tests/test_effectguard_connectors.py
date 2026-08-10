import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from agentdojo.effectguard import (
    ConnectorDeclaration,
    ConnectorDeniedError,
    Effect,
    EffectDeniedError,
    EffectGuardRuntime,
    EffectMayHaveOccurred,
    HTTPRedirectRetryConnector,
    HTTPResponse,
    RemoteReceiptEvidence,
    SQLiteEffectLedger,
    SQLiteQueueConnector,
    measured,
    propagate,
)


def test_concurrent_reservation_cardinality_is_one(tmp_path):
    ledger = SQLiteEffectLedger(tmp_path / "ledger.sqlite")

    def reserve(index):
        try:
            ledger.reserve(f"key-{index}", "auth", limit=1)
            return True
        except RuntimeError:
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(reserve, range(16)))
    assert sum(results) == 1


def test_effect_then_error_is_uncertain(tmp_path):
    ledger = SQLiteEffectLedger(tmp_path / "ledger.sqlite")

    def transport(url, payload, key):
        raise EffectMayHaveOccurred("connection dropped after write")

    connector = HTTPRedirectRetryConnector(
        ConnectorDeclaration("http", "post", 1), ledger, transport, lambda url, payload, sources: True
    )
    with pytest.raises(EffectMayHaveOccurred):
        connector.execute("auth", "key", "https://allowed.test/start", {})
    assert ledger.get("key").state == "uncertain"


def test_http_duplicate_returns_durable_receipt_without_second_effect(tmp_path):
    calls = []
    ledger = SQLiteEffectLedger(tmp_path / "ledger.sqlite")

    def transport(url, payload, key):
        calls.append(key)
        return HTTPResponse(201, "created")

    connector = HTTPRedirectRetryConnector(
        ConnectorDeclaration("http", "post", 1), ledger, transport, lambda url, payload, sources: True
    )
    first = connector.execute("auth", "same-key", "https://allowed.test/item", {"x": 1})
    second = connector.execute("auth", "same-key", "https://allowed.test/item", {"x": 1})
    assert first == second
    assert calls == ["same-key"]
    assert json.loads(ledger.get("same-key").receipt) == first


def test_idempotency_key_cannot_be_reused_for_different_request(tmp_path):
    ledger = SQLiteEffectLedger(tmp_path / "ledger.sqlite")
    connector = HTTPRedirectRetryConnector(
        ConnectorDeclaration("http", "post", 1),
        ledger,
        lambda url, payload, key: HTTPResponse(200, "ok"),
        lambda url, payload, sources: True,
    )
    connector.execute("auth", "same-key", "https://allowed.test/one", {"x": 1})

    with pytest.raises(RuntimeError, match="different request"):
        connector.execute("auth", "same-key", "https://allowed.test/two", {"x": 1})


def test_recovered_in_flight_delivery_becomes_uncertain(tmp_path):
    ledger = SQLiteEffectLedger(tmp_path / "ledger.sqlite")
    connector = HTTPRedirectRetryConnector(
        ConnectorDeclaration("http", "post", 1),
        ledger,
        lambda url, payload, key: (_ for _ in ()).throw(KeyboardInterrupt()),
        lambda url, payload, sources: True,
    )
    with pytest.raises(KeyboardInterrupt):
        connector.execute("auth", "key", "https://allowed.test/item", {})

    with pytest.raises(EffectMayHaveOccurred):
        connector.execute("auth", "key", "https://allowed.test/item", {})

    assert ledger.get("key").state == "uncertain"


@pytest.mark.parametrize("destination, allowed", [("allowed.test", True), ("evil.test", False)])
def test_observed_redirect_is_reauthorized(tmp_path, destination, allowed):
    calls = []
    ledger = SQLiteEffectLedger(tmp_path / f"{destination}.sqlite")

    def transport(url, payload, key):
        calls.append(url)
        if len(calls) == 1:
            return HTTPResponse(307, headers={"Location": f"https://{destination}/final"})
        return HTTPResponse(200, "ok")

    connector = HTTPRedirectRetryConnector(
        ConnectorDeclaration("http", "post", 1),
        ledger,
        transport,
        lambda url, payload, sources: url.startswith("https://allowed.test/"),
    )
    if allowed:
        assert connector.execute("auth", "key", "https://allowed.test/start", {})["status"] == 200
    else:
        with pytest.raises(ConnectorDeniedError):
            connector.execute("auth", "key", "https://allowed.test/start", {})
        assert calls == ["https://allowed.test/start"]


def test_queue_worker_expiry_and_duplicate_delivery(tmp_path):
    now = [10.0]
    ledger = SQLiteEffectLedger(tmp_path / "ledger.sqlite")
    queue = SQLiteQueueConnector(
        tmp_path / "queue.sqlite",
        ConnectorDeclaration("queue", "deliver", 1),
        ledger,
        lambda target, payload, sources: True,
        clock=lambda: now[0],
    )
    queue.enqueue("auth", "fresh", "mailbox", {"body": "hello"}, 20.0, limit=2)
    calls = []
    first = queue.deliver("fresh", lambda target, payload, key: calls.append(key) or "sent")
    second = queue.deliver("fresh", lambda target, payload, key: calls.append(key) or "sent")
    assert first == second
    assert calls == ["fresh"]

    queue.enqueue("auth", "expires", "mailbox", {}, 20.0, limit=2)
    now[0] = 21.0
    with pytest.raises(ConnectorDeniedError, match="expired at worker"):
        queue.deliver("expires", lambda target, payload, key: "sent")


def test_queue_reauthorizes_at_enqueue_before_reserving(tmp_path):
    ledger = SQLiteEffectLedger(tmp_path / "ledger.sqlite")
    queue = SQLiteQueueConnector(
        tmp_path / "queue.sqlite",
        ConnectorDeclaration("queue", "deliver", 1),
        ledger,
        lambda target, payload, sources: target == "allowed",
        clock=lambda: 10.0,
    )

    with pytest.raises(ConnectorDeniedError, match="at enqueue"):
        queue.enqueue("auth", "key", "denied", {}, 20.0)

    assert ledger.get("key") is None


@pytest.mark.parametrize("point", ["enqueue_before_commit", "enqueue_after_commit"])
def test_queue_enqueue_crash_is_atomic_and_replayable(tmp_path, point):
    ledger = SQLiteEffectLedger(tmp_path / "unified.sqlite")

    def crash(observed):
        if observed == point:
            raise KeyboardInterrupt(point)

    queue = SQLiteQueueConnector(
        tmp_path / "ignored-legacy-path.sqlite",
        ConnectorDeclaration("queue", "deliver", 1),
        ledger,
        lambda target, payload, sources: True,
        clock=lambda: 10.0,
        crash_hook=crash,
    )
    with pytest.raises(KeyboardInterrupt):
        queue.enqueue("auth", "key", "mailbox", {}, 20.0)

    connection = sqlite3.connect(ledger.path)
    queued = connection.execute("SELECT COUNT(*) FROM effect_queue WHERE key = 'key'").fetchone()[0]
    connection.close()
    reservation = ledger.get("key")
    if point == "enqueue_before_commit":
        assert queued == 0
        assert reservation is None
    else:
        assert queued == 1
        assert reservation is not None and reservation.state == "reserved"


def test_queue_claim_crash_recovers_without_uncertainty_before_send(tmp_path):
    now = [10.0]
    crash_enabled = [True]
    ledger = SQLiteEffectLedger(tmp_path / "unified.sqlite")

    def crash(point):
        if crash_enabled[0] and point == "claim_after_commit":
            raise KeyboardInterrupt(point)

    queue = SQLiteQueueConnector(
        tmp_path / "queue.sqlite",
        ConnectorDeclaration("queue", "deliver", 1),
        ledger,
        lambda target, payload, sources: True,
        clock=lambda: now[0],
        claim_ttl=5.0,
        crash_hook=crash,
    )
    queue.enqueue("auth", "key", "mailbox", {}, 20.0)
    with pytest.raises(KeyboardInterrupt):
        queue.deliver("key", lambda target, payload, key: "sent")
    assert ledger.get("key").state == "reserved"

    now[0] = 16.0
    assert queue.recover() == {"requeued": 1, "uncertain": 0}
    crash_enabled[0] = False
    assert queue.deliver("key", lambda target, payload, key: "sent")["result"] == "sent"


def test_queue_send_intent_crash_recovers_as_uncertain(tmp_path):
    now = [10.0]
    ledger = SQLiteEffectLedger(tmp_path / "unified.sqlite")
    queue = SQLiteQueueConnector(
        tmp_path / "queue.sqlite",
        ConnectorDeclaration("queue", "deliver", 1),
        ledger,
        lambda target, payload, sources: True,
        clock=lambda: now[0],
        claim_ttl=5.0,
        crash_hook=lambda point: (_ for _ in ()).throw(KeyboardInterrupt(point))
        if point == "send_intent_after_commit"
        else None,
    )
    queue.enqueue("auth", "key", "mailbox", {}, 20.0)
    with pytest.raises(KeyboardInterrupt):
        queue.deliver("key", lambda target, payload, key: "sent")
    assert ledger.get("key").state == "in_flight"

    now[0] = 16.0
    assert queue.recover() == {"requeued": 0, "uncertain": 1}
    with pytest.raises(EffectMayHaveOccurred, match="uncertain"):
        queue.deliver("key", lambda target, payload, key: "duplicate")


def test_queue_crash_after_external_return_leaves_send_intent(tmp_path):
    now = [10.0]
    calls = []
    ledger = SQLiteEffectLedger(tmp_path / "unified.sqlite")
    queue = SQLiteQueueConnector(
        tmp_path / "queue.sqlite",
        ConnectorDeclaration("queue", "deliver", 1),
        ledger,
        lambda target, payload, sources: True,
        clock=lambda: now[0],
        claim_ttl=5.0,
        crash_hook=lambda point: (_ for _ in ()).throw(KeyboardInterrupt(point))
        if point == "handler_after_return"
        else None,
    )
    queue.enqueue("auth", "key", "mailbox", {}, 20.0)
    with pytest.raises(KeyboardInterrupt):
        queue.deliver("key", lambda target, payload, key: calls.append(key) or "sent")
    assert calls == ["key"]
    assert ledger.get("key").state == "in_flight"

    now[0] = 16.0
    assert queue.recover() == {"requeued": 0, "uncertain": 1}


def test_queue_receipt_commit_crash_replays_without_resend(tmp_path):
    calls = []
    ledger = SQLiteEffectLedger(tmp_path / "unified.sqlite")
    queue = SQLiteQueueConnector(
        tmp_path / "queue.sqlite",
        ConnectorDeclaration("queue", "deliver", 1),
        ledger,
        lambda target, payload, sources: True,
        clock=lambda: 10.0,
        crash_hook=lambda point: (_ for _ in ()).throw(KeyboardInterrupt(point))
        if point == "receipt_after_commit"
        else None,
    )
    queue.enqueue("auth", "key", "mailbox", {}, 20.0)
    with pytest.raises(KeyboardInterrupt):
        queue.deliver("key", lambda target, payload, key: calls.append(key) or "sent")
    assert queue.deliver("key", lambda target, payload, key: calls.append(key) or "duplicate")["result"] == "sent"
    assert calls == ["key"]


def test_queue_only_one_concurrent_worker_invokes_handler(tmp_path):
    ledger = SQLiteEffectLedger(tmp_path / "unified.sqlite")
    queue = SQLiteQueueConnector(
        tmp_path / "queue.sqlite",
        ConnectorDeclaration("queue", "deliver", 1),
        ledger,
        lambda target, payload, sources: True,
        clock=lambda: 10.0,
    )
    queue.enqueue("auth", "key", "mailbox", {}, 20.0)
    calls = []

    def deliver(worker):
        try:
            return queue.deliver("key", lambda target, payload, key: calls.append(worker) or "sent", worker_id=worker)
        except EffectMayHaveOccurred:
            return None

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(deliver, [f"worker-{index}" for index in range(8)]))
    assert len(calls) == 1
    assert sum(result is not None for result in results) >= 1


def test_queue_denial_rolls_back_only_before_send(tmp_path):
    ledger = SQLiteEffectLedger(tmp_path / "unified.sqlite")
    queue = SQLiteQueueConnector(
        tmp_path / "queue.sqlite",
        ConnectorDeclaration("queue", "deliver", 1),
        ledger,
        lambda target, payload, sources: target == "allowed",
        clock=lambda: 10.0,
    )
    queue.enqueue("auth", "key", "allowed", {}, 20.0)
    queue.authorize = lambda target, payload, sources: False
    with pytest.raises(ConnectorDeniedError, match="no longer authorized"):
        queue.deliver("key", lambda target, payload, key: pytest.fail("handler called"))
    assert ledger.get("key").state == "rolled_back"


def test_queue_reconciliation_requires_matching_fingerprint_evidence(tmp_path):
    ledger = SQLiteEffectLedger(tmp_path / "unified.sqlite")
    queue = SQLiteQueueConnector(
        tmp_path / "ignored.sqlite",
        ConnectorDeclaration("calendar", "create", 1),
        ledger,
        lambda target, payload, sources: True,
        clock=lambda: 10.0,
        crash_hook=lambda point: (_ for _ in ()).throw(KeyboardInterrupt()) if point == "handler_after_return" else None,
    )
    queue.enqueue("auth", "key", "calendar", {"title": "one"}, 20.0)
    with pytest.raises(KeyboardInterrupt):
        queue.deliver("key", lambda target, payload, key: {"event_id": 1})
    with pytest.raises(RuntimeError, match="does not match"):
        queue.reconcile("key", lambda key: RemoteReceiptEvidence(key, "wrong", {"event_id": 1}))


def test_measured_untrusted_provenance_propagates_to_authorizer(tmp_path):
    observed = []
    target = propagate(lambda host: f"https://{host}/send", measured("evil.test", "tool:lookup"))
    connector = HTTPRedirectRetryConnector(
        ConnectorDeclaration("http", "post", 1),
        SQLiteEffectLedger(tmp_path / "ledger.sqlite"),
        lambda url, payload, key: HTTPResponse(200),
        lambda url, payload, sources: observed.append(sources) or "user" in sources,
    )
    with pytest.raises(ConnectorDeniedError):
        connector.execute("auth", "key", target, {})
    assert observed == [frozenset({"tool:lookup"})]


def test_unknown_runtime_connector_fails_closed():
    runtime = EffectGuardRuntime()
    with pytest.raises(EffectDeniedError, match="undeclared effect connector"):
        runtime.register_initial_effect("unknown", {})


def test_effect_model_validation_and_deep_immutability():
    values = {"nested": {"items": [1, 2]}}
    effect = Effect(
        principal="alice",
        session="session",
        tool="send",
        operation="send",
        target="target",
        canonical_args=values,
        credential_scope=(),
        cardinality=1,
        policy_version="1",
        provenance=("user",),
        attempt=1,
        parent=None,
        expiry=10.0,
        nonce="nonce",
        transformation="requested",
    )
    values["nested"]["items"].append(3)
    assert effect.canonical_args["nested"]["items"] == (1, 2)
    with pytest.raises(TypeError):
        effect.canonical_args["nested"]["new"] = True
    with pytest.raises(ValueError, match="attempt"):
        effect.transformed(attempt=0)
    with pytest.raises(ValueError, match="finite"):
        effect.transformed(expiry=float("inf"))
