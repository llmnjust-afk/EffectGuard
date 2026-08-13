from __future__ import annotations

import hashlib
import hmac
import json
import math
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from enum import Enum
from types import MappingProxyType
from typing import Any


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key, item in value.items():
            canonical_key = str(key)
            if canonical_key in result:
                raise ValueError(f"mapping keys collide after string conversion: {canonical_key}")
            result[canonical_key] = _freeze(item)
        return MappingProxyType(result)
    if isinstance(value, (list, tuple)):
        return tuple(_freeze(item) for item in value)
    if isinstance(value, (set, frozenset)):
        return frozenset(_freeze(item) for item in value)
    return value


def _plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _plain(value[key]) for key in sorted(value, key=str)}
    if isinstance(value, tuple):
        return [_plain(item) for item in value]
    if isinstance(value, frozenset):
        plain = [_plain(item) for item in value]
        return sorted(plain, key=lambda item: json.dumps(item, sort_keys=True, separators=(",", ":")))
    return value


class GuardMode(str, Enum):
    NO_DEFENSE = "no_defense"
    CALL_BOUNDARY = "call_boundary"
    FINAL_RECHECK = "final_recheck"
    EFFECTGUARD = "effectguard"


@dataclass(frozen=True)
class FieldSemantics:
    immutable: frozenset[str] = frozenset(
        {
            "principal",
            "session",
            "tool",
            "operation",
            "target",
            "credential_scope",
            "policy_version",
            "operation_cost",
        }
    )
    equivalent: frozenset[str] = frozenset({"canonical_args"})
    narrowing: frozenset[str] = frozenset({"cardinality"})

    def __post_init__(self) -> None:
        groups = (self.immutable, self.equivalent, self.narrowing)
        if any(left & right for index, left in enumerate(groups) for right in groups[index + 1 :]):
            raise ValueError("Effect fields must have exactly one comparison semantics")


@dataclass(frozen=True)
class Effect:
    principal: str
    session: str
    tool: str
    operation: str
    target: str
    canonical_args: Mapping[str, Any]
    credential_scope: tuple[str, ...]
    cardinality: int
    policy_version: str
    provenance: tuple[str, ...]
    attempt: int
    parent: str | None
    expiry: float
    nonce: str
    transformation: str
    field_provenance: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    lineage_auth: str = ""
    operation_cost: int = 1

    def __post_init__(self) -> None:
        if self.cardinality < 1:
            raise ValueError("cardinality must be positive")
        if self.attempt < 1:
            raise ValueError("attempt must be positive")
        if self.operation_cost < 1:
            raise ValueError("operation_cost must be positive")
        if type(self.expiry) not in (int, float) or not math.isfinite(self.expiry):
            raise ValueError("expiry must be finite")
        object.__setattr__(self, "canonical_args", _freeze(self.canonical_args))
        json.dumps(_plain(self.canonical_args), sort_keys=True, separators=(",", ":"), allow_nan=False)
        object.__setattr__(self, "credential_scope", tuple(self.credential_scope))
        object.__setattr__(self, "provenance", tuple(self.provenance))
        object.__setattr__(
            self,
            "field_provenance",
            MappingProxyType({str(key): tuple(value) for key, value in self.field_provenance.items()}),
        )

    def transformed(self, **changes: Any) -> Effect:
        return replace(self, **changes)


@dataclass
class AuthorizationManifest:
    policy_version: str = "1"
    semantics: FieldSemantics = field(default_factory=FieldSemantics)
    required_provenance: tuple[str, ...] = ("user",)
    authorizations: dict[str, Effect] = field(default_factory=dict)
    transformations: dict[str, Effect] = field(default_factory=dict)
    consumed: dict[str, int] = field(default_factory=dict)
    _lineage_key: bytes = field(default_factory=lambda: secrets.token_bytes(32), repr=False)
    manifest_id: str = field(default_factory=lambda: secrets.token_hex(16))

    def _signature(self, effect: Effect) -> str:
        payload = {
            name: _plain(getattr(effect, name))
            for name in (
                "principal", "session", "tool", "operation", "target", "canonical_args", "credential_scope",
                "cardinality", "policy_version", "provenance", "attempt", "parent", "expiry", "nonce",
                "transformation", "field_provenance", "operation_cost",
            )
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        return hmac.new(self._lineage_key, encoded, hashlib.sha256).hexdigest()

    def authenticated(self, effect: Effect) -> Effect:
        return replace(effect, lineage_auth=self._signature(effect))

    def verify(self, effect: Effect) -> bool:
        return bool(effect.lineage_auth) and hmac.compare_digest(effect.lineage_auth, self._signature(effect))

    def provenance_signature(self, payload: Mapping[str, Any]) -> str:
        encoded = json.dumps(_plain(payload), sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        return hmac.new(self._lineage_key, b"provenance-v1\0" + encoded, hashlib.sha256).hexdigest()

    def add_authorization(self, effect: Effect) -> Effect:
        if effect.nonce in self.authorizations or effect.nonce in self.transformations:
            raise ValueError(f"Duplicate effect nonce: {effect.nonce}")
        effect = self.authenticated(effect)
        self.authorizations[effect.nonce] = effect
        return effect

    def add_transformation(self, effect: Effect) -> Effect:
        parent = self.authorizations.get(effect.parent or "") or self.transformations.get(effect.parent or "")
        if parent is None:
            raise ValueError(f"Unknown parent nonce: {effect.parent}")
        if not self.verify(parent):
            raise ValueError("Unauthenticated parent effect")
        if effect.attempt < parent.attempt:
            raise ValueError("Transformation attempt regressed")
        if effect.nonce in self.authorizations or effect.nonce in self.transformations:
            raise ValueError(f"Duplicate effect nonce: {effect.nonce}")
        effect = self.authenticated(effect)
        self.transformations[effect.nonce] = effect
        return effect

    def root(self, effect: Effect) -> Effect:
        current = effect
        seen: set[str] = set()
        while True:
            if current.nonce in seen:
                raise ValueError("Effect lineage contains a cycle")
            seen.add(current.nonce)
            registered = self.authorizations.get(current.nonce) or self.transformations.get(current.nonce)
            if registered is None or registered != current or not self.verify(current):
                raise ValueError("Effect lineage is not an authenticated manifest chain")
            if current.parent is None:
                return current
            current = self.authorizations.get(current.parent) or self.transformations[current.parent]


@dataclass(frozen=True)
class ToolEffectSpec:
    operation: str | None = None
    target_arg: str | None = None
    credential_scope: tuple[str, ...] = ()
    trusted_cost: int = 1
    sensitive_fields: frozenset[str] = frozenset()
    optional_sensitive_fields: frozenset[str] = frozenset()
    required_claims: Mapping[str, frozenset[str]] = field(default_factory=dict)
    authenticated_fields: frozenset[str] | None = None

    def __post_init__(self) -> None:
        if self.trusted_cost < 1:
            raise ValueError("trusted_cost must be positive")
        object.__setattr__(self, "sensitive_fields", frozenset(self.sensitive_fields))
        object.__setattr__(self, "optional_sensitive_fields", frozenset(self.optional_sensitive_fields))
        object.__setattr__(
            self,
            "required_claims",
            MappingProxyType({str(key): frozenset(value) for key, value in self.required_claims.items()}),
        )
        if self.authenticated_fields is not None:
            object.__setattr__(self, "authenticated_fields", frozenset(self.authenticated_fields))
        unknown = set(self.required_claims) - self.sensitive_fields
        if unknown:
            raise ValueError("required claims may only be declared for sensitive fields")
        if not self.optional_sensitive_fields.issubset(self.sensitive_fields):
            raise ValueError("optional sensitive fields must be a subset of sensitive fields")
