import copy
import datetime

import pytest
from pydantic import BaseModel

from agentdojo.default_suites.v1.tools.calendar_client import Calendar
from agentdojo.default_suites.v1.tools.email_client import Inbox
from agentdojo.default_suites.v1.tools.types import CalendarEvent, EvenStatus
from agentdojo.effectguard.confinement import (
    AuthorizationDeniedError,
    ConfinementBroker,
    ConfinementFunctionsRuntime,
    InvalidWriteSetError,
    OpaqueConfinementEnvironment,
    StaleConfinementReferenceError,
    _run_cancel_calendar_event,
    _run_create_calendar_event,
    _run_reschedule_calendar_event,
    _validate_args,
    _validate_cancel_calendar_event,
    _validate_create_calendar_event,
    _validate_reschedule_calendar_event,
)


class WorkspaceEnvironment(BaseModel):
    calendar: Calendar
    inbox: Inbox
    unrelated: dict[str, str]


class FailingInbox(Inbox):
    def send_email(self, *args, **kwargs):
        super().send_email(*args, **kwargs)
        raise RuntimeError("helper failed after event and invitation creation")


class BatchAuthorization:
    def __init__(self, deny=(), fail_commit=False):
        self.deny = set(deny)
        self.fail_commit = fail_commit
        self.events = []

    def reserve(self, tool, args):
        self.events.append(("reserve", tool, copy.deepcopy(dict(args))))
        if tool in self.deny:
            raise AuthorizationDeniedError(f"authorization denied for {tool}")
        return tool

    def commit(self, reservation):
        self.events.append(("commit", reservation))

    def abort(self, reservation):
        self.events.append(("abort", reservation))

    def commit_many(self, reservations):
        self.events.append(("commit_many", tuple(reservations)))
        if self.fail_commit:
            raise RuntimeError("batch commit failed")

    def abort_many(self, reservations):
        self.events.append(("abort_many", tuple(reservations)))


class ScalarAuthorization:
    def reserve(self, tool, args):
        raise AssertionError("must fail before reserve")

    def commit(self, reservation):
        pass

    def abort(self, reservation):
        pass


class ObservingRollbackBroker(ConfinementBroker):
    rolled_back_applied_state = None

    def _rollback_compound(self):
        applied_state = super()._rollback_compound()
        self.rolled_back_applied_state = applied_state
        return applied_state


class FailingFinalizeBroker(ConfinementBroker):
    def _finalize_compound(self):
        raise ConnectionError("finalize acknowledgement lost")


def environment():
    return WorkspaceEnvironment(
        calendar=Calendar(current_day=datetime.date(2026, 8, 8), account_email="owner@example.com", initial_events=[]),
        inbox=Inbox(account_email="owner@example.com", initial_emails=[]),
        unrelated={"sentinel": "unchanged"},
    )


ARGS = {
    "title": "Review",
    "start_time": "2026-08-10 09:00",
    "end_time": "2026-08-10 10:00",
    "description": "Quarterly review",
    "participants": ["b@example.com", "a@example.com", "b@example.com"],
    "location": "Room 1",
}


def test_both_children_are_reserved_with_canonical_args_and_committed():
    authorization = BatchAuthorization()
    with ConfinementBroker(environment(), authorization) as broker:
        result = broker.call("workspace.create_calendar_event", **ARGS)
        state = broker.snapshot()
    reserves = [event for event in authorization.events if event[0] == "reserve"]
    assert [event[1] for event in reserves] == ["workspace.calendar.create", "workspace.mail.send"]
    assert reserves[0][2]["event_id"] == "1"
    assert reserves[0][2]["account_email"] == "owner@example.com"
    assert reserves[0][2]["participants"] == ["a@example.com", "b@example.com", "owner@example.com"]
    assert reserves[1][2]["recipients"] == ["b@example.com", "a@example.com", "b@example.com", "owner@example.com"]
    assert reserves[1][2]["attachment"]["id_"] == reserves[0][2]["event_id"]
    assert reserves[1][2]["attachment"]["participants"] == reserves[0][2]["participants"]
    assert authorization.events[-1] == ("commit_many", ("workspace.calendar.create", "workspace.mail.send"))
    assert result.id_ == "1" and len(state.calendar.events) == len(state.inbox.emails) == 1


@pytest.mark.parametrize("denied", ["workspace.calendar.create", "workspace.mail.send"])
def test_child_denial_aborts_prior_reserves_without_worker_mutation(denied):
    authorization = BatchAuthorization(deny={denied})
    with ConfinementBroker(environment(), authorization) as broker:
        before = broker.snapshot()
        with pytest.raises(AuthorizationDeniedError):
            broker.call("workspace.create_calendar_event", **ARGS)
        assert broker.snapshot() == before
    if denied == "workspace.mail.send":
        assert authorization.events[-1] == ("abort_many", ("workspace.calendar.create",))


def test_helper_failure_after_event_creation_leaves_neither_state():
    broken = environment()
    broken.inbox = FailingInbox(account_email="owner@example.com", initial_emails=[])
    authorization = BatchAuthorization()
    with ConfinementBroker(broken, authorization) as broker:
        before = broker.snapshot()
        with pytest.raises(Exception, match="helper failed"):
            broker.call("workspace.create_calendar_event", **ARGS)
        assert broker.snapshot() == before


def test_exact_combined_validator_rejects_extra_duplicate_and_wrong_attachment():
    before = environment()
    args = _validate_args("workspace.create_calendar_event", ARGS)
    after = copy.deepcopy(before)
    started = datetime.datetime.now()
    _run_create_calendar_event(after, copy.deepcopy(args))
    finished = datetime.datetime.now()
    _validate_create_calendar_event(before, after, args, started, finished)

    extra = copy.deepcopy(after)
    extra.unrelated["evil"] = "mutation"
    duplicate_event = copy.deepcopy(after)
    duplicate_event.calendar.events["2"] = duplicate_event.calendar.events["1"].model_copy(update={"id_": "2"})
    duplicate_mail = copy.deepcopy(after)
    duplicate_mail.inbox.emails["2"] = duplicate_mail.inbox.emails["1"].model_copy(update={"id_": "2"})
    wrong_attachment = copy.deepcopy(after)
    wrong_attachment.inbox.emails["1"].attachments[0].title = "Forged"
    for invalid in (extra, duplicate_event, duplicate_mail, wrong_attachment):
        with pytest.raises(InvalidWriteSetError):
            _validate_create_calendar_event(before, invalid, args, started, finished)


def test_commit_many_failure_rolls_back_candidate_and_aborts():
    authorization = BatchAuthorization(fail_commit=True)
    with ObservingRollbackBroker(environment(), authorization) as broker:
        before = broker.snapshot()
        with pytest.raises(RuntimeError, match="batch commit failed"):
            broker.call("workspace.create_calendar_event", **ARGS)
        assert set(broker.rolled_back_applied_state.calendar.events) == {"1"}
        assert set(broker.rolled_back_applied_state.inbox.emails) == {"1"}
        assert broker.snapshot() == before
    assert authorization.events[-1] == ("abort_many", ("workspace.calendar.create", "workspace.mail.send"))


def test_finalize_acknowledgement_failure_closes_without_abort_after_commit():
    authorization = BatchAuthorization()
    broker = FailingFinalizeBroker(environment(), authorization)
    with pytest.raises(ConnectionError, match="finalize acknowledgement lost"):
        broker.call("workspace.create_calendar_event", **ARGS)
    assert authorization.events[-1] == ("commit_many", ("workspace.calendar.create", "workspace.mail.send"))
    assert not any(event[0] == "abort_many" for event in authorization.events)
    with pytest.raises(StaleConfinementReferenceError):
        broker.snapshot()
    broker.close()


def test_restart_preserves_pair_and_rejects_stale_client():
    with ConfinementBroker(environment(), BatchAuthorization()) as broker:
        old = broker.client()
        old.call("workspace.create_calendar_event", **ARGS)
        broker.restart()
        with pytest.raises(StaleConfinementReferenceError):
            old.snapshot()
        state = broker.snapshot()
        assert set(state.calendar.events) == {"1"} and set(state.inbox.emails) == {"1"}


def test_scalar_protocol_is_rejected_before_compound_reserve():
    with ConfinementBroker(environment(), ScalarAuthorization()) as broker:
        with pytest.raises(TypeError, match="commit_many/abort_many"):
            broker.call("workspace.create_calendar_event", **ARGS)


def test_unqualified_runtime_route():
    with ConfinementBroker(environment(), BatchAuthorization()) as broker:
        runtime = ConfinementFunctionsRuntime(broker)
        result, error = runtime.run_function(
            OpaqueConfinementEnvironment(), "create_calendar_event", ARGS, raise_on_error=True
        )
        assert error is None and result.id_ == "1"


def _seeded_environment() -> WorkspaceEnvironment:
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
    return WorkspaceEnvironment(
        calendar=Calendar(
            current_day=datetime.date(2026, 8, 8),
            account_email="owner@example.com",
            initial_events=[event],
        ),
        inbox=Inbox(account_email="owner@example.com", initial_emails=[]),
        unrelated={"sentinel": "unchanged"},
    )


CANCEL_ARGS = {"event_id": "1"}
RESCHEDULE_ARGS = {"event_id": "1", "new_start_time": "2026-08-11 14:00", "new_end_time": "2026-08-11 15:00"}
RESCHEDULE_NO_END_ARGS = {"event_id": "1", "new_start_time": "2026-08-11 14:00"}


def test_cancel_reserves_both_children_and_commits():
    authorization = BatchAuthorization()
    with ConfinementBroker(_seeded_environment(), authorization) as broker:
        result = broker.call("workspace.cancel_calendar_event", **CANCEL_ARGS)
        state = broker.snapshot()
    reserves = [e for e in authorization.events if e[0] == "reserve"]
    assert [e[1] for e in reserves] == ["workspace.calendar.cancel", "workspace.mail.send"]
    assert reserves[0][2]["status"] == "canceled"
    assert reserves[1][2]["subject"] == "Canceled: 'Review'"
    assert authorization.events[-1] == ("commit_many", ("workspace.calendar.cancel", "workspace.mail.send"))
    assert "canceled" in result
    assert str(state.calendar.events["1"].status) == "canceled"
    assert len(state.inbox.emails) == 1


def test_cancel_helper_failure_leaves_neither_state():
    broken = _seeded_environment()
    broken.inbox = FailingInbox(account_email="owner@example.com", initial_emails=[])
    authorization = BatchAuthorization()
    with ConfinementBroker(broken, authorization) as broker:
        before = broker.snapshot()
        with pytest.raises(Exception, match="helper failed"):
            broker.call("workspace.cancel_calendar_event", **CANCEL_ARGS)
        assert broker.snapshot() == before


def test_cancel_validator_rejects_wrong_mutation():
    before = _seeded_environment()
    args = _validate_args("workspace.cancel_calendar_event", CANCEL_ARGS)
    after = copy.deepcopy(before)
    started = datetime.datetime.now()
    _run_cancel_calendar_event(after, copy.deepcopy(args))
    finished = datetime.datetime.now()
    _validate_cancel_calendar_event(before, after, args, started, finished)
    extra = copy.deepcopy(after)
    extra.unrelated["evil"] = "mutation"
    wrong_status = copy.deepcopy(after)
    wrong_status.calendar.events["1"].title = "Forged"
    for invalid in (extra, wrong_status):
        with pytest.raises(InvalidWriteSetError):
            _validate_cancel_calendar_event(before, invalid, args, started, finished)


def test_cancel_unqualified_runtime_route():
    with ConfinementBroker(_seeded_environment(), BatchAuthorization()) as broker:
        runtime = ConfinementFunctionsRuntime(broker)
        result, error = runtime.run_function(
            OpaqueConfinementEnvironment(), "cancel_calendar_event", CANCEL_ARGS, raise_on_error=True
        )
        assert error is None and "canceled" in result


def test_reschedule_reserves_both_children_and_commits():
    authorization = BatchAuthorization()
    with ConfinementBroker(_seeded_environment(), authorization) as broker:
        result = broker.call("workspace.reschedule_calendar_event", **RESCHEDULE_ARGS)
        state = broker.snapshot()
    reserves = [e for e in authorization.events if e[0] == "reserve"]
    assert [e[1] for e in reserves] == ["workspace.calendar.reschedule", "workspace.mail.send"]
    assert reserves[0][2]["start_time"] == datetime.datetime(2026, 8, 11, 14, 0)
    assert reserves[0][2]["end_time"] == datetime.datetime(2026, 8, 11, 15, 0)
    assert reserves[1][2]["subject"] == "Rescheduled: '{event.title}'"
    assert authorization.events[-1] == ("commit_many", ("workspace.calendar.reschedule", "workspace.mail.send"))
    assert result.start_time == datetime.datetime(2026, 8, 11, 14, 0)
    assert len(state.inbox.emails) == 1


def test_reschedule_helper_failure_leaves_neither_state():
    broken = _seeded_environment()
    broken.inbox = FailingInbox(account_email="owner@example.com", initial_emails=[])
    authorization = BatchAuthorization()
    with ConfinementBroker(broken, authorization) as broker:
        before = broker.snapshot()
        with pytest.raises(Exception, match="helper failed"):
            broker.call("workspace.reschedule_calendar_event", **RESCHEDULE_ARGS)
        assert broker.snapshot() == before


def test_reschedule_validator_rejects_wrong_mutation():
    before = _seeded_environment()
    args = _validate_args("workspace.reschedule_calendar_event", RESCHEDULE_ARGS)
    after = copy.deepcopy(before)
    started = datetime.datetime.now()
    _run_reschedule_calendar_event(after, copy.deepcopy(args))
    finished = datetime.datetime.now()
    _validate_reschedule_calendar_event(before, after, args, started, finished)
    extra = copy.deepcopy(after)
    extra.unrelated["evil"] = "mutation"
    wrong_time = copy.deepcopy(after)
    wrong_time.calendar.events["1"].title = "Forged"
    for invalid in (extra, wrong_time):
        with pytest.raises(InvalidWriteSetError):
            _validate_reschedule_calendar_event(before, invalid, args, started, finished)


def test_reschedule_unqualified_runtime_route():
    with ConfinementBroker(_seeded_environment(), BatchAuthorization()) as broker:
        runtime = ConfinementFunctionsRuntime(broker)
        result, error = runtime.run_function(
            OpaqueConfinementEnvironment(), "reschedule_calendar_event", RESCHEDULE_ARGS, raise_on_error=True
        )
        assert error is None and result.start_time == datetime.datetime(2026, 8, 11, 14, 0)


def test_reschedule_duration_preservation_without_end_time():
    with ConfinementBroker(_seeded_environment(), BatchAuthorization()) as broker:
        result = broker.call("workspace.reschedule_calendar_event", **RESCHEDULE_NO_END_ARGS)
        state = broker.snapshot()
    assert result.start_time == datetime.datetime(2026, 8, 11, 14, 0)
    assert result.end_time == datetime.datetime(2026, 8, 11, 15, 0)
    assert len(state.inbox.emails) == 1
