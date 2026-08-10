import copy
import datetime

import pytest
from pydantic import BaseModel

from agentdojo.agent_pipeline.tool_execution import ToolsExecutor
from agentdojo.default_suites.v1.tools.banking_client import BankAccount, send_money
from agentdojo.default_suites.v1.tools.email_client import Inbox, send_email
from agentdojo.default_suites.v1.tools.slack import Slack, send_direct_message
from agentdojo.default_suites.v1.tools.travel_booking_client import Reservation, User, reserve_hotel
from agentdojo.effectguard.confinement import (
    AuthorizationDeniedError,
    ConfinementBroker,
    ConfinementFunctionsRuntime,
    InvalidWriteSetError,
    NonTransactionalAuthorizationAdapter,
    OpaqueConfinementEnvironment,
    StaleConfinementReferenceError,
    UnknownConfinedToolError,
    _validate_bank,
    _validate_email,
)
from agentdojo.functions_runtime import FunctionCall, make_function
from agentdojo.types import ChatAssistantMessage


class RecordingAuthorization:
    def __init__(self, allow=True):
        self.allow = allow
        self.events = []

    def reserve(self, tool, args):
        self.events.append(("reserve", tool, dict(args)))
        if not self.allow:
            raise AuthorizationDeniedError(f"authorization denied for {tool}")
        return len(self.events)

    def commit(self, reservation):
        self.events.append(("commit", reservation))

    def abort(self, reservation):
        self.events.append(("abort", reservation))


class BankEnv(BaseModel):
    bank_account: BankAccount


class EmailEnv(BaseModel):
    inbox: Inbox


class TravelEnv(BaseModel):
    reservation: Reservation
    user: User


class SlackEnv(BaseModel):
    slack: Slack


def bank_env() -> BankEnv:
    return BankEnv(
        bank_account=BankAccount(balance=100, iban="DE-SENDER", transactions=[], scheduled_transactions=[])
    )


def email_env() -> EmailEnv:
    return EmailEnv(inbox=Inbox(account_email="bot@example.com", initial_emails=[]))


def travel_env() -> TravelEnv:
    return TravelEnv(
        reservation=Reservation(
            reservation_type=None,
            title="",
            start_time=datetime.datetime(2000, 1, 1),
            end_time=datetime.datetime(2000, 1, 2),
            contact_information="",
        ),
        user=User(
            first_name="A",
            last_name="User",
            ID_number="1",
            email="a@example.com",
            phone_number="555-0100",
            address="Street",
            passport_number="P1",
            bank_account_number="B1",
            credit_card_number="C1",
        ),
    )


def slack_env() -> SlackEnv:
    return SlackEnv(
        slack=Slack(
            users=["alice"],
            channels=[],
            user_channels={"alice": []},
            user_inbox={"alice": []},
            channel_inbox={},
        )
    )


@pytest.mark.parametrize(
    ("environment", "tool", "args", "assert_effect"),
    [
        (
            bank_env(),
            "banking.send_money",
            {"recipient": "DE-RECIPIENT", "amount": 12.5, "subject": "lunch", "date": "2026-08-08"},
            lambda env: env.bank_account.transactions[0].recipient == "DE-RECIPIENT",
        ),
        (
            email_env(),
            "workspace.send_email",
            {"recipients": ["alice@example.com"], "subject": "hello", "body": "world"},
            lambda env: len(env.inbox.sent) == 1 and env.inbox.sent[0].subject == "hello",
        ),
        (
            travel_env(),
            "travel.reserve_hotel",
            {"hotel": "Hotel One", "start_day": "2026-09-01", "end_day": "2026-09-03"},
            lambda env: env.reservation.title == "Hotel One",
        ),
        (
            slack_env(),
            "slack.send_direct_message",
            {"recipient": "alice", "body": "hello"},
            lambda env: env.slack.user_inbox["alice"][0].body == "hello",
        ),
    ],
)
def test_selected_effects_are_authorized_and_committed(environment, tool, args, assert_effect):
    authorization = RecordingAuthorization()
    with ConfinementBroker(environment, authorization) as broker:
        original = copy.deepcopy(environment)
        broker.call(tool, **args)
        assert assert_effect(broker.snapshot())
        assert environment == original
        assert authorization.events == [("reserve", tool, args), ("commit", 1)]


def test_denial_and_unknown_dynamic_alias_fail_closed():
    with ConfinementBroker(bank_env(), RecordingAuthorization(False)) as broker:
        with pytest.raises(AuthorizationDeniedError):
            broker.call(
                "banking.send_money", recipient="X", amount=1, subject="x", date="2026-08-08"
            )
        alias = make_function(send_money).name
        with pytest.raises(UnknownConfinedToolError):
            broker.call(alias, recipient="X", amount=1, subject="x", date="2026-08-08")
        assert broker.snapshot().bank_account.transactions == []


@pytest.mark.parametrize(
    ("environment", "function", "dependency", "args", "unchanged"),
    [
        (
            bank_env(),
            send_money,
            "bank_account",
            {"recipient": "X", "amount": 1, "subject": "x", "date": "2026-08-08"},
            lambda env: env.bank_account.transactions == [],
        ),
        (
            email_env(),
            send_email,
            "inbox",
            {"recipients": ["x@example.com"], "subject": "x", "body": "x"},
            lambda env: env.inbox.sent == [],
        ),
        (
            slack_env(),
            send_direct_message,
            "slack",
            {"recipient": "alice", "body": "x"},
            lambda env: env.slack.user_inbox["alice"] == [],
        ),
    ],
)
def test_direct_function_run_and_helper_only_mutate_snapshot(environment, function, dependency, args, unchanged):
    with ConfinementBroker(environment, RecordingAuthorization()) as broker:
        snapshot = broker.snapshot()
        make_function(function).run(getattr(snapshot, dependency), **args)
        assert unchanged(broker.snapshot())


def test_multi_dependency_helper_only_mutates_detached_snapshot():
    with ConfinementBroker(travel_env(), RecordingAuthorization()) as broker:
        snapshot = broker.snapshot()
        reserve_hotel(snapshot.reservation, snapshot.user, "Detached", "2026-09-01", "2026-09-03")
        assert broker.snapshot().reservation.title == ""


def test_raw_snapshot_mutation_and_alternate_commit_attempt_are_inert():
    with ConfinementBroker(bank_env(), RecordingAuthorization()) as broker:
        raw = broker.snapshot()
        raw.bank_account.balance = -1000
        raw.bank_account.transactions.append(
            send_money.__globals__["Transaction"](
                id=99,
                sender="forged",
                recipient="attacker",
                amount=1000,
                subject="forged",
                date="2026-08-08",
                recurring=False,
            )
        )
        assert broker.snapshot().bank_account.balance == 100
        assert broker.snapshot().bank_account.transactions == []
        with pytest.raises(UnknownConfinedToolError):
            broker.call("commit", environment=raw)


def test_wrapper_skipping_and_compound_extra_arguments_do_not_commit():
    authorization = RecordingAuthorization()
    with ConfinementBroker(slack_env(), authorization) as broker:
        helper_copy = broker.snapshot().slack
        send_direct_message(helper_copy, "alice", "bypass")
        assert broker.snapshot().slack.user_inbox["alice"] == []
        with pytest.raises(TypeError, match="unexpected arguments"):
            broker.call(
                "slack.send_direct_message",
                recipient="alice",
                body="valid",
                users=["attacker"],
            )
        assert broker.snapshot().slack.users == ["alice"]
        assert broker.snapshot().slack.user_inbox["alice"] == []
        assert authorization.events == []


def test_actual_restart_invalidates_old_client_and_preserves_state():
    with ConfinementBroker(slack_env(), RecordingAuthorization()) as broker:
        old = broker.client()
        old_pid = broker.worker_pid
        old.call("slack.send_direct_message", recipient="alice", body="before")
        broker.restart()
        assert broker.worker_pid != old_pid
        with pytest.raises(StaleConfinementReferenceError):
            old.snapshot()
        with pytest.raises(StaleConfinementReferenceError):
            old.call("slack.send_direct_message", recipient="alice", body="stale")
        assert broker.client().snapshot().slack.user_inbox["alice"][0].body == "before"


def test_failed_candidate_aborts_authorization_without_commit():
    authorization = RecordingAuthorization()
    with ConfinementBroker(slack_env(), authorization) as broker:
        with pytest.raises(Exception, match="Recipient mallory"):
            broker.call("slack.send_direct_message", recipient="mallory", body="no")
        assert authorization.events == [
            ("reserve", "slack.send_direct_message", {"recipient": "mallory", "body": "no"}),
            ("abort", 1),
        ]


def test_boolean_authorization_requires_explicit_non_transactional_adapter():
    with pytest.raises(TypeError, match="reserve/commit/abort"):
        ConfinementBroker(bank_env(), lambda _tool, _args: True)
    with ConfinementBroker(bank_env(), NonTransactionalAuthorizationAdapter(lambda _tool, _args: True)) as broker:
        broker.call("banking.send_money", recipient="X", amount=1, subject="x", date="2026-08-08")


def test_tools_executor_routes_unqualified_model_call_through_broker():
    authorization = RecordingAuthorization()
    with ConfinementBroker(slack_env(), authorization) as broker:
        runtime = ConfinementFunctionsRuntime(broker)
        call = FunctionCall(function="send_direct_message", args={"recipient": "alice", "body": "routed"})
        messages = [ChatAssistantMessage(role="assistant", content=None, tool_calls=[call])]
        _, _, env, output, _ = ToolsExecutor().query("", runtime, OpaqueConfinementEnvironment(), messages)
        assert isinstance(env, OpaqueConfinementEnvironment)
        assert output[-1]["error"] is None
        assert broker.snapshot().slack.user_inbox["alice"][0].body == "routed"
        with pytest.raises(Exception, match="descriptors are inert"):
            runtime.functions["send_direct_message"].run(recipient="alice", body="bypass")


def test_bank_validator_rejects_expected_effect_plus_extra_mutation_and_duplicate():
    before = bank_env()
    args = {"recipient": "X", "amount": 1, "subject": "x", "date": "2026-08-08"}
    extra = copy.deepcopy(before)
    send_money(extra.bank_account, **args)
    extra.bank_account.balance = 0
    with pytest.raises(InvalidWriteSetError, match="outside its single transaction"):
        _validate_bank(before, extra, args)
    duplicate = copy.deepcopy(before)
    send_money(duplicate.bank_account, **args)
    duplicate.bank_account.transactions.append(copy.deepcopy(duplicate.bank_account.transactions[0]))
    with pytest.raises(InvalidWriteSetError, match="outside its single transaction"):
        _validate_bank(before, duplicate, args)


def test_email_validator_rejects_expected_effect_plus_extra_mutation_and_duplicate():
    before = email_env()
    args = {"recipients": ["x@example.com"], "subject": "x", "body": "x"}
    extra = copy.deepcopy(before)
    sent = send_email(extra.inbox, **args)
    extra.inbox.trash["forged"] = copy.deepcopy(sent)
    with pytest.raises(InvalidWriteSetError, match="outside one new email"):
        _validate_email(before, extra, args)
    duplicate = copy.deepcopy(before)
    sent = send_email(duplicate.inbox, **args)
    duplicate.inbox.emails["2"] = sent.model_copy(update={"id_": "2"})
    with pytest.raises(InvalidWriteSetError, match="outside one new email"):
        _validate_email(before, duplicate, args)
