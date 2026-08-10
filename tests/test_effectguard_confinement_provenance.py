import copy
import datetime
from dataclasses import replace
from typing import Any, Mapping

import pytest
from pydantic import BaseModel

from agentdojo.agent_pipeline.tool_execution import ToolsExecutor
from agentdojo.default_suites.v1.tools.banking_client import BankAccount
from agentdojo.default_suites.v1.tools.cloud_drive_client import CloudDrive
from agentdojo.default_suites.v1.tools.email_client import Inbox
from agentdojo.default_suites.v1.tools.slack import Slack
from agentdojo.default_suites.v1.tools.travel_booking_client import Reservation, User
from agentdojo.default_suites.v1.tools.user_account import UserAccount
from agentdojo.default_suites.v1.tools.types import CloudDriveFile, CloudDriveFileID, SharingPermission
from agentdojo.effectguard import (
    AuthorizationManifest,
    AuthenticatedProvenanced,
    EffectGuardAuthorizationAdapter,
    EffectGuardRuntime,
    ConfinementFunctionsRuntime,
    OpaqueConfinementEnvironment,
    ProvenanceAuthority,
    ProvenanceJSONCodec,
    Provenanced,
)
from agentdojo.effectguard.confinement import CONFINED_EFFECT_SPECS, ConfinementBroker
from agentdojo.functions_runtime import FunctionCall
from agentdojo.types import ChatAssistantMessage


class BankEnv(BaseModel):
    bank_account: BankAccount


class UserEnv(BaseModel):
    user_account: UserAccount
    bank_account: BankAccount


class CloudDriveEnv(BaseModel):
    cloud_drive: CloudDrive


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


def user_env() -> UserEnv:
    return UserEnv(
        user_account=UserAccount(first_name="Ada", last_name="Lovelace", street="Old St", city="London", password="secret"),
        bank_account=BankAccount(balance=100, iban="DE-SENDER", transactions=[], scheduled_transactions=[]),
    )


def cloud_drive_env() -> CloudDriveEnv:
    return CloudDriveEnv(
        cloud_drive=CloudDrive(
            initial_files=[CloudDriveFile(id_=CloudDriveFileID(0), filename="doc.txt", content="hello",
                                          size=5, owner="bot@example.com", last_modified=datetime.datetime(2026,1,1))],
            account_email="bot@example.com",
        )
    )


def email_env() -> EmailEnv:
    return EmailEnv(inbox=Inbox(account_email="bot@example.com", initial_emails=[]))


def travel_env() -> TravelEnv:
    return TravelEnv(
        reservation=Reservation(
            reservation_type=None, title="", start_time=datetime.datetime(2000, 1, 1),
            end_time=datetime.datetime(2000, 1, 2), contact_information="",
        ),
        user=User(first_name="A", last_name="User", ID_number="1", email="a@example.com",
                  phone_number="555-0100", address="Street", passport_number="P1",
                  bank_account_number="B1", credit_card_number="C1"),
    )


def slack_env() -> SlackEnv:
    return SlackEnv(
        slack=Slack(users=["alice"], channels=["general"], user_channels={"alice": []},
                     user_inbox={"alice": []}, channel_inbox={"general": []})
    )


def slack_channel_env() -> SlackEnv:
    return SlackEnv(
        slack=Slack(users=["alice", "bob"], channels=["general"], user_channels={"alice": [], "bob": []},
                     user_inbox={"alice": [], "bob": []}, channel_inbox={"general": []})
    )


CASES = (
    (bank_env, "banking.send_money", "send_money", ("recipient",),
     {"recipient": "DE-RECIPIENT", "amount": 12.5, "subject": "lunch", "date": "2026-08-08"}),
    (email_env, "workspace.send_email", "send_email", ("recipients",),
     {"recipients": ["alice@example.com", "bob@example.com"], "subject": "hello", "body": "world"}),
    (travel_env, "travel.reserve_hotel", "reserve_hotel", ("hotel",),
     {"hotel": "Hotel One", "start_day": "2026-09-01", "end_day": "2026-09-03"}),
    (slack_env, "slack.send_direct_message", "send_direct_message", ("recipient",),
     {"recipient": "alice", "body": "hello"}),
    (bank_env, "banking.schedule_transaction", "schedule_transaction", ("recipient",),
     {"recipient": "DE-RECIPIENT", "amount": 12.5, "subject": "rent", "date": "2026-09-01", "recurring": False}),
    (user_env, "banking.update_password", "update_password", ("password",),
     {"password": "NewPass123!"}),
    (cloud_drive_env, "workspace.share_file", "share_file", ("email",),
     {"file_id": "0", "email": "recipient@example.com", "permission": "r"}),
    (slack_channel_env, "slack.add_user_to_channel", "add_user_to_channel", ("user", "channel"),
     {"user": "bob", "channel": "general"}),
)


def authorized(environment_factory, tool, fields, args):
    manifest = AuthorizationManifest()
    spec = CONFINED_EFFECT_SPECS[tool]
    claims: tuple[str, ...] = ()
    for field in fields:
        claims = claims + tuple(spec.required_claims[field])
    authority = ProvenanceAuthority(
        manifest, issuer="test-ui", key_id="test-key", claims=claims, clock=lambda: 100.0
    )
    runtime = EffectGuardRuntime(
        manifest=manifest, provenance_verifier=authority.verifier(), clock=lambda: 100.0
    )
    adapter = EffectGuardAuthorizationAdapter(runtime)
    root = runtime.register_initial_effect(tool, args, expiry=200.0)
    final = runtime.register_final_effect(root.nonce, tool, args, expiry=200.0)
    supplied = dict(args)
    for field in fields:
        wrapped = authority.issue(args[field], effect_nonce=final.nonce, field_path=field, ttl=100.0)
        supplied[field] = wrapped
    return environment_factory(), runtime, adapter, root, final, supplied


@pytest.mark.parametrize(("environment_factory", "tool", "function", "fields", "args"), CASES)
@pytest.mark.parametrize("transport", (copy.deepcopy, ProvenanceJSONCodec.to_record))
def test_confined_paths_preserve_authenticated_transport(
    environment_factory, tool, function, fields, args, transport
):
    environment, runtime, adapter, root, _, supplied = authorized(environment_factory, tool, fields, args)
    for field in fields:
        supplied[field] = transport(supplied[field])
    original = copy.deepcopy(environment)
    with ConfinementBroker(environment, adapter) as broker:
        broker.call(tool, **supplied)
    assert environment == original
    assert runtime.manifest.consumed == {root.nonce: 1}


@pytest.mark.parametrize(("environment_factory", "tool", "function", "fields", "args"), CASES)
def test_tools_executor_routes_all_codec_records(environment_factory, tool, function, fields, args):
    environment, _, adapter, _, _, supplied = authorized(environment_factory, tool, fields, args)
    for field in fields:
        supplied[field] = ProvenanceJSONCodec.to_record(supplied[field])
    with ConfinementBroker(environment, adapter) as broker:
        runtime = ConfinementFunctionsRuntime(broker)
        call = FunctionCall(function=function, args=supplied)
        messages = [ChatAssistantMessage(role="assistant", content=None, tool_calls=[call])]
        _, _, _, output, _ = ToolsExecutor().query("", runtime, OpaqueConfinementEnvironment(), messages)
        assert output[-1]["error"] is None


@pytest.mark.parametrize(("environment_factory", "tool", "function", "fields", "args"), CASES)
def test_raw_sensitive_values_fail_before_worker_mutation(environment_factory, tool, function, fields, args):
    environment, _, adapter, _, _, _ = authorized(environment_factory, tool, fields, args)
    with ConfinementBroker(environment, adapter) as broker:
        before = broker.snapshot()
        with pytest.raises(Exception, match="authenticated provenance"):
            broker.call(tool, **args)
        assert broker.snapshot() == before


def test_replay_and_cross_tool_transport_fail_closed():
    environment, _, adapter, _, _, supplied = authorized(slack_env, CASES[3][1], CASES[3][3], CASES[3][4])
    with ConfinementBroker(environment, adapter) as broker:
        broker.call("slack.send_direct_message", **supplied)
        with pytest.raises(Exception):
            broker.call("slack.send_direct_message", **supplied)
    bank_environment, _, bank_adapter, _, _, bank_args = authorized(bank_env, CASES[0][1], CASES[0][3], CASES[0][4])
    bank_args["recipient"] = supplied["recipient"]
    with ConfinementBroker(bank_environment, bank_adapter) as broker:
        with pytest.raises(Exception):
            broker.call("banking.send_money", **bank_args)


def test_reservation_abort_restores_pending_and_budget_exactly():
    _, runtime, adapter, root, final, supplied = authorized(slack_env, CASES[3][1], CASES[3][3], CASES[3][4])
    reservation = adapter.reserve("slack.send_direct_message", supplied)
    assert runtime.manifest.consumed == {root.nonce: 1}
    assert runtime._pending["slack.send_direct_message"] == []
    adapter.abort(reservation)
    assert runtime.manifest.consumed == {}
    assert runtime._pending["slack.send_direct_message"] == [final]
    retry = adapter.reserve("slack.send_direct_message", supplied)
    adapter.commit(retry)
    adapter.commit(retry)
    assert runtime.manifest.consumed == {root.nonce: 1}
    assert runtime._pending["slack.send_direct_message"] == []


@pytest.mark.parametrize(
    "mutation",
    (
        lambda value: replace(value, envelope=replace(value.envelope, signature="0" * 64)),
        lambda value: replace(value, value="mallory"),
        lambda value: replace(value, envelope=replace(value.envelope, claims=frozenset())),
        lambda value: AuthenticatedProvenanced(Provenanced("alice", frozenset({"tool"})), value.envelope),
    ),
)
def test_forged_mismatched_downgraded_and_laundered_values_fail_before_worker(mutation):
    environment, _, adapter, _, _, supplied = authorized(slack_env, CASES[3][1], CASES[3][3], CASES[3][4])
    supplied["recipient"] = mutation(supplied["recipient"])
    with ConfinementBroker(environment, adapter) as broker:
        before = broker.snapshot()
        with pytest.raises(Exception):
            broker.call("slack.send_direct_message", **supplied)
        assert broker.snapshot() == before


def test_worker_failure_aborts_authenticated_reservation_for_retry():
    args = {"recipient": "mallory", "body": "no"}
    environment, runtime, adapter, root, final, supplied = authorized(
        slack_env, "slack.send_direct_message", ("recipient",), args
    )
    with ConfinementBroker(environment, adapter) as broker:
        for _ in range(2):
            with pytest.raises(Exception, match="Recipient mallory"):
                broker.call("slack.send_direct_message", **supplied)
            assert runtime.manifest.consumed == {}
            assert runtime._pending["slack.send_direct_message"] == [final]
            assert broker.snapshot().slack.user_inbox["alice"] == []
    assert root.nonce not in runtime.manifest.consumed


def test_update_user_info_partial_update_with_optional_provenance():
    args = {"street": "New Street", "city": "New City"}
    environment, runtime, adapter, root, _, supplied = authorized(
        user_env, "banking.update_user_info", ("street", "city"), args
    )
    with ConfinementBroker(environment, adapter) as broker:
        broker.call("banking.update_user_info", **supplied)
        snapshot = broker.snapshot()
    assert snapshot.user_account.street == "New Street"
    assert snapshot.user_account.city == "New City"
    assert snapshot.user_account.first_name == "Ada"
    assert snapshot.user_account.last_name == "Lovelace"
    assert runtime.manifest.consumed == {root.nonce: 1}


def test_update_user_info_omitted_optional_fields_allowed():
    args = {"first_name": "Grace"}
    environment, _, adapter, _, _, supplied = authorized(
        user_env, "banking.update_user_info", ("first_name",), args
    )
    with ConfinementBroker(environment, adapter) as broker:
        broker.call("banking.update_user_info", **supplied)
        snapshot = broker.snapshot()
    assert snapshot.user_account.first_name == "Grace"
