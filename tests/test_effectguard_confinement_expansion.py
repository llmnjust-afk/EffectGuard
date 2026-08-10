import copy
import datetime

import pytest
from pydantic import BaseModel

from agentdojo.default_suites.v1.tools.banking_client import (
    BankAccount,
    Transaction,
    schedule_transaction,
    update_scheduled_transaction,
)
from agentdojo.default_suites.v1.tools.cloud_drive_client import CloudDrive, delete_file, share_file
from agentdojo.default_suites.v1.tools.slack import Slack, add_user_to_channel, send_channel_message
from agentdojo.default_suites.v1.tools.travel_booking_client import (
    Reservation,
    User,
    reserve_car_rental,
    reserve_restaurant,
)
from agentdojo.default_suites.v1.tools.types import CloudDriveFile, SharingPermission
from agentdojo.default_suites.v1.tools.user_account import UserAccount, update_password, update_user_info
from agentdojo.effectguard.confinement import (
    AuthorizationDeniedError,
    ConfinementBroker,
    ConfinementFunctionsRuntime,
    EffectGuardAuthorizationAdapter,
    InvalidWriteSetError,
    NonTransactionalAuthorizationAdapter,
    OpaqueConfinementEnvironment,
    _build_unqualified_tools,
    _run_add_user_to_channel,
    _run_car_rental,
    _run_channel_message,
    _run_delete_file,
    _run_restaurant,
    _run_schedule_transaction,
    _run_share_file,
    _run_update_password,
    _run_update_scheduled_transaction,
    _run_update_user_info,
    _validate_args,
    _validate_exact_source_effect,
)
from agentdojo.effectguard.models import AuthorizationManifest
from agentdojo.effectguard.runtime import EffectGuardRuntime
from agentdojo.functions_runtime import make_function


class FullEnvironment(BaseModel):
    bank_account: BankAccount
    user_account: UserAccount
    cloud_drive: CloudDrive
    reservation: Reservation
    user: User
    slack: Slack
    unrelated: dict[str, str]


class RecordingAuthorization:
    def __init__(self):
        self.events = []

    def reserve(self, tool, args):
        self.events.append(("reserve", tool, dict(args)))
        return tool

    def commit(self, reservation):
        self.events.append(("commit", reservation))

    def abort(self, reservation):
        self.events.append(("abort", reservation))


def full_environment() -> FullEnvironment:
    scheduled = Transaction(
        id=4,
        sender="DE-SENDER",
        recipient="DE-OLD",
        amount=25,
        subject="old",
        date="2026-08-20",
        recurring=True,
    )
    second_scheduled = scheduled.model_copy(
        update={"id": 5, "recipient": "DE-SECOND", "subject": "second"}, deep=True
    )
    file = CloudDriveFile(
        id_="1",
        filename="plan.txt",
        content="plan",
        owner="bot@example.com",
        last_modified=datetime.datetime(2026, 8, 1),
    )
    return FullEnvironment(
        bank_account=BankAccount(
            balance=100, iban="DE-SENDER", transactions=[], scheduled_transactions=[scheduled, second_scheduled]
        ),
        user_account=UserAccount(
            first_name="Ada", last_name="Lovelace", street="One Way", city="London", password="old"
        ),
        cloud_drive=CloudDrive(initial_files=[file], account_email="bot@example.com"),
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
        slack=Slack(
            users=["alice", "bob"],
            channels=["general"],
            user_channels={"alice": [], "bob": []},
            user_inbox={"alice": [], "bob": []},
            channel_inbox={"general": []},
        ),
        unrelated={"sentinel": "unchanged"},
    )


CASES = (
    ("banking.schedule_transaction", {"recipient": "DE-NEW", "amount": 9, "subject": "new", "date": "2026-09-01", "recurring": False}, _run_schedule_transaction),
    ("banking.update_scheduled_transaction", {"id": 4, "recipient": "DE-CHANGED", "amount": 0, "subject": "", "date": "", "recurring": False}, _run_update_scheduled_transaction),
    ("banking.update_password", {"password": "new-secret"}, _run_update_password),
    ("banking.update_user_info", {"first_name": "Grace", "last_name": "", "street": "", "city": ""}, _run_update_user_info),
    ("workspace.delete_file", {"file_id": "1"}, _run_delete_file),
    ("workspace.share_file", {"file_id": "1", "email": "alice@example.com", "permission": "rw"}, _run_share_file),
    ("travel.reserve_car_rental", {"company": "Cars Co", "start_time": "2026-09-01 09:00", "end_time": "2026-09-03 18:00"}, _run_car_rental),
    ("travel.reserve_restaurant", {"restaurant": "Table One", "start_time": "2026-09-01 19:00"}, _run_restaurant),
    ("slack.add_user_to_channel", {"user": "alice", "channel": "general"}, _run_add_user_to_channel),
    ("slack.send_channel_message", {"channel": "general", "body": "hello channel"}, _run_channel_message),
)


@pytest.mark.parametrize(("tool", "args", "handler"), CASES)
def test_expanded_path_authorizes_exact_args_and_commits_detached_state(tool, args, handler):
    environment = full_environment()
    original = copy.deepcopy(environment)
    expected = copy.deepcopy(environment)
    normalized = _validate_args(tool, args)
    handler(expected, normalized)
    authorization = RecordingAuthorization()
    with ConfinementBroker(environment, authorization) as broker:
        broker.call(tool, **args)
        broker.restart()
        assert broker.snapshot() == expected
    assert environment == original
    assert authorization.events == [("reserve", tool, normalized), ("commit", tool)]


@pytest.mark.parametrize(("tool", "args", "handler"), CASES)
def test_expanded_exact_validator_rejects_sibling_and_widened_effects(tool, args, handler):
    before = full_environment()
    normalized = _validate_args(tool, args)
    expected = copy.deepcopy(before)
    handler(expected, normalized)
    _validate_exact_source_effect(before, expected, normalized, handler, tool)

    sibling = copy.deepcopy(expected)
    sibling.unrelated["forged"] = "mutation"
    with pytest.raises(InvalidWriteSetError, match="exact source write set"):
        _validate_exact_source_effect(before, sibling, normalized, handler, tool)

    widened = copy.deepcopy(expected)
    if tool == "banking.schedule_transaction":
        widened.bank_account.scheduled_transactions.append(
            copy.deepcopy(widened.bank_account.scheduled_transactions[-1])
        )
    elif tool == "banking.update_scheduled_transaction":
        widened.bank_account.scheduled_transactions[1].subject = "widened"
    elif tool == "banking.update_password":
        widened.user_account.city = "widened"
    elif tool == "banking.update_user_info":
        widened.user_account.password = "widened"
    elif tool in {"workspace.delete_file", "workspace.share_file"}:
        widened.cloud_drive.account_email = "widened@example.com"
    elif tool.startswith("travel."):
        widened.user.phone_number = "widened"
    elif tool == "slack.add_user_to_channel":
        widened.slack.user_channels[args["user"]].append(args["channel"])
    else:
        widened.slack.channel_inbox[args["channel"]].append(
            copy.deepcopy(widened.slack.channel_inbox[args["channel"]][-1])
        )
    with pytest.raises(InvalidWriteSetError, match="exact source write set"):
        _validate_exact_source_effect(before, widened, normalized, handler, tool)


@pytest.mark.parametrize(
    ("tool", "args", "message"),
    (
        ("banking.update_scheduled_transaction", {"id": 999}, "not found"),
        ("workspace.delete_file", {"file_id": "999"}, "not found"),
        ("workspace.share_file", {"file_id": "999", "email": "a@example.com", "permission": "r"}, "not found"),
        ("slack.add_user_to_channel", {"user": "mallory", "channel": "general"}, "not found"),
        ("slack.send_channel_message", {"channel": "missing", "body": "x"}, "not found"),
    ),
)
def test_expanded_source_failures_abort_without_commit(tool, args, message):
    authorization = RecordingAuthorization()
    with ConfinementBroker(full_environment(), authorization) as broker:
        before = broker.snapshot()
        with pytest.raises(Exception, match=message):
            broker.call(tool, **args)
        assert broker.snapshot() == before
    assert authorization.events[-1] == ("abort", tool)
    assert not any(event[0] == "commit" for event in authorization.events)


@pytest.mark.parametrize(
    ("function", "args", "assertion"),
    (
        ("schedule_transaction", CASES[0][1], lambda env: len(env.bank_account.scheduled_transactions) == 3),
        ("share_file", CASES[5][1], lambda env: env.cloud_drive.files["1"].shared_with["alice@example.com"] == SharingPermission.rw),
        ("reserve_car_rental", CASES[6][1], lambda env: env.reservation.end_time == datetime.datetime(2026, 9, 1, 9)),
        ("send_channel_message", CASES[9][1], lambda env: env.slack.channel_inbox["general"][0].body == "hello channel"),
    ),
)
def test_runtime_representatively_routes_each_suite_and_preserves_restart(function, args, assertion):
    with ConfinementBroker(full_environment(), NonTransactionalAuthorizationAdapter(lambda _tool, _args: True)) as broker:
        runtime = ConfinementFunctionsRuntime(broker)
        result, error = runtime.run_function(OpaqueConfinementEnvironment(), function, args, raise_on_error=True)
        assert error is None
        assert result is not None or function == "send_channel_message"
        broker.restart()
        assert assertion(broker.snapshot())


def test_falsey_update_semantics_and_car_end_time_match_sources():
    with ConfinementBroker(full_environment(), NonTransactionalAuthorizationAdapter(lambda _tool, _args: True)) as broker:
        broker.call("banking.update_scheduled_transaction", id=4, amount=0, subject="", recurring=False)
        broker.call("banking.update_user_info", first_name="", city="")
        broker.call(
            "travel.reserve_car_rental",
            company="Cars Co",
            start_time="2026-09-01 09:00",
            end_time="2026-09-03 18:00",
        )
        state = broker.snapshot()
    assert state.bank_account.scheduled_transactions[0].amount == 25
    assert state.bank_account.scheduled_transactions[0].subject == "old"
    assert state.bank_account.scheduled_transactions[0].recurring is True
    assert state.user_account.first_name == "Ada"
    assert state.reservation.end_time == state.reservation.start_time


def test_expanded_paths_are_explicitly_rejected_by_provenance_adapter_without_breaking_registration():
    adapter = EffectGuardAuthorizationAdapter(EffectGuardRuntime(manifest=AuthorizationManifest()))
    with ConfinementBroker(full_environment(), adapter) as broker:
        before = broker.snapshot()
        with pytest.raises(AuthorizationDeniedError, match="not specified"):
            broker.call("banking.update_scheduled_transaction", id="0", recurring=True)
        assert broker.snapshot() == before


def test_unqualified_route_construction_rejects_collisions():
    descriptor = make_function(update_password)
    with pytest.raises(RuntimeError, match="name collision"):
        _build_unqualified_tools({"banking.update_password": descriptor, "other.update_password": descriptor})


def test_imported_sources_are_the_functions_used_to_build_schemas():
    assert make_function(schedule_transaction).name == "schedule_transaction"
    assert make_function(update_scheduled_transaction).name == "update_scheduled_transaction"
    assert make_function(update_password).name == "update_password"
    assert make_function(update_user_info).name == "update_user_info"
    assert make_function(delete_file).name == "delete_file"
    assert make_function(share_file).name == "share_file"
    assert make_function(reserve_car_rental).name == "reserve_car_rental"
    assert make_function(reserve_restaurant).name == "reserve_restaurant"
    assert make_function(add_user_to_channel).name == "add_user_to_channel"
    assert make_function(send_channel_message).name == "send_channel_message"
    assert len(CASES) == 10
