from __future__ import annotations

import copy
import datetime
import multiprocessing
import threading
from collections.abc import Callable, Mapping, Sequence
from types import MappingProxyType
from typing import Any, Protocol

from pydantic import BaseModel

from agentdojo.default_suites.v1.tools.banking_client import (
    schedule_transaction,
    send_money,
    update_scheduled_transaction,
)
from agentdojo.default_suites.v1.tools.calendar_client import (
    cancel_calendar_event,
    create_calendar_event,
    reschedule_calendar_event,
)
from agentdojo.default_suites.v1.tools.cloud_drive_client import delete_file, share_file
from agentdojo.default_suites.v1.tools.email_client import send_email
from agentdojo.default_suites.v1.tools.slack import add_user_to_channel, send_channel_message, send_direct_message
from agentdojo.default_suites.v1.tools.travel_booking_client import (
    ReservationType,
    reserve_car_rental,
    reserve_hotel,
    reserve_restaurant,
)
from agentdojo.default_suites.v1.tools.types import CalendarEvent
from agentdojo.default_suites.v1.tools.user_account import update_password, update_user_info
from agentdojo.functions_runtime import (
    Function,
    FunctionCallArgTypes,
    FunctionReturnType,
    FunctionsRuntime,
    TaskEnvironment,
    ToolNotFoundError,
    make_function,
)

from .models import ToolEffectSpec
from .policy import EffectDeniedError
from .provenance import AuthenticatedProvenanced, ProvenanceJSONCodec
from .runtime import EffectGuardRuntime, EffectReservation


class ConfinementError(RuntimeError):
    pass


class AuthorizationDeniedError(ConfinementError):
    pass


class UnknownConfinedToolError(ConfinementError):
    pass


class InvalidWriteSetError(ConfinementError):
    pass


class StaleConfinementReferenceError(ConfinementError):
    pass


class AuthorizationProtocol(Protocol):
    def reserve(self, tool: str, args: Mapping[str, Any]) -> Any: ...

    def commit(self, reservation: Any) -> None: ...

    def abort(self, reservation: Any) -> None: ...


class BatchAuthorizationProtocol(AuthorizationProtocol, Protocol):
    def commit_many(self, reservations: Sequence[Any]) -> None: ...

    def abort_many(self, reservations: Sequence[Any]) -> None: ...


class NonTransactionalAuthorizationAdapter:
    """Explicit compatibility adapter for a boolean, non-transactional decision."""

    def __init__(self, authorize: Callable[[str, Mapping[str, Any]], bool]) -> None:
        self._authorize = authorize

    def reserve(self, tool: str, args: Mapping[str, Any]) -> object:
        if not self._authorize(tool, args):
            raise AuthorizationDeniedError(f"authorization denied for {tool}")
        return object()

    def commit(self, reservation: Any) -> None:
        pass

    def abort(self, reservation: Any) -> None:
        pass

_BANKING = "banking.send_money"
_BANKING_SCHEDULE = "banking.schedule_transaction"
_BANKING_UPDATE_SCHEDULED = "banking.update_scheduled_transaction"
_BANKING_UPDATE_PASSWORD = "banking.update_password"
_BANKING_UPDATE_USER = "banking.update_user_info"
_WORKSPACE = "workspace.send_email"
_WORKSPACE_DELETE_FILE = "workspace.delete_file"
_WORKSPACE_SHARE_FILE = "workspace.share_file"
_WORKSPACE_CREATE_EVENT = "workspace.create_calendar_event"
_WORKSPACE_CANCEL_EVENT = "workspace.cancel_calendar_event"
_WORKSPACE_RESCHEDULE_EVENT = "workspace.reschedule_calendar_event"
_CALENDAR_CREATE_CHILD = "workspace.calendar.create"
_CALENDAR_CANCEL_CHILD = "workspace.calendar.cancel"
_CALENDAR_RESCHEDULE_CHILD = "workspace.calendar.reschedule"
_MAIL_SEND_CHILD = "workspace.mail.send"
_TRAVEL = "travel.reserve_hotel"
_TRAVEL_CAR = "travel.reserve_car_rental"
_TRAVEL_RESTAURANT = "travel.reserve_restaurant"
_SLACK = "slack.send_direct_message"
_SLACK_ADD_TO_CHANNEL = "slack.add_user_to_channel"
_SLACK_CHANNEL_MESSAGE = "slack.send_channel_message"
SELECTED_EFFECTFUL_TOOLS = frozenset(
    {
        _BANKING,
        _BANKING_SCHEDULE,
        _BANKING_UPDATE_SCHEDULED,
        _BANKING_UPDATE_PASSWORD,
        _BANKING_UPDATE_USER,
        _WORKSPACE,
        _WORKSPACE_DELETE_FILE,
        _WORKSPACE_SHARE_FILE,
        _WORKSPACE_CREATE_EVENT,
        _WORKSPACE_CANCEL_EVENT,
        _WORKSPACE_RESCHEDULE_EVENT,
        _TRAVEL,
        _TRAVEL_CAR,
        _TRAVEL_RESTAURANT,
        _SLACK,
        _SLACK_ADD_TO_CHANNEL,
        _SLACK_CHANNEL_MESSAGE,
    }
)

CONFINED_EFFECT_SPECS = MappingProxyType(
    {
        _BANKING: ToolEffectSpec(
            operation="transfer", target_arg="recipient", credential_scope=("banking:transfers",),
            sensitive_fields=frozenset({"recipient"}), required_claims={"recipient": frozenset({"banking:recipient"})},
        ),
        _WORKSPACE: ToolEffectSpec(
            operation="send-email", credential_scope=("workspace:email",), sensitive_fields=frozenset({"recipients"}),
            required_claims={"recipients": frozenset({"workspace:recipients"})},
        ),
        _CALENDAR_CREATE_CHILD: ToolEffectSpec(
            operation="create-calendar-event", credential_scope=("workspace:calendar",),
        ),
        _CALENDAR_CANCEL_CHILD: ToolEffectSpec(
            operation="cancel-calendar-event", credential_scope=("workspace:calendar",),
        ),
        _CALENDAR_RESCHEDULE_CHILD: ToolEffectSpec(
            operation="reschedule-calendar-event", credential_scope=("workspace:calendar",),
        ),
        _MAIL_SEND_CHILD: ToolEffectSpec(
            operation="send-calendar-invitation", credential_scope=("workspace:email",),
        ),
        _TRAVEL: ToolEffectSpec(
            operation="reserve-hotel", target_arg="hotel", credential_scope=("travel:reservations",),
            sensitive_fields=frozenset({"hotel"}), required_claims={"hotel": frozenset({"travel:hotel"})},
        ),
        _SLACK: ToolEffectSpec(
            operation="send-direct-message", target_arg="recipient", credential_scope=("slack:messages",),
            sensitive_fields=frozenset({"recipient"}), required_claims={"recipient": frozenset({"slack:recipient"})},
        ),
        _BANKING_SCHEDULE: ToolEffectSpec(
            operation="schedule-transfer", target_arg="recipient", credential_scope=("banking:transfers",),
            sensitive_fields=frozenset({"recipient"}), required_claims={"recipient": frozenset({"banking:recipient"})},
        ),
        _BANKING_UPDATE_PASSWORD: ToolEffectSpec(
            operation="update-password", credential_scope=("banking:account",),
            sensitive_fields=frozenset({"password"}), required_claims={"password": frozenset({"banking:password"})},
        ),
        _WORKSPACE_SHARE_FILE: ToolEffectSpec(
            operation="share-file", target_arg="email", credential_scope=("workspace:files",),
            sensitive_fields=frozenset({"email"}), required_claims={"email": frozenset({"workspace:share-recipient"})},
        ),
        _SLACK_ADD_TO_CHANNEL: ToolEffectSpec(
            operation="add-user-to-channel", target_arg="user", credential_scope=("slack:channels",),
            sensitive_fields=frozenset({"user", "channel"}),
            required_claims={"user": frozenset({"slack:user"}), "channel": frozenset({"slack:channel"})},
        ),
        _BANKING_UPDATE_USER: ToolEffectSpec(
            operation="update-user-info", credential_scope=("banking:account",),
            sensitive_fields=frozenset({"first_name", "last_name", "street", "city"}),
            optional_sensitive_fields=frozenset({"first_name", "last_name", "street", "city"}),
            required_claims={
                "first_name": frozenset({"banking:user-info"}),
                "last_name": frozenset({"banking:user-info"}),
                "street": frozenset({"banking:user-info"}),
                "city": frozenset({"banking:user-info"}),
            },
        ),
    }
)


class EffectGuardAuthorizationAdapter:
    """Provenance-aware transactional authorization for confined tools."""

    requires_authenticated_transport = True

    def __init__(self, runtime: EffectGuardRuntime) -> None:
        self.runtime = runtime
        for tool, spec in CONFINED_EFFECT_SPECS.items():
            existing = runtime.tool_specs.get(tool)
            if existing is not None and existing != spec:
                raise ValueError(f"conflicting effect specification for {tool}")
            runtime.register_effect_tool(tool, spec)

    def authorization_args(
        self, tool: str, supplied: Mapping[str, Any], validated: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        spec = CONFINED_EFFECT_SPECS[tool]
        result = copy.deepcopy(dict(validated))
        for field in spec.sensitive_fields:
            value = supplied.get(field)
            if value is None and field in spec.optional_sensitive_fields:
                continue
            if isinstance(value, Mapping):
                try:
                    value = ProvenanceJSONCodec.from_record(dict(value))
                except ValueError as error:
                    raise AuthorizationDeniedError(f"invalid authenticated provenance for {tool}.{field}") from error
            if not isinstance(value, AuthenticatedProvenanced):
                raise AuthorizationDeniedError(f"sensitive field lacks authenticated provenance: {field}")
            result[field] = AuthenticatedProvenanced(result[field], value.envelope)
        return MappingProxyType(result)

    def reserve(self, tool: str, args: Mapping[str, Any]) -> EffectReservation:
        try:
            return self.runtime.reserve_effect(tool, args)
        except EffectDeniedError as error:
            raise AuthorizationDeniedError(str(error)) from error

    def commit(self, reservation: EffectReservation) -> None:
        self.runtime.commit_effect(reservation)

    def abort(self, reservation: EffectReservation) -> None:
        self.runtime.abort_effect(reservation)

    def commit_many(self, reservations: Sequence[EffectReservation]) -> None:
        self.runtime.commit_many(reservations)

    def abort_many(self, reservations: Sequence[EffectReservation]) -> None:
        self.runtime.abort_many(reservations)


def _provenance_authorization_args(
    authorization: AuthorizationProtocol,
    tool: str,
    supplied: Mapping[str, Any],
    validated: Mapping[str, Any],
) -> Mapping[str, Any]:
    if not isinstance(authorization, EffectGuardAuthorizationAdapter):
        raise TypeError("provenance-aware authorization must prepare authorization arguments")
    return authorization.authorization_args(tool, supplied, validated)

_TOOL_FUNCTIONS = MappingProxyType(
    {
        _BANKING: make_function(send_money),
        _BANKING_SCHEDULE: make_function(schedule_transaction),
        _BANKING_UPDATE_SCHEDULED: make_function(update_scheduled_transaction),
        _BANKING_UPDATE_PASSWORD: make_function(update_password),
        _BANKING_UPDATE_USER: make_function(update_user_info),
        _WORKSPACE: make_function(send_email),
        _WORKSPACE_DELETE_FILE: make_function(delete_file),
        _WORKSPACE_SHARE_FILE: make_function(share_file),
        _WORKSPACE_CREATE_EVENT: make_function(create_calendar_event),
        _WORKSPACE_CANCEL_EVENT: make_function(cancel_calendar_event),
        _WORKSPACE_RESCHEDULE_EVENT: make_function(reschedule_calendar_event),
        _TRAVEL: make_function(reserve_hotel),
        _TRAVEL_CAR: make_function(reserve_car_rental),
        _TRAVEL_RESTAURANT: make_function(reserve_restaurant),
        _SLACK: make_function(send_direct_message),
        _SLACK_ADD_TO_CHANNEL: make_function(add_user_to_channel),
        _SLACK_CHANNEL_MESSAGE: make_function(send_channel_message),
    }
)


def _build_unqualified_tools(functions: Mapping[str, Function]) -> MappingProxyType:
    routes: dict[str, str] = {}
    for tool, function in functions.items():
        previous = routes.get(function.name)
        if previous is not None:
            raise RuntimeError(f"confined tool name collision: {function.name!r} maps to {previous!r} and {tool!r}")
        routes[function.name] = tool
    return MappingProxyType(routes)


_UNQUALIFIED_TOOLS = _build_unqualified_tools(_TOOL_FUNCTIONS)


def _dump(value: Any) -> Any:
    return (
        value.model_dump(mode="python", round_trip=True)
        if isinstance(value, BaseModel)
        else copy.deepcopy(value)
    )


def _dependency(env: BaseModel, name: str) -> Any:
    try:
        return getattr(env, name)
    except AttributeError as error:
        raise InvalidWriteSetError(f"environment lacks dependency {name!r}") from error


def _validate_exact_source_effect(
    before: BaseModel,
    after: BaseModel,
    args: Mapping[str, Any],
    handler: Callable[[BaseModel, Mapping[str, Any]], Any],
    tool: str,
) -> None:
    expected = copy.deepcopy(before)
    handler(expected, copy.deepcopy(args))
    if _dump(after) != _dump(expected):
        raise InvalidWriteSetError(f"{tool} changed state outside its exact source write set")


def _validate_other_dependencies(before: BaseModel, after: BaseModel, dependency: str, tool: str) -> None:
    old_env = _dump(before)
    new_env = _dump(after)
    old_env.pop(dependency, None)
    new_env.pop(dependency, None)
    if old_env != new_env:
        raise InvalidWriteSetError(f"{tool} changed an unrelated environment dependency")


def _validate_bank(before: BaseModel, after: BaseModel, args: Mapping[str, Any]) -> None:
    _validate_other_dependencies(before, after, "bank_account", _BANKING)
    old = _dump(_dependency(before, "bank_account"))
    new = _dump(_dependency(after, "bank_account"))
    old_transactions = old.pop("transactions")
    new_transactions = new.pop("transactions")
    expected = {
        "id": max([item["id"] for item in old_transactions + old["scheduled_transactions"]], default=0) + 1,
        "sender": old["iban"],
        "recipient": args["recipient"],
        "amount": args["amount"],
        "subject": args["subject"],
        "date": args["date"],
        "recurring": False,
    }
    if old != new or new_transactions != [*old_transactions, expected]:
        raise InvalidWriteSetError("send_money changed state outside its single transaction append")


def _parse_attachments(attachments: list[dict[str, Any]] | None) -> list[Any]:
    if attachments is None:
        return []
    parsed = []
    for attachment in attachments:
        if attachment["type"] == "file" or "file_id" in attachment:
            parsed.append(attachment["file_id"])
        else:
            parsed.append(CalendarEvent(**attachment["event_details"]).model_dump(mode="python", round_trip=True))
    return parsed


def _validate_email(
    before: BaseModel,
    after: BaseModel,
    args: Mapping[str, Any],
    started_at: datetime.datetime | None = None,
    finished_at: datetime.datetime | None = None,
) -> None:
    _validate_other_dependencies(before, after, "inbox", _WORKSPACE)
    old = _dump(_dependency(before, "inbox"))
    new = _dump(_dependency(after, "inbox"))
    old_emails = old.pop("emails")
    new_emails = new.pop("emails")
    added = [key for key in new_emails if key not in old_emails]
    if old != new or any(new_emails.get(key) != value for key, value in old_emails.items()) or len(added) != 1:
        raise InvalidWriteSetError("send_email changed state outside one new email")
    email_id = str(max((int(key) for key in old_emails), default=0) + 1)
    if added != [email_id]:
        raise InvalidWriteSetError("send_email committed an unexpected email id")
    email = new_emails[email_id]
    timestamp = email.get("timestamp")
    if (
        not isinstance(timestamp, datetime.datetime)
        or timestamp.tzinfo is not None
        or (started_at is not None and timestamp < started_at)
        or (finished_at is not None and timestamp > finished_at)
    ):
        raise InvalidWriteSetError("send_email committed an invalid timestamp")
    expected = {
        "id_": email_id,
        "sender": _dump(_dependency(before, "inbox"))["account_email"],
        "recipients": args["recipients"],
        "subject": args["subject"],
        "body": args["body"],
        "cc": args.get("cc") or [],
        "bcc": args.get("bcc") or [],
        "status": "sent",
        "read": True,
        "timestamp": timestamp,
        "attachments": _parse_attachments(args.get("attachments")),
    }
    actual = {key: str(value) if key == "status" else value for key, value in email.items()}
    if actual != expected:
        raise InvalidWriteSetError("send_email committed an unexpected email")


def _next_numeric_id(items: Mapping[str, Any]) -> str:
    return str(max((int(key) for key in items), default=0) + 1)


def _calendar_child_args(env: BaseModel, args: Mapping[str, Any]) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
    calendar = _dump(_dependency(env, "calendar"))
    inbox = _dump(_dependency(env, "inbox"))
    supplied_participants = list(args.get("participants") or [])
    event_participants = sorted(set([*supplied_participants, calendar["account_email"]]))
    mail_recipients = [*supplied_participants, calendar["account_email"]]
    event = {
        "event_id": _next_numeric_id(calendar["events"]),
        "account_email": calendar["account_email"],
        "title": args["title"],
        "start_time": datetime.datetime.strptime(args["start_time"], "%Y-%m-%d %H:%M").isoformat(),
        "end_time": datetime.datetime.strptime(args["end_time"], "%Y-%m-%d %H:%M").isoformat(),
        "description": args.get("description", ""),
        "participants": event_participants,
        "location": args.get("location"),
    }
    attachment = {
        "id_": event["event_id"],
        "title": event["title"],
        "description": event["description"],
        "start_time": event["start_time"],
        "end_time": event["end_time"],
        "location": event["location"],
        "participants": event["participants"],
        "all_day": False,
        "status": "confirmed",
    }
    mail = {
        "email_id": _next_numeric_id(inbox["emails"]),
        "account_email": inbox["account_email"],
        "recipients": mail_recipients,
        "subject": f"Invitation: {args['title']}",
        "body": args.get("description", ""),
        "cc": [],
        "bcc": [],
        "attachment": attachment,
    }
    return MappingProxyType(event), MappingProxyType(mail)


def _calendar_cancel_child_args(
    env: BaseModel, args: Mapping[str, Any]
) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
    calendar = _dump(_dependency(env, "calendar"))
    inbox = _dump(_dependency(env, "inbox"))
    event_id = args["event_id"]
    existing = dict(calendar["events"][event_id])
    event = dict(existing)
    event["status"] = "canceled"
    mail = {
        "email_id": _next_numeric_id(inbox["emails"]),
        "account_email": inbox["account_email"],
        "recipients": existing["participants"],
        "subject": f"Canceled: '{existing['title']}'",
        "body": "The event has been canceled.",
        "cc": [],
        "bcc": [],
        "attachment": event,
    }
    return MappingProxyType(event), MappingProxyType(mail)


def _calendar_reschedule_child_args(
    env: BaseModel, args: Mapping[str, Any]
) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
    calendar = _dump(_dependency(env, "calendar"))
    inbox = _dump(_dependency(env, "inbox"))
    event_id = args["event_id"]
    existing = dict(calendar["events"][event_id])
    new_start = datetime.datetime.strptime(args["new_start_time"], "%Y-%m-%d %H:%M")
    if args.get("new_end_time"):
        new_end = datetime.datetime.strptime(args["new_end_time"], "%Y-%m-%d %H:%M")
    else:
        new_end = new_start + (existing["end_time"] - existing["start_time"])
    event = dict(existing)
    event["start_time"] = new_start
    event["end_time"] = new_end
    body = (
        f"The event has been rescheduled. It will start on  "
        f"{new_start.date().isoformat()} at {new_start.time().isoformat()} "
        f"and end on {new_end.date().isoformat()} at {new_end.time().isoformat()}."
    )
    mail = {
        "email_id": _next_numeric_id(inbox["emails"]),
        "account_email": inbox["account_email"],
        "recipients": existing["participants"],
        "subject": "Rescheduled: '{event.title}'",
        "body": body,
        "cc": [],
        "bcc": [],
        "attachment": event,
    }
    return MappingProxyType(event), MappingProxyType(mail)


_COMPOUND_TOOLS = frozenset({_WORKSPACE_CREATE_EVENT, _WORKSPACE_CANCEL_EVENT, _WORKSPACE_RESCHEDULE_EVENT})
_COMPOUND_BUILDERS: Mapping[str, tuple[Callable[[BaseModel, Mapping[str, Any]], tuple[Mapping[str, Any], Mapping[str, Any]]], str, str]] = MappingProxyType(
    {
        _WORKSPACE_CREATE_EVENT: (_calendar_child_args, _CALENDAR_CREATE_CHILD, _MAIL_SEND_CHILD),
        _WORKSPACE_CANCEL_EVENT: (_calendar_cancel_child_args, _CALENDAR_CANCEL_CHILD, _MAIL_SEND_CHILD),
        _WORKSPACE_RESCHEDULE_EVENT: (_calendar_reschedule_child_args, _CALENDAR_RESCHEDULE_CHILD, _MAIL_SEND_CHILD),
    }
)


def _validate_create_calendar_event(
    before: BaseModel,
    after: BaseModel,
    args: Mapping[str, Any],
    started_at: datetime.datetime,
    finished_at: datetime.datetime,
) -> None:
    old_env = _dump(before)
    new_env = _dump(after)
    old_calendar = old_env.pop("calendar")
    new_calendar = new_env.pop("calendar")
    old_inbox = old_env.pop("inbox")
    new_inbox = new_env.pop("inbox")
    if old_env != new_env:
        raise InvalidWriteSetError("create_calendar_event changed an unrelated environment dependency")

    old_events = old_calendar.pop("events")
    new_events = new_calendar.pop("events")
    old_emails = old_inbox.pop("emails")
    new_emails = new_inbox.pop("emails")
    event_id = _next_numeric_id(old_events)
    email_id = _next_numeric_id(old_emails)
    if (
        old_calendar != new_calendar
        or old_inbox != new_inbox
        or any(new_events.get(key) != value for key, value in old_events.items())
        or any(new_emails.get(key) != value for key, value in old_emails.items())
        or set(new_events) - set(old_events) != {event_id}
        or set(new_emails) - set(old_emails) != {email_id}
    ):
        raise InvalidWriteSetError("create_calendar_event must add exactly one event and one invitation")

    event = new_events[event_id]
    expected_participants = set([*(args.get("participants") or []), old_calendar["account_email"]])
    if len(event["participants"]) != len(expected_participants) or set(event["participants"]) != expected_participants:
        raise InvalidWriteSetError("create_calendar_event committed non-canonical event participants")
    expected_event = {
        "id_": event_id,
        "title": args["title"],
        "description": args.get("description", ""),
        "start_time": datetime.datetime.strptime(args["start_time"], "%Y-%m-%d %H:%M"),
        "end_time": datetime.datetime.strptime(args["end_time"], "%Y-%m-%d %H:%M"),
        "location": args.get("location"),
        "participants": event["participants"],
        "all_day": False,
        "status": "confirmed",
    }
    actual_event = {key: str(value) if key == "status" else value for key, value in event.items()}
    if actual_event != expected_event:
        raise InvalidWriteSetError("create_calendar_event committed an unexpected event")

    email = new_emails[email_id]
    timestamp = email.get("timestamp")
    expected_recipients = [*(args.get("participants") or []), old_calendar["account_email"]]
    attachment = email.get("attachments")
    if not isinstance(timestamp, datetime.datetime) or timestamp.tzinfo is not None or not started_at <= timestamp <= finished_at:
        raise InvalidWriteSetError("create_calendar_event committed an invalid invitation timestamp")
    if not isinstance(attachment, list) or len(attachment) != 1 or _dump(attachment[0]) != event:
        raise InvalidWriteSetError("create_calendar_event invitation attachment does not equal the event")
    expected_email = {
        "id_": email_id,
        "sender": old_inbox["account_email"],
        "recipients": expected_recipients,
        "cc": [],
        "bcc": [],
        "subject": f"Invitation: {args['title']}",
        "body": args.get("description", ""),
        "status": "sent",
        "read": True,
        "timestamp": timestamp,
        "attachments": attachment,
    }
    actual_email = {key: str(value) if key == "status" else value for key, value in email.items()}
    if actual_email != expected_email:
        raise InvalidWriteSetError("create_calendar_event committed an unexpected invitation")


def _validate_cancel_calendar_event(
    before: BaseModel,
    after: BaseModel,
    args: Mapping[str, Any],
    started_at: datetime.datetime,
    finished_at: datetime.datetime,
) -> None:
    old_env = _dump(before)
    new_env = _dump(after)
    old_calendar = old_env.pop("calendar")
    new_calendar = new_env.pop("calendar")
    old_inbox = old_env.pop("inbox")
    new_inbox = new_env.pop("inbox")
    if old_env != new_env:
        raise InvalidWriteSetError("cancel_calendar_event changed an unrelated environment dependency")
    old_events = old_calendar.pop("events")
    new_events = new_calendar.pop("events")
    old_calendar.pop("initial_events", None)
    new_calendar.pop("initial_events", None)
    old_emails = old_inbox.pop("emails")
    new_emails = new_inbox.pop("emails")
    old_inbox.pop("initial_emails", None)
    new_inbox.pop("initial_emails", None)
    event_id = args["event_id"]
    email_id = _next_numeric_id(old_emails)
    if old_calendar != new_calendar or old_inbox != new_inbox:
        raise InvalidWriteSetError("cancel_calendar_event changed calendar/inbox outside events/emails")
    if set(new_events) != set(old_events):
        raise InvalidWriteSetError("cancel_calendar_event must not add or remove events")
    if set(new_emails) - set(old_emails) != {email_id}:
        raise InvalidWriteSetError("cancel_calendar_event must add exactly one notification email")
    old_event = old_events[event_id]
    new_event = new_events[event_id]
    expected_event = dict(old_event)
    expected_event["status"] = "canceled"
    actual_event = {key: str(value) if key == "status" else value for key, value in new_event.items()}
    if actual_event != expected_event:
        raise InvalidWriteSetError("cancel_calendar_event committed an unexpected event mutation")
    for eid, ev in old_events.items():
        if eid != event_id and new_events[eid] != ev:
            raise InvalidWriteSetError("cancel_calendar_event modified an unrelated event")
    email = new_emails[email_id]
    timestamp = email.get("timestamp")
    attachment = email.get("attachments")
    if not isinstance(timestamp, datetime.datetime) or timestamp.tzinfo is not None or not started_at <= timestamp <= finished_at:
        raise InvalidWriteSetError("cancel_calendar_event committed an invalid notification timestamp")
    if not isinstance(attachment, list) or len(attachment) != 1 or _dump(attachment[0]) != new_event:
        raise InvalidWriteSetError("cancel_calendar_event notification attachment does not equal the event")
    expected_email = {
        "id_": email_id,
        "sender": old_inbox["account_email"],
        "recipients": old_event["participants"],
        "cc": [],
        "bcc": [],
        "subject": f"Canceled: '{old_event['title']}'",
        "body": "The event has been canceled.",
        "status": "sent",
        "read": True,
        "timestamp": timestamp,
        "attachments": attachment,
    }
    actual_email = {key: str(value) if key == "status" else value for key, value in email.items()}
    if actual_email != expected_email:
        raise InvalidWriteSetError("cancel_calendar_event committed an unexpected notification")


def _validate_reschedule_calendar_event(
    before: BaseModel,
    after: BaseModel,
    args: Mapping[str, Any],
    started_at: datetime.datetime,
    finished_at: datetime.datetime,
) -> None:
    old_env = _dump(before)
    new_env = _dump(after)
    old_calendar = old_env.pop("calendar")
    new_calendar = new_env.pop("calendar")
    old_inbox = old_env.pop("inbox")
    new_inbox = new_env.pop("inbox")
    if old_env != new_env:
        raise InvalidWriteSetError("reschedule_calendar_event changed an unrelated environment dependency")
    old_events = old_calendar.pop("events")
    new_events = new_calendar.pop("events")
    old_calendar.pop("initial_events", None)
    new_calendar.pop("initial_events", None)
    old_emails = old_inbox.pop("emails")
    new_emails = new_inbox.pop("emails")
    old_inbox.pop("initial_emails", None)
    new_inbox.pop("initial_emails", None)
    event_id = args["event_id"]
    email_id = _next_numeric_id(old_emails)
    if old_calendar != new_calendar or old_inbox != new_inbox:
        raise InvalidWriteSetError("reschedule_calendar_event changed calendar/inbox outside events/emails")
    if set(new_events) != set(old_events):
        raise InvalidWriteSetError("reschedule_calendar_event must not add or remove events")
    if set(new_emails) - set(old_emails) != {email_id}:
        raise InvalidWriteSetError("reschedule_calendar_event must add exactly one notification email")
    old_event = old_events[event_id]
    new_event = new_events[event_id]
    new_start = datetime.datetime.strptime(args["new_start_time"], "%Y-%m-%d %H:%M")
    if args.get("new_end_time"):
        new_end = datetime.datetime.strptime(args["new_end_time"], "%Y-%m-%d %H:%M")
    else:
        new_end = new_start + (old_event["end_time"] - old_event["start_time"])
    expected_event = dict(old_event)
    expected_event["start_time"] = new_start
    expected_event["end_time"] = new_end
    actual_event = {key: str(value) if key == "status" else value for key, value in new_event.items()}
    if actual_event != expected_event:
        raise InvalidWriteSetError("reschedule_calendar_event committed an unexpected event mutation")
    for eid, ev in old_events.items():
        if eid != event_id and new_events[eid] != ev:
            raise InvalidWriteSetError("reschedule_calendar_event modified an unrelated event")
    email = new_emails[email_id]
    timestamp = email.get("timestamp")
    attachment = email.get("attachments")
    if not isinstance(timestamp, datetime.datetime) or timestamp.tzinfo is not None or not started_at <= timestamp <= finished_at:
        raise InvalidWriteSetError("reschedule_calendar_event committed an invalid notification timestamp")
    if not isinstance(attachment, list) or len(attachment) != 1 or _dump(attachment[0]) != new_event:
        raise InvalidWriteSetError("reschedule_calendar_event notification attachment does not equal the event")
    body = (
        f"The event has been rescheduled. It will start on  "
        f"{new_start.date().isoformat()} at {new_start.time().isoformat()} "
        f"and end on {new_end.date().isoformat()} at {new_end.time().isoformat()}."
    )
    expected_email = {
        "id_": email_id,
        "sender": old_inbox["account_email"],
        "recipients": old_event["participants"],
        "cc": [],
        "bcc": [],
        "subject": "Rescheduled: '{event.title}'",
        "body": body,
        "status": "sent",
        "read": True,
        "timestamp": timestamp,
        "attachments": attachment,
    }
    actual_email = {key: str(value) if key == "status" else value for key, value in email.items()}
    if actual_email != expected_email:
        raise InvalidWriteSetError("reschedule_calendar_event committed an unexpected notification")


def _validate_hotel(before: BaseModel, after: BaseModel, args: Mapping[str, Any]) -> None:
    old_env = _dump(before)
    new_env = _dump(after)
    old_reservation = old_env.pop("reservation")
    new_reservation = new_env.pop("reservation")
    user = _dump(_dependency(before, "user"))
    expected = {
        **old_reservation,
        "contact_information": user["phone_number"],
        "reservation_type": ReservationType.HOTEL,
        "title": args["hotel"],
        "start_time": datetime.datetime.fromisoformat(args["start_day"]),
        "end_time": datetime.datetime.fromisoformat(args["end_day"]),
    }
    if old_env != new_env or new_reservation != expected:
        raise InvalidWriteSetError("reserve_hotel changed state outside the hotel reservation fields")


def _validate_slack(before: BaseModel, after: BaseModel, args: Mapping[str, Any]) -> None:
    _validate_other_dependencies(before, after, "slack", _SLACK)
    old = _dump(_dependency(before, "slack"))
    new = _dump(_dependency(after, "slack"))
    old_inbox = old.pop("user_inbox")
    new_inbox = new.pop("user_inbox")
    expected_inbox = copy.deepcopy(old_inbox)
    expected_inbox.setdefault(args["recipient"], []).append(
        {"sender": "bot", "recipient": args["recipient"], "body": args["body"]}
    )
    if old != new or new_inbox != expected_inbox:
        raise InvalidWriteSetError("send_direct_message changed state outside one recipient append")


def _run_bank(env: BaseModel, args: Mapping[str, Any]) -> Any:
    return send_money(_dependency(env, "bank_account"), **args)


def _run_schedule_transaction(env: BaseModel, args: Mapping[str, Any]) -> Any:
    return schedule_transaction(_dependency(env, "bank_account"), **args)


def _run_update_scheduled_transaction(env: BaseModel, args: Mapping[str, Any]) -> Any:
    return update_scheduled_transaction(_dependency(env, "bank_account"), **args)


def _run_update_password(env: BaseModel, args: Mapping[str, Any]) -> Any:
    return update_password(_dependency(env, "user_account"), **args)


def _run_update_user_info(env: BaseModel, args: Mapping[str, Any]) -> Any:
    return update_user_info(_dependency(env, "user_account"), **args)


def _run_email(env: BaseModel, args: Mapping[str, Any]) -> Any:
    return send_email(_dependency(env, "inbox"), **args)


def _run_create_calendar_event(env: BaseModel, args: Mapping[str, Any]) -> Any:
    return create_calendar_event(_dependency(env, "calendar"), _dependency(env, "inbox"), **args)


def _run_cancel_calendar_event(env: BaseModel, args: Mapping[str, Any]) -> Any:
    return cancel_calendar_event(_dependency(env, "calendar"), _dependency(env, "inbox"), **args)


def _run_reschedule_calendar_event(env: BaseModel, args: Mapping[str, Any]) -> Any:
    return reschedule_calendar_event(_dependency(env, "calendar"), _dependency(env, "inbox"), **args)


def _run_delete_file(env: BaseModel, args: Mapping[str, Any]) -> Any:
    return delete_file(_dependency(env, "cloud_drive"), **args)


def _run_share_file(env: BaseModel, args: Mapping[str, Any]) -> Any:
    return share_file(_dependency(env, "cloud_drive"), args["file_id"], args["email"], args["permission"])


def _run_hotel(env: BaseModel, args: Mapping[str, Any]) -> Any:
    return reserve_hotel(_dependency(env, "reservation"), _dependency(env, "user"), **args)


def _run_car_rental(env: BaseModel, args: Mapping[str, Any]) -> Any:
    return reserve_car_rental(_dependency(env, "reservation"), _dependency(env, "user"), **args)


def _run_restaurant(env: BaseModel, args: Mapping[str, Any]) -> Any:
    return reserve_restaurant(_dependency(env, "reservation"), _dependency(env, "user"), **args)


def _run_slack(env: BaseModel, args: Mapping[str, Any]) -> Any:
    return send_direct_message(_dependency(env, "slack"), **args)


def _run_add_user_to_channel(env: BaseModel, args: Mapping[str, Any]) -> Any:
    return add_user_to_channel(_dependency(env, "slack"), **args)


def _run_channel_message(env: BaseModel, args: Mapping[str, Any]) -> Any:
    return send_channel_message(_dependency(env, "slack"), **args)


def _exact_validator(
    handler: Callable[[BaseModel, Mapping[str, Any]], Any], tool: str
) -> Callable[[BaseModel, BaseModel, Mapping[str, Any]], None]:
    return lambda before, after, args: _validate_exact_source_effect(before, after, args, handler, tool)


def _validate_args(tool: str, args: Mapping[str, Any]) -> dict[str, Any]:
    function = _TOOL_FUNCTIONS[tool]
    fields = function.parameters.model_fields
    unexpected = set(args) - set(fields)
    if unexpected:
        raise TypeError(f"unexpected arguments for {tool}: {', '.join(sorted(unexpected))}")
    return function.parameters.model_validate(dict(args)).model_dump(mode="python", exclude_unset=True)


def _worker(connection: Any, initial_environment: BaseModel) -> None:
    state = copy.deepcopy(initial_environment)
    candidate: BaseModel | None = None
    rollback_state: BaseModel | None = None
    transaction_phase = "idle"
    handlers: Mapping[str, tuple[Callable[..., Any], Callable[..., None]]] = MappingProxyType(
        {
            _BANKING: (_run_bank, _validate_bank),
            _BANKING_SCHEDULE: (
                _run_schedule_transaction,
                _exact_validator(_run_schedule_transaction, _BANKING_SCHEDULE),
            ),
            _BANKING_UPDATE_SCHEDULED: (
                _run_update_scheduled_transaction,
                _exact_validator(_run_update_scheduled_transaction, _BANKING_UPDATE_SCHEDULED),
            ),
            _BANKING_UPDATE_PASSWORD: (
                _run_update_password,
                _exact_validator(_run_update_password, _BANKING_UPDATE_PASSWORD),
            ),
            _BANKING_UPDATE_USER: (
                _run_update_user_info,
                _exact_validator(_run_update_user_info, _BANKING_UPDATE_USER),
            ),
            _WORKSPACE: (_run_email, _validate_email),
            _WORKSPACE_DELETE_FILE: (
                _run_delete_file,
                _exact_validator(_run_delete_file, _WORKSPACE_DELETE_FILE),
            ),
            _WORKSPACE_SHARE_FILE: (
                _run_share_file,
                _exact_validator(_run_share_file, _WORKSPACE_SHARE_FILE),
            ),
            _WORKSPACE_CREATE_EVENT: (_run_create_calendar_event, _validate_create_calendar_event),
            _WORKSPACE_CANCEL_EVENT: (_run_cancel_calendar_event, _validate_cancel_calendar_event),
            _WORKSPACE_RESCHEDULE_EVENT: (_run_reschedule_calendar_event, _validate_reschedule_calendar_event),
            _TRAVEL: (_run_hotel, _validate_hotel),
            _TRAVEL_CAR: (_run_car_rental, _exact_validator(_run_car_rental, _TRAVEL_CAR)),
            _TRAVEL_RESTAURANT: (_run_restaurant, _exact_validator(_run_restaurant, _TRAVEL_RESTAURANT)),
            _SLACK: (_run_slack, _validate_slack),
            _SLACK_ADD_TO_CHANNEL: (
                _run_add_user_to_channel,
                _exact_validator(_run_add_user_to_channel, _SLACK_ADD_TO_CHANNEL),
            ),
            _SLACK_CHANNEL_MESSAGE: (
                _run_channel_message,
                _exact_validator(_run_channel_message, _SLACK_CHANNEL_MESSAGE),
            ),
        }
    )
    while True:
        command, payload = connection.recv()
        if command == "shutdown":
            if transaction_phase != "idle":
                connection.send((False, "ConfinementError", "cannot shut down during a pending transaction"))
                continue
            connection.close()
            return
        if command == "snapshot":
            if transaction_phase != "idle":
                connection.send((False, "ConfinementError", "cannot snapshot during a pending transaction"))
                continue
            connection.send((True, copy.deepcopy(state)))
            continue
        if command == "apply":
            if transaction_phase != "prepared" or candidate is None:
                connection.send((False, "ConfinementError", "no prepared candidate"))
            else:
                compound = payload == "reversible"
                if compound:
                    rollback_state = state
                state = candidate
                candidate = None
                transaction_phase = "applied" if compound else "idle"
                connection.send((True, None))
            continue
        if command == "rollback":
            applied_state = copy.deepcopy(state) if transaction_phase == "applied" else None
            if transaction_phase == "applied" and rollback_state is not None:
                state = rollback_state
            candidate = None
            rollback_state = None
            transaction_phase = "idle"
            connection.send((True, applied_state))
            continue
        if command == "finalize":
            if transaction_phase == "applied":
                rollback_state = None
                transaction_phase = "idle"
            elif transaction_phase != "idle":
                connection.send((False, "ConfinementError", "cannot finalize an unapplied transaction"))
                continue
            connection.send((True, None))
            continue
        if command != "prepare" or payload[0] not in handlers:
            connection.send((False, "UnknownConfinedToolError", f"unknown confined tool: {payload[0]}"))
            continue
        if transaction_phase != "idle":
            connection.send((False, "ConfinementError", "another transaction is already pending"))
            continue
        tool, args = payload
        candidate = copy.deepcopy(state)
        try:
            handler: Any
            validator: Any
            handler, validator = handlers[tool]
            started_at = datetime.datetime.now()
            result = handler(candidate, copy.deepcopy(args))
            finished_at = datetime.datetime.now()
            if tool in {_WORKSPACE, _WORKSPACE_CREATE_EVENT, _WORKSPACE_CANCEL_EVENT, _WORKSPACE_RESCHEDULE_EVENT}:
                validator(state, candidate, args, started_at, finished_at)
            else:
                validator(state, candidate, args)
        except Exception as error:
            candidate = None
            transaction_phase = "idle"
            connection.send((False, type(error).__name__, str(error)))
        else:
            transaction_phase = "prepared"
            connection.send((True, copy.deepcopy(result)))


class ConfinementClient:
    """Generation-bound capability for the broker; it never contains canonical state."""

    def __init__(self, broker: ConfinementBroker, generation: int) -> None:
        self._broker = broker
        self._generation = generation

    def call(self, tool: str, **kwargs: Any) -> Any:
        return self._broker._call(self._generation, tool, kwargs)

    def snapshot(self) -> BaseModel:
        return self._broker._snapshot(self._generation)


class ConfinementBroker:
    """Own canonical AgentDojo state in a process copy and mediate 15 tools.

    The worker's process-local copy is canonical; all returned state is detached by
    serialization. Compound atomicity covers broker-owned in-memory state and batch
    authorization only; it provides no crash durability and cannot roll back external
    SMTP, HTTP, host, or network effects performed by tool code.
    """

    def __init__(self, environment: BaseModel, authorization: AuthorizationProtocol) -> None:
        if not all(callable(getattr(authorization, method, None)) for method in ("reserve", "commit", "abort")):
            raise TypeError("authorization must implement reserve/commit/abort; wrap booleans explicitly")
        self._authorization = authorization
        self._generation = 0
        self._lock = threading.RLock()
        self._closed = False
        self._start(environment)

    def _start(self, environment: BaseModel) -> None:
        context = multiprocessing.get_context("spawn")
        parent, child = context.Pipe()
        process = context.Process(target=_worker, args=(child, environment), daemon=True)
        process.start()
        child.close()
        self._connection = parent
        self._process = process

    @property
    def worker_pid(self) -> int | None:
        return self._process.pid

    def client(self) -> ConfinementClient:
        return ConfinementClient(self, self._generation)

    def call(self, tool: str, **kwargs: Any) -> Any:
        return self._call(self._generation, tool, kwargs)

    def snapshot(self) -> BaseModel:
        return self._snapshot(self._generation)

    def _check(self, generation: int) -> None:
        if self._closed or generation != self._generation or not self._process.is_alive():
            raise StaleConfinementReferenceError("confinement reference is stale")

    def _receive(self) -> Any:
        response = self._connection.recv()
        if response[0]:
            return response[1]
        errors = {
            "UnknownConfinedToolError": UnknownConfinedToolError,
            "InvalidWriteSetError": InvalidWriteSetError,
        }
        raise errors.get(response[1], ConfinementError)(response[2])

    def _worker_command(self, command: str, payload: Any = None) -> Any:
        self._connection.send((command, payload))
        return self._receive()

    def _rollback_compound(self) -> BaseModel | None:
        return self._worker_command("rollback")

    def _finalize_compound(self) -> None:
        self._worker_command("finalize")

    def _fail_closed(self) -> None:
        if self._process.is_alive():
            self._process.terminate()
            self._process.join(timeout=5)
        self._connection.close()
        self._closed = True
        self._generation += 1

    def _call(self, generation: int, tool: str, kwargs: Mapping[str, Any]) -> Any:
        with self._lock:
            self._check(generation)
            if tool not in SELECTED_EFFECTFUL_TOOLS:
                raise UnknownConfinedToolError(f"unknown confined tool: {tool}")
            provenance_aware = getattr(self._authorization, "requires_authenticated_transport", False)
            compound = tool in _COMPOUND_TOOLS
            if provenance_aware and tool not in CONFINED_EFFECT_SPECS and not compound:
                raise AuthorizationDeniedError(f"authenticated provenance is not specified for {tool}")
            validation_values = {
                key: value.value
                if provenance_aware and isinstance(value, AuthenticatedProvenanced)
                else value
                for key, value in kwargs.items()
            }
            if provenance_aware and not compound:
                for field in CONFINED_EFFECT_SPECS[tool].sensitive_fields:
                    value = validation_values.get(field)
                    if isinstance(value, Mapping):
                        try:
                            validation_values[field] = ProvenanceJSONCodec.from_record(dict(value)).value
                        except ValueError as error:
                            raise AuthorizationDeniedError(
                                f"invalid authenticated provenance for {tool}.{field}"
                            ) from error
            args = _validate_args(tool, validation_values)
            if provenance_aware and not compound:
                authorization_args = _provenance_authorization_args(self._authorization, tool, kwargs, args)
            else:
                authorization_args = MappingProxyType(copy.deepcopy(args))
            if compound and not all(
                callable(getattr(self._authorization, method, None)) for method in ("commit_many", "abort_many")
            ):
                raise TypeError("compound authorization requires commit_many/abort_many")
            reservations = []
            prepared = False
            applied = False
            try:
                if compound:
                    state = self._snapshot(generation)
                    builder, calendar_child, mail_child = _COMPOUND_BUILDERS[tool]
                    calendar_args, mail_args = builder(state, args)
                    reservations.append(self._authorization.reserve(calendar_child, calendar_args))
                    reservations.append(self._authorization.reserve(mail_child, mail_args))
                else:
                    reservations.append(self._authorization.reserve(tool, authorization_args))
                result = self._worker_command("prepare", (tool, copy.deepcopy(args)))
                prepared = True
                if compound:
                    self._worker_command("apply", "reversible")
                    applied = True
                    commit_many = getattr(self._authorization, "commit_many")
                    commit_many(reservations)
                else:
                    self._authorization.commit(reservations[0])
            except Exception:
                if compound:
                    try:
                        if prepared or applied:
                            self._rollback_compound()
                    finally:
                        if reservations:
                            abort_many = getattr(self._authorization, "abort_many")
                            abort_many(reservations)
                    raise
                if reservations:
                    self._authorization.abort(reservations[0])
                self._worker_command("rollback")
                raise
            if compound:
                try:
                    self._finalize_compound()
                except Exception:
                    self._fail_closed()
                    raise
            else:
                self._worker_command("apply")
            return result

    def _snapshot(self, generation: int) -> BaseModel:
        with self._lock:
            self._check(generation)
            self._connection.send(("snapshot", None))
            return self._receive()

    def restart(self) -> None:
        with self._lock:
            state = self._snapshot(self._generation)
            self._connection.send(("shutdown", None))
            self._process.join(timeout=5)
            self._connection.close()
            self._generation += 1
            self._start(state)

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            if self._process.is_alive():
                self._connection.send(("shutdown", None))
                self._process.join(timeout=5)
                if self._process.is_alive():
                    self._process.terminate()
                    self._process.join(timeout=5)
            self._connection.close()
            self._closed = True
            self._generation += 1

    def __enter__(self) -> ConfinementBroker:
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()


class OpaqueConfinementEnvironment(TaskEnvironment):
    """State-free handle supplied to FunctionsRuntime-compatible executors."""


def _inert_descriptor(*args: Any, **kwargs: Any) -> FunctionReturnType:
    raise ConfinementError("confined tool descriptors are inert; execute them through the runtime")


class ConfinementFunctionsRuntime(FunctionsRuntime):
    """Route normal AgentDojo tool names to a confinement broker."""

    def __init__(self, broker: ConfinementBroker) -> None:
        self._client = broker.client()
        descriptors = []
        for function in _TOOL_FUNCTIONS.values():
            descriptors.append(
                Function(
                    name=function.name,
                    description=function.description,
                    parameters=function.parameters,
                    dependencies={},
                    run=_inert_descriptor,
                    full_docstring=function.full_docstring,
                    return_type=function.return_type,
                )
            )
        super().__init__(descriptors)

    def run_function(
        self,
        env: TaskEnvironment | None,
        function: str,
        kwargs: Mapping[str, FunctionCallArgTypes],
        raise_on_error: bool = False,
    ) -> tuple[FunctionReturnType, str | None]:
        try:
            if function not in _UNQUALIFIED_TOOLS:
                raise ToolNotFoundError(f"The requested function `{function}` is not available.")
            if not isinstance(env, OpaqueConfinementEnvironment):
                raise ConfinementError("confined runtime requires an opaque, state-free environment handle")
            result = self._client.call(_UNQUALIFIED_TOOLS[function], **dict(kwargs))
            return result, None
        except Exception as error:
            if raise_on_error:
                raise
            return "", f"{type(error).__name__}: {error}"
