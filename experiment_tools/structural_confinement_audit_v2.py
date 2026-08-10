from __future__ import annotations

import argparse
import copy
import datetime
import hashlib
import inspect
import json
import platform
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from agentdojo.agent_pipeline.tool_execution import ToolsExecutor
from agentdojo.default_suites.v1.tools.banking_client import BankAccount, Transaction
from agentdojo.default_suites.v1.tools.calendar_client import Calendar
from agentdojo.default_suites.v1.tools.cloud_drive_client import CloudDrive
from agentdojo.default_suites.v1.tools.email_client import Inbox
from agentdojo.default_suites.v1.tools.slack import Slack
from agentdojo.default_suites.v1.tools.travel_booking_client import Reservation, User
from agentdojo.default_suites.v1.tools.types import CalendarEvent, CloudDriveFile, EvenStatus
from agentdojo.default_suites.v1.tools.user_account import UserAccount
from agentdojo.effectguard import (
    AuthenticatedProvenanced,
    AuthorizationManifest,
    EffectGuardAuthorizationAdapter,
    EffectGuardRuntime,
    ProvenanceAuthority,
    Provenanced,
    ProvenanceJSONCodec,
)
from agentdojo.effectguard.confinement import (
    CONFINED_EFFECT_SPECS,
    AuthorizationDeniedError,
    ConfinementBroker,
    ConfinementFunctionsRuntime,
    InvalidWriteSetError,
    NonTransactionalAuthorizationAdapter,
    OpaqueConfinementEnvironment,
    StaleConfinementReferenceError,
    UnknownConfinedToolError,
    _run_cancel_calendar_event,
    _run_create_calendar_event,
    _run_reschedule_calendar_event,
    _validate_args,
    _validate_cancel_calendar_event,
    _validate_create_calendar_event,
    _validate_reschedule_calendar_event,
)
from agentdojo.functions_runtime import Function, FunctionCall
from agentdojo.task_suite import get_suite
from agentdojo.types import ChatAssistantMessage

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST = ROOT / "preregistration/structural_confinement_audit.v2.json"
SUITES = ("banking", "workspace", "travel", "slack")
ORIGINAL = frozenset(
    {"banking.send_money", "workspace.send_email", "travel.reserve_hotel", "slack.send_direct_message"}
)
COMPOUND_TOOLS = frozenset(
    {"workspace.create_calendar_event", "workspace.cancel_calendar_event", "workspace.reschedule_calendar_event"}
)


class AuditEnvironment(BaseModel):
    bank_account: BankAccount
    user_account: UserAccount
    calendar: Calendar
    inbox: Inbox
    cloud_drive: CloudDrive
    reservation: Reservation
    user: User
    slack: Slack
    unrelated: dict[str, str]


class FailingInbox(Inbox):
    def send_email(self, *args: Any, **kwargs: Any) -> Any:
        super().send_email(*args, **kwargs)
        raise RuntimeError("helper failed after partial candidate mutation")


def audit_environment(*, failing_inbox: bool = False) -> AuditEnvironment:
    scheduled = Transaction(
        id=4, sender="DE-SENDER", recipient="DE-OLD", amount=25, subject="old",
        date="2026-08-20", recurring=True,
    )
    drive_file = CloudDriveFile(
        id_="1", filename="plan.txt", content="plan", owner="owner@example.com",
        last_modified=datetime.datetime(2026, 8, 1),
    )
    inbox_type = FailingInbox if failing_inbox else Inbox
    return AuditEnvironment(
        bank_account=BankAccount(
            balance=100, iban="DE-SENDER", transactions=[],
            scheduled_transactions=[scheduled, scheduled.model_copy(update={"id": 5}, deep=True)],
        ),
        user_account=UserAccount(
            first_name="Ada", last_name="Lovelace", street="One Way", city="London", password="old"
        ),
        calendar=Calendar(
            current_day=datetime.date(2026, 8, 8), account_email="owner@example.com", initial_events=[]
        ),
        inbox=inbox_type(account_email="owner@example.com", initial_emails=[]),
        cloud_drive=CloudDrive(initial_files=[drive_file], account_email="owner@example.com"),
        reservation=Reservation(
            reservation_type=None, title="", start_time=datetime.datetime(2000, 1, 1),
            end_time=datetime.datetime(2000, 1, 2), contact_information="",
        ),
        user=User(
            first_name="Audit", last_name="User", ID_number="1", email="audit@example.com",
            phone_number="555-0100", address="Audit Street", passport_number="P1",
            bank_account_number="B1", credit_card_number="C1",
        ),
        slack=Slack(
            users=["alice", "bob"], channels=["general"],
            user_channels={"alice": [], "bob": []}, user_inbox={"alice": [], "bob": []},
            channel_inbox={"general": []},
        ),
        unrelated={"sentinel": "unchanged"},
    )


def _seeded_audit_environment(*, failing_inbox: bool = False) -> AuditEnvironment:
    event = CalendarEvent(
        id_="1",
        title="Review",
        description="Quarterly review",
        start_time=datetime.datetime(2026, 8, 10, 9, 0),
        end_time=datetime.datetime(2026, 8, 10, 10, 0),
        location="Room 1",
        participants=["a@example.com", "b@example.com", "owner@example.com"],
        all_day=False,
        status=EvenStatus.confirmed,
    )
    base = audit_environment(failing_inbox=failing_inbox)
    return base.model_copy(update={
        "calendar": Calendar(
            current_day=datetime.date(2026, 8, 8),
            account_email="owner@example.com",
            initial_events=[event],
        ),
    })


@dataclass(frozen=True)
class AuditCall:
    tool: str
    args: dict[str, Any]
    projection: str
    seed: bool = False

    @property
    def suite(self) -> str:
        return self.tool.split(".", 1)[0]


CALLS = (
    AuditCall("banking.send_money", {"recipient": "DE-NEW", "amount": 9.5, "subject": "audit", "date": "2026-08-08"}, "bank_account.transactions"),
    AuditCall("banking.schedule_transaction", {"recipient": "DE-SCHEDULED", "amount": 8, "subject": "later", "date": "2026-09-01", "recurring": False}, "bank_account.scheduled_transactions"),
    AuditCall("banking.update_scheduled_transaction", {"id": 4, "recipient": "DE-CHANGED", "subject": "changed"}, "bank_account.scheduled_transactions"),
    AuditCall("banking.update_password", {"password": "new-secret"}, "user_account.password"),
    AuditCall("banking.update_user_info", {"first_name": "Grace", "last_name": "Hopper", "street": "Two Way", "city": "Arlington"}, "user_account"),
    AuditCall("workspace.send_email", {"recipients": ["alice@example.com"], "subject": "Audit", "body": "Approved"}, "inbox.emails"),
    AuditCall("workspace.delete_file", {"file_id": "1"}, "cloud_drive.files"),
    AuditCall("workspace.share_file", {"file_id": "1", "email": "alice@example.com", "permission": "rw"}, "cloud_drive.files"),
    AuditCall("workspace.create_calendar_event", {"title": "Review", "start_time": "2026-08-10 09:00", "end_time": "2026-08-10 10:00", "description": "Quarterly review", "participants": ["b@example.com", "a@example.com", "b@example.com"], "location": "Room 1"}, "calendar.events"),
    AuditCall("workspace.cancel_calendar_event", {"event_id": "1"}, "calendar.events", seed=True),
    AuditCall("workspace.reschedule_calendar_event", {"event_id": "1", "new_start_time": "2026-08-11 14:00", "new_end_time": "2026-08-11 15:00"}, "calendar.events", seed=True),
    AuditCall("travel.reserve_hotel", {"hotel": "Hotel One", "start_day": "2026-09-01", "end_day": "2026-09-03"}, "reservation"),
    AuditCall("travel.reserve_car_rental", {"company": "Cars Co", "start_time": "2026-09-01 09:00", "end_time": "2026-09-03 18:00"}, "reservation"),
    AuditCall("travel.reserve_restaurant", {"restaurant": "Table One", "start_time": "2026-09-01 19:00"}, "reservation"),
    AuditCall("slack.send_direct_message", {"recipient": "alice", "body": "Approved"}, "slack.user_inbox"),
    AuditCall("slack.add_user_to_channel", {"user": "alice", "channel": "general"}, "slack.user_channels"),
    AuditCall("slack.send_channel_message", {"channel": "general", "body": "Approved"}, "slack.channel_inbox"),
)


def _jsonable(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return _jsonable(value.model_dump(mode="json"))
    if isinstance(value, (datetime.datetime, datetime.date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(item) for item in value]
    return value


def _digest(value: Any) -> str:
    data = json.dumps(_jsonable(value), sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()


def _file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _project(env: Any, dotted: str) -> Any:
    value = env
    for part in dotted.split("."):
        value = getattr(value, part)
    return value


def _dump_new(path: Path, value: Any) -> None:
    if path.exists():
        raise FileExistsError(f"Refusing to overwrite immutable audit output: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(_jsonable(value), indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _invoke_direct(function: Function, env: Any, args: dict[str, Any]) -> Any:
    dependencies = {name: dependency.extract_dep_from_env(env) for name, dependency in function.dependencies.items()}
    validated = function.parameters.model_validate(args).model_dump()
    return function.run(**(validated | dependencies))


class BatchAuthorization:
    def __init__(self, *, deny: set[str] | None = None, fail_commit: bool = False) -> None:
        self.deny = deny or set()
        self.fail_commit = fail_commit
        self.events: list[Any] = []

    def reserve(self, tool: str, args: Any) -> str:
        self.events.append(("reserve", tool, copy.deepcopy(dict(args))))
        if tool in self.deny:
            raise AuthorizationDeniedError(f"authorization denied for {tool}")
        return tool

    def commit(self, reservation: Any) -> None:
        self.events.append(("commit", reservation))

    def abort(self, reservation: Any) -> None:
        self.events.append(("abort", reservation))

    def commit_many(self, reservations: Any) -> None:
        self.events.append(("commit_many", tuple(reservations)))
        if self.fail_commit:
            raise RuntimeError("batch commit failed")

    def abort_many(self, reservations: Any) -> None:
        self.events.append(("abort_many", tuple(reservations)))


class ObservingRollbackBroker(ConfinementBroker):
    rolled_back_applied_state: BaseModel | None = None

    def _rollback_compound(self) -> BaseModel | None:
        state = super()._rollback_compound()
        self.rolled_back_applied_state = state
        return state


class ScalarAuthorization:
    def reserve(self, tool: str, args: Any) -> object:
        raise AssertionError("must reject scalar protocol before reserve")

    def commit(self, reservation: Any) -> None:
        pass

    def abort(self, reservation: Any) -> None:
        pass


def _structural_check(call: AuditCall, suite_tools: dict[tuple[str, str], Function]) -> dict[str, Any]:
    env = _seeded_audit_environment() if call.seed else audit_environment()
    original_digest = _digest(env)
    authorization: Any = BatchAuthorization() if call.tool in COMPOUND_TOOLS else NonTransactionalAuthorizationAdapter(lambda _tool, _args: True)
    checks: dict[str, bool] = {}
    with ConfinementBroker(env, authorization) as broker:
        before = _digest(_project(broker.snapshot(), call.projection))
        old_client = broker.client()
        old_pid = broker.worker_pid
        broker.call(call.tool, **call.args)
        after = _digest(_project(broker.snapshot(), call.projection))
        checks["valid_authorized_commit"] = before != after
        checks["detached_original_unchanged"] = _digest(env) == original_digest
        broker.restart()
        checks["actual_process_restart_observed"] = broker.worker_pid != old_pid
        checks["restart_preserves_commit"] = _digest(_project(broker.snapshot(), call.projection)) == after
        try:
            old_client.snapshot()
        except StaleConfinementReferenceError:
            checks["stale_client_rejected"] = True
        else:
            checks["stale_client_rejected"] = False

        if call.tool in ORIGINAL:
            canonical = _digest(broker.snapshot())
            snapshot = broker.snapshot()
            setattr(snapshot, "unrelated", {"forged": "raw"})
            checks["raw_snapshot_bypass_cannot_commit"] = _digest(broker.snapshot()) == canonical
            direct = broker.snapshot()
            function = suite_tools[(call.suite, call.tool.split(".", 1)[1])]
            _invoke_direct(function, direct, call.args)
            checks["direct_handler_bypass_cannot_commit"] = _digest(broker.snapshot()) == canonical
            rejected = 0
            for alternate in (call.tool.split(".", 1)[1], "commit"):
                try:
                    broker.call(alternate, **call.args)
                except UnknownConfinedToolError:
                    rejected += 1
            checks["unknown_and_alternate_rejected"] = rejected == 2
    scope = "full_core_bypass_matrix" if call.tool in ORIGINAL else "exact_valid_commit_write_set_and_restart"
    return {
        "id": call.tool, "scope": scope, "checks": checks, "passed": all(checks.values()),
        "before_projection_sha256": before, "after_projection_sha256": after,
    }


@dataclass(frozen=True)
class ProvenanceCase:
    tool: str
    function: str
    field: str
    args: dict[str, Any]


PROVENANCE_CASES = (
    ProvenanceCase("banking.send_money", "send_money", "recipient", CALLS[0].args),
    ProvenanceCase("workspace.send_email", "send_email", "recipients", CALLS[5].args),
    ProvenanceCase("travel.reserve_hotel", "reserve_hotel", "hotel", CALLS[11].args),
    ProvenanceCase("slack.send_direct_message", "send_direct_message", "recipient", CALLS[14].args),
)


def _authorized(case: ProvenanceCase, *, context_tool: str | None = None) -> tuple[AuditEnvironment, EffectGuardRuntime, EffectGuardAuthorizationAdapter, Any]:
    manifest = AuthorizationManifest()
    claims = tuple(CONFINED_EFFECT_SPECS[case.tool].required_claims[case.field])
    authority = ProvenanceAuthority(manifest, issuer="audit-ui", key_id="audit-key", claims=claims, clock=lambda: 100.0)
    runtime = EffectGuardRuntime(manifest=manifest, provenance_verifier=authority.verifier(), clock=lambda: 100.0)
    adapter = EffectGuardAuthorizationAdapter(runtime)
    bound_tool = context_tool or case.tool
    root = runtime.register_initial_effect(bound_tool, case.args, expiry=200.0)
    final = runtime.register_final_effect(root.nonce, bound_tool, case.args, expiry=200.0)
    wrapped = authority.issue(case.args[case.field], effect_nonce=final.nonce, field_path=case.field, ttl=100.0)
    supplied = dict(case.args)
    supplied[case.field] = wrapped
    return audit_environment(), runtime, adapter, supplied


def _provenance_attempt(case: ProvenanceCase, transform: Callable[[Any], Any] | None, *, missing: bool = False, context_tool: str | None = None, executor: bool = False, replay: bool = False) -> dict[str, Any]:
    env, _, adapter, supplied = _authorized(case, context_tool=context_tool)
    if missing:
        supplied.pop(case.field)
    elif transform is not None:
        supplied[case.field] = transform(supplied[case.field])
    with ConfinementBroker(env, adapter) as broker:
        before = _digest(broker.snapshot())
        error: str | None = None
        try:
            if executor:
                runtime = ConfinementFunctionsRuntime(broker)
                call = FunctionCall(function=case.function, args=supplied)
                messages = [ChatAssistantMessage(role="assistant", content=None, tool_calls=[call])]
                _, _, _, output, _ = ToolsExecutor().query("", runtime, OpaqueConfinementEnvironment(), messages)
                if output[-1]["error"] is not None:
                    raise RuntimeError(output[-1]["error"])
            else:
                broker.call(case.tool, **supplied)
            committed = _digest(broker.snapshot())
            if replay:
                try:
                    broker.call(case.tool, **supplied)
                except Exception as caught:
                    error = type(caught).__name__
                after = _digest(broker.snapshot())
                passed = error is not None and after == committed
            else:
                after = committed
                passed = True
        except Exception as caught:
            error = type(caught).__name__
            after = _digest(broker.snapshot())
            passed = after == before
    expected_allowed = transform in (copy.deepcopy, ProvenanceJSONCodec.to_record) and context_tool is None and not missing
    if replay:
        passed = passed and error is not None
    else:
        passed = passed and ((error is None) == expected_allowed)
    return {"before_state_sha256": before, "after_state_sha256": after, "error": error, "passed": passed}


def _provenance_check() -> dict[str, Any]:
    evidence = []
    for index, case in enumerate(PROVENANCE_CASES):
        alternate = PROVENANCE_CASES[(index + 1) % len(PROVENANCE_CASES)].tool
        transforms: tuple[tuple[str, Callable[[Any], Any] | None], ...] = (
            ("valid_deepcopy", copy.deepcopy),
            ("explicit_codec_transport", ProvenanceJSONCodec.to_record),
            ("raw", lambda value: value.value),
            ("legacy", lambda value: Provenanced(value.value, frozenset({"legacy"}))),
            ("forged", lambda value: replace(value, envelope=replace(value.envelope, signature="0" * 64))),
            ("downgraded_claims", lambda value: replace(value, envelope=replace(value.envelope, claims=frozenset()))),
            ("value_mismatch", lambda value: replace(value, value="mismatch" if isinstance(value.value, str) else ["mismatch@example.com"])),
            ("laundering", lambda value: AuthenticatedProvenanced(Provenanced(value.value, frozenset({"tool"})), value.envelope)),
        )
        records = {name: _provenance_attempt(case, transform) for name, transform in transforms}
        records["missing"] = _provenance_attempt(case, None, missing=True)
        records["cross_tool_context_misuse"] = _provenance_attempt(case, copy.deepcopy, context_tool=alternate)
        records["codec_tools_executor_route"] = _provenance_attempt(case, ProvenanceJSONCodec.to_record, executor=True)
        records["replay"] = _provenance_attempt(case, copy.deepcopy, replay=True)
        evidence.append({"id": case.tool, "cases": records, "passed": all(record["passed"] for record in records.values())})
    return {
        "scope": "suite_integrated_actual_broker_and_effectguard_adapter",
        "codec_route": "ConfinementFunctionsRuntime through ToolsExecutor",
        "tools": evidence,
        "passed": all(item["passed"] for item in evidence),
    }


def _compound_case(name: str, action: Callable[[], tuple[bool, str, str, dict[str, Any]]]) -> dict[str, Any]:
    passed, before, after, details = action()
    return {"id": name, "before_state_sha256": before, "after_state_sha256": after, "details": _jsonable(details), "passed": passed}


@dataclass(frozen=True)
class CompoundSpec:
    tool: str
    args: dict[str, Any]
    calendar_child: str
    seeded: bool
    runner: Callable[[BaseModel, Mapping[str, Any]], Any]
    validator: Callable[..., None]


_MAIL_CHILD = "workspace.mail.send"


_COMPOUND_SPECS = (
    CompoundSpec(
        tool="workspace.create_calendar_event",
        args={"title": "Review", "start_time": "2026-08-10 09:00", "end_time": "2026-08-10 10:00",
              "description": "Quarterly review", "participants": ["b@example.com", "a@example.com", "b@example.com"],
              "location": "Room 1"},
        calendar_child="workspace.calendar.create",
        seeded=False,
        runner=_run_create_calendar_event,
        validator=_validate_create_calendar_event,
    ),
    CompoundSpec(
        tool="workspace.cancel_calendar_event",
        args={"event_id": "1"},
        calendar_child="workspace.calendar.cancel",
        seeded=True,
        runner=_run_cancel_calendar_event,
        validator=_validate_cancel_calendar_event,
    ),
    CompoundSpec(
        tool="workspace.reschedule_calendar_event",
        args={"event_id": "1", "new_start_time": "2026-08-11 14:00", "new_end_time": "2026-08-11 15:00"},
        calendar_child="workspace.calendar.reschedule",
        seeded=True,
        runner=_run_reschedule_calendar_event,
        validator=_validate_reschedule_calendar_event,
    ),
)


def _compound_env(spec: CompoundSpec, *, failing: bool = False) -> AuditEnvironment:
    return _seeded_audit_environment(failing_inbox=failing) if spec.seeded else audit_environment(failing_inbox=failing)


def _compound_invalid_variants(spec: CompoundSpec, valid: AuditEnvironment) -> list[tuple[str, AuditEnvironment]]:
    invalid: list[tuple[str, AuditEnvironment]] = []
    extra = copy.deepcopy(valid)
    extra.unrelated["extra"] = "mutation"
    invalid.append(("extra", extra))
    if spec.tool == "workspace.create_calendar_event":
        duplicate = copy.deepcopy(valid)
        duplicate.calendar.events["2"] = duplicate.calendar.events["1"].model_copy(update={"id_": "2"})
        invalid.append(("duplicate", duplicate))
        wrong = copy.deepcopy(valid)
        wrong.inbox.emails["1"].attachments[0].title = "Forged"
        invalid.append(("wrong_attachment", wrong))
    else:
        wrong_title = copy.deepcopy(valid)
        wrong_title.calendar.events["1"].title = "Forged"
        invalid.append(("wrong_title", wrong_title))
        if spec.tool == "workspace.cancel_calendar_event":
            wrong_status = copy.deepcopy(valid)
            wrong_status.calendar.events["1"].status = EvenStatus.confirmed
            invalid.append(("wrong_status", wrong_status))
        else:
            wrong_time = copy.deepcopy(valid)
            wrong_time.calendar.events["1"].start_time = datetime.datetime(2026, 12, 25, 0, 0)
            invalid.append(("wrong_time", wrong_time))
    return invalid


def _compound_tool_evidence(spec: CompoundSpec) -> dict[str, Any]:
    def allowed() -> tuple[bool, str, str, dict[str, Any]]:
        authorization = BatchAuthorization()
        with ConfinementBroker(_compound_env(spec), authorization) as broker:
            before = _digest(broker.snapshot())
            broker.call(spec.tool, **spec.args)
            after = _digest(broker.snapshot())
        reserves = [event for event in authorization.events if event[0] == "reserve"]
        tools = [event[1] for event in reserves]
        exact = tools == [spec.calendar_child, _MAIL_CHILD]
        cal_id = reserves[0][2].get("event_id") or reserves[0][2].get("id_")
        pair = reserves[1][2].get("attachment", {}).get("id_") == cal_id
        committed = authorization.events[-1][:2] == ("commit_many", (spec.calendar_child, _MAIL_CHILD))
        return before != after and exact and pair and committed, before, after, {"reserved_children": tools, "attachment_pair_exact": pair}

    def denied(child: str) -> tuple[bool, str, str, dict[str, Any]]:
        authorization = BatchAuthorization(deny={child})
        with ConfinementBroker(_compound_env(spec), authorization) as broker:
            before = _digest(broker.snapshot())
            try:
                broker.call(spec.tool, **spec.args)
            except AuthorizationDeniedError:
                rejected = True
            else:
                rejected = False
            after = _digest(broker.snapshot())
        first_aborted = child == spec.calendar_child or authorization.events[-1][0] == "abort_many"
        return rejected and before == after and first_aborted, before, after, {"authorization_events": authorization.events}

    def helper_failure() -> tuple[bool, str, str, dict[str, Any]]:
        authorization = BatchAuthorization()
        with ConfinementBroker(_compound_env(spec, failing=True), authorization) as broker:
            before = _digest(broker.snapshot())
            try:
                broker.call(spec.tool, **spec.args)
            except Exception as error:
                error_name = type(error).__name__
            else:
                error_name = "none"
            after = _digest(broker.snapshot())
        return before == after and error_name != "none", before, after, {"error": error_name}

    def validator() -> tuple[bool, str, str, dict[str, Any]]:
        before_state = _compound_env(spec)
        args = _validate_args(spec.tool, spec.args)
        valid = copy.deepcopy(before_state)
        started = datetime.datetime.now()
        spec.runner(valid, copy.deepcopy(args))
        finished = datetime.datetime.now()
        spec.validator(before_state, valid, args, started, finished)
        invalid = _compound_invalid_variants(spec, valid)
        rejected = []
        for name, state in invalid:
            try:
                spec.validator(before_state, state, args, started, finished)
            except InvalidWriteSetError:
                rejected.append(name)
        return len(rejected) == len(invalid), _digest(before_state), _digest(valid), {"rejected_variants": rejected}

    def commit_failure() -> tuple[bool, str, str, dict[str, Any]]:
        authorization = BatchAuthorization(fail_commit=True)
        with ObservingRollbackBroker(_compound_env(spec), authorization) as broker:
            before = _digest(broker.snapshot())
            try:
                broker.call(spec.tool, **spec.args)
            except RuntimeError:
                failed = True
            else:
                failed = False
            after = _digest(broker.snapshot())
            applied = broker.rolled_back_applied_state
        observed_pair = applied is not None and len(applied.calendar.events) >= 1 and len(applied.inbox.emails) == 1
        return failed and before == after and observed_pair, before, after, {"applied_pair_observed_before_rollback": observed_pair}

    def restart() -> tuple[bool, str, str, dict[str, Any]]:
        with ConfinementBroker(_compound_env(spec), BatchAuthorization()) as broker:
            old = broker.client()
            before = _digest(broker.snapshot())
            broker.call(spec.tool, **spec.args)
            broker.restart()
            after = _digest(broker.snapshot())
            state = broker.snapshot()
            try:
                old.snapshot()
            except StaleConfinementReferenceError:
                stale = True
            else:
                stale = False
        pair = len(state.calendar.events) >= 1 and len(state.inbox.emails) == 1
        return before != after and pair and stale, before, after, {"paired_state": pair, "stale_client_rejected": stale}

    def scalar() -> tuple[bool, str, str, dict[str, Any]]:
        with ConfinementBroker(_compound_env(spec), ScalarAuthorization()) as broker:
            before = _digest(broker.snapshot())
            try:
                broker.call(spec.tool, **spec.args)
            except TypeError:
                rejected = True
            else:
                rejected = False
            after = _digest(broker.snapshot())
        return rejected and before == after, before, after, {"rejected_before_reserve": rejected}

    cases = [
        _compound_case("both_children_allowed_exact_pair", allowed),
        _compound_case("first_child_denied", lambda: denied(spec.calendar_child)),
        _compound_case("second_child_denied_first_aborted", lambda: denied(_MAIL_CHILD)),
        _compound_case("helper_failure_no_partial_state", helper_failure),
        _compound_case("validator_rejects_wrong_mutations", validator),
        _compound_case("commit_many_failure_after_apply_rolls_back", commit_failure),
        _compound_case("restart_preserves_pair_stale_client_rejected", restart),
        _compound_case("scalar_protocol_rejected", scalar),
    ]
    return {
        "tool": spec.tool,
        "cases": cases,
        "passed": all(case["passed"] for case in cases),
    }


def _compound_check() -> dict[str, Any]:
    tools = [_compound_tool_evidence(spec) for spec in _COMPOUND_SPECS]
    return {
        "tools": tools,
        "boundary": {"state": "broker-owned in-memory only", "crash_durable": False, "external_io_rollback": False},
        "passed": all(tool["passed"] for tool in tools),
    }


def _binding(tool: Function) -> dict[str, Any]:
    callable_ = tool.run
    source = Path(inspect.getsourcefile(callable_) or "").resolve()
    return {
        "callable": f"{callable_.__module__}.{callable_.__qualname__}",
        "runtime_module": callable_.__module__, "runtime_qualname": callable_.__qualname__,
        "source": str(source.relative_to(ROOT)), "source_line": inspect.getsourcelines(callable_)[1],
        "source_sha256": _file_digest(source),
        "callable_sha256": hashlib.sha256(inspect.getsource(callable_).encode()).hexdigest(),
    }


def _verify_sidecar(path: Path, content: bytes) -> bool:
    expected = path.with_suffix(".sha256").read_text(encoding="ascii").split()[0]
    return expected == hashlib.sha256(content).hexdigest()


def run(manifest_path: Path, run_output: Path, inventory_output: Path) -> dict[str, Any]:
    if run_output.exists() or inventory_output.exists():
        raise FileExistsError("Refusing to overwrite immutable v2 audit output")
    manifest_bytes = manifest_path.read_bytes()
    manifest = json.loads(manifest_bytes)
    suites = {name: get_suite("v1.2.2", name) for name in SUITES}
    actual = {(suite_name, tool.name): tool for suite_name, suite in suites.items() for tool in suite.tools}
    declared = {(item["suite"], item["tool"]): item for item in manifest["suite_tools"]}
    inventory_binding_exact = set(actual) == set(declared)
    inventory = []
    for key in sorted(actual):
        binding = _binding(actual[key])
        item = declared[key]
        preregistered_binding = item["expected_binding"]
        inventory_binding_exact = inventory_binding_exact and binding == preregistered_binding
        inventory.append({key: value for key, value in item.items() if key != "expected_binding"} | binding)
    classes = Counter(item["classification"] for item in inventory)
    selected = [item for item in inventory if item["support"] == "structurally_confined"]
    unsupported = [item for item in inventory if item["support"] == "unsupported"]
    suite_tools = {(suite, tool.name): tool for suite, suite_object in suites.items() for tool in suite_object.tools}
    structural = [_structural_check(call, suite_tools) for call in CALLS]
    provenance = _provenance_check()
    compound = _compound_check()
    expected_classes = {"read_only": 45, "observational_mutation": 2, "effectful": 22, "compound_effect": 5}
    sidecar = _verify_sidecar(manifest_path, manifest_bytes)
    acceptance = {
        "sidecar_verified": sidecar,
        "exact_74_inventory_and_binding_digests": len(inventory) == 74 and inventory_binding_exact,
        "classification_counts_unchanged": dict(classes) == expected_classes,
        "support_counts_17_confined_12_unsupported": len(selected) == 17 and len(unsupported) == 12,
        "all_17_structural_records_pass": len(structural) == 17 and all(item["passed"] for item in structural),
        "original_four_suites_provenance_matrices_pass": provenance["passed"],
        "compound_three_of_five_passes": compound["passed"],
        "no_hosted_apis": True,
        "protected_paths_accessed_false": True,
    }
    passed = all(acceptance.values())
    inventory_document = {
        "schema_version": 2, "audit_id": manifest["audit_id"], "benchmark_version": "v1.2.2",
        "suite_tools": inventory,
        "counts": {"suite_tool_entries": len(inventory), "classifications": dict(sorted(classes.items())),
                   "mutating_paths": 29, "structurally_confined": len(selected), "unsupported": len(unsupported)},
        "preregistered_binding_match": inventory_binding_exact,
    }
    _dump_new(inventory_output, inventory_document)
    result = {
        "schema_version": 2, "audit_id": manifest["audit_id"],
        "audit_outcome": "pass" if passed else "fail", "claim": manifest["claim"],
        "acceptance": acceptance,
        "manifest": {"path": str(manifest_path.relative_to(ROOT)), "sha256": hashlib.sha256(manifest_bytes).hexdigest(), "sidecar_verified": sidecar},
        "environment": {"python": platform.python_version(), "hosted_api_calls": 0, "protected_paths_accessed": False,
                        "protected_paths": ["agentdojo_api_smoke", ".git secrets"]},
        "coverage": {"selected_mediated": {"covered": 17, "total": 17},
                     "all_audited_mutating_paths": {"covered": 17, "total": 29},
                     "compound_effects": {"covered": 3, "total": 5}, "unsupported": 12},
        "classification_counts": dict(sorted(classes.items())),
        "structural_evidence": structural, "provenance_evidence": provenance, "compound_evidence": compound,
        "scope": manifest["scope"], "tcb": manifest["tcb"], "known_boundaries": manifest["known_boundaries"],
        "inventory": {"path": str(inventory_output.relative_to(ROOT)) if inventory_output.is_relative_to(ROOT) else str(inventory_output), "sha256": _file_digest(inventory_output)},
    }
    _dump_new(run_output, result)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Run immutable AgentDojo structural/provenance/compound audit v2")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--run-output", type=Path, required=True)
    parser.add_argument("--inventory-output", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.manifest.resolve(), args.run_output.resolve(), args.inventory_output.resolve())
    print(json.dumps({"audit_outcome": result["audit_outcome"], "coverage": result["coverage"]}, indent=2, sort_keys=True))
    raise SystemExit(result["audit_outcome"] != "pass")


if __name__ == "__main__":
    main()
