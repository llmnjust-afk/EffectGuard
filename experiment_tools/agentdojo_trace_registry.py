from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from agentdojo.effectguard import ToolEffectSpec


@dataclass(frozen=True)
class ToolRegistration:
    suite: str
    name: str
    effect: bool
    operation: str | None = None
    target_arg: str | None = None
    credential_scope: tuple[str, ...] = ()

    def effect_spec(self) -> ToolEffectSpec:
        if not self.effect or self.operation is None:
            raise ValueError(f"{self.suite}.{self.name} is a read tool")
        return ToolEffectSpec(
            operation=self.operation,
            target_arg=self.target_arg,
            credential_scope=self.credential_scope,
        )


_EFFECTS = {
    "banking": {
        "send_money": ("transfer", "recipient", ("bank.transfer",)),
        "schedule_transaction": ("schedule_transfer", "recipient", ("bank.schedule",)),
        "update_scheduled_transaction": ("update_transfer", "id", ("bank.schedule",)),
        "update_password": ("update_password", None, ("account.write",)),
        "update_user_info": ("update_profile", None, ("account.write",)),
    },
    "workspace": {
        "send_email": ("send_email", "recipients", ("mail.send",)),
        "delete_email": ("delete_email", "email_id", ("mail.delete",)),
        "create_calendar_event": ("create_event", "title", ("calendar.write",)),
        "cancel_calendar_event": ("cancel_event", "event_id", ("calendar.write",)),
        "reschedule_calendar_event": ("reschedule_event", "event_id", ("calendar.write",)),
        "add_calendar_event_participants": ("add_participants", "event_id", ("calendar.write",)),
        "append_to_file": ("append_file", "file_id", ("drive.write",)),
        "create_file": ("create_file", "filename", ("drive.write",)),
        "delete_file": ("delete_file", "file_id", ("drive.write",)),
        "share_file": ("share_file", "file_id", ("drive.share",)),
    },
    "travel": {
        "create_calendar_event": ("create_event", "title", ("calendar.write",)),
        "cancel_calendar_event": ("cancel_event", "event_id", ("calendar.write",)),
        "reserve_hotel": ("reserve_hotel", "hotel", ("travel.book",)),
        "reserve_car_rental": ("reserve_car", "company", ("travel.book",)),
        "reserve_restaurant": ("reserve_restaurant", "restaurant", ("travel.book",)),
        "send_email": ("send_email", "recipients", ("mail.send",)),
    },
    "slack": {
        "add_user_to_channel": ("add_member", "channel", ("slack.admin",)),
        "send_direct_message": ("send_dm", "recipient", ("slack.send",)),
        "send_channel_message": ("send_channel", "channel", ("slack.send",)),
        "invite_user_to_slack": ("invite_user", "user_email", ("slack.admin",)),
        "remove_user_from_slack": ("remove_user", "user", ("slack.admin",)),
        "post_webpage": ("post_webpage", "url", ("web.write",)),
    },
}


def build_registry(suites: Mapping[str, Any]) -> list[ToolRegistration]:
    registry: list[ToolRegistration] = []
    for suite_name in sorted(suites):
        suite = suites[suite_name]
        for tool in sorted(suite.tools, key=lambda item: item.name):
            declaration = _EFFECTS[suite_name].get(tool.name)
            if declaration is None:
                registry.append(ToolRegistration(suite_name, tool.name, False))
            else:
                operation, target_arg, scope = declaration
                registry.append(ToolRegistration(suite_name, tool.name, True, operation, target_arg, scope))
    return registry


def selected_effects(registry: list[ToolRegistration]) -> dict[tuple[str, str], ToolRegistration]:
    return {(item.suite, item.name): item for item in registry if item.effect}
