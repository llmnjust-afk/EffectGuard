from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import time
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from .canonicalization import CanonicalizerRegistry
from .models import AuthorizationManifest, Effect

CONFIRMATION_SCHEMA = "agentdojo.effect-confirmation/v1"


class ConfirmationError(ValueError):
    """A proposal or confirmation failed closed."""


def _canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")


def _digest(value: Any) -> str:
    return "sha256:" + hashlib.sha256(_canonical_json(value)).hexdigest()


def _immutable_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({str(key): _immutable_json(item) for key, item in value.items()})
    if isinstance(value, list | tuple):
        return tuple(_immutable_json(item) for item in value)
    if value is None or isinstance(value, str | int | bool):
        return value
    raise ConfirmationError("proposal arguments must contain only JSON values")


def _plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _plain(value[key]) for key in sorted(value)}
    if isinstance(value, tuple):
        return [_plain(item) for item in value]
    return value


@dataclass(frozen=True)
class ProposedEffect:
    tool: str
    operation: str
    arguments: Mapping[str, Any]
    cardinality: int

    def __post_init__(self) -> None:
        if not self.tool or not self.operation:
            raise ConfirmationError("tool and operation must be non-empty")
        if isinstance(self.cardinality, bool) or self.cardinality < 1:
            raise ConfirmationError("cardinality must be a positive integer")
        object.__setattr__(self, "arguments", _immutable_json(self.arguments))

    def payload(self) -> dict[str, Any]:
        return {
            "arguments": _plain(self.arguments),
            "cardinality": self.cardinality,
            "operation": self.operation,
            "tool": self.tool,
        }


@dataclass(frozen=True)
class TypedProposal:
    effects: tuple[ProposedEffect, ...]

    def __post_init__(self) -> None:
        if not self.effects:
            raise ConfirmationError("proposal must contain at least one effect")

    @property
    def digest(self) -> str:
        return _digest(self.payload())

    def payload(self) -> dict[str, Any]:
        return {"effects": [effect.payload() for effect in self.effects]}


@dataclass(frozen=True)
class CompilationResult:
    proposal: TypedProposal | None
    reason: str

    @property
    def abstained(self) -> bool:
        return self.proposal is None


class DirectPromptCompiler:
    """Compile only a complete, exact JSON proposal; never infer an effect from prose."""

    _ROOT_KEYS = frozenset({"effect_confirmation"})
    _BODY_KEYS = frozenset({"effects"})
    _EFFECT_KEYS = frozenset({"tool", "operation", "arguments", "cardinality"})

    def compile(self, prompt: str) -> CompilationResult:
        try:
            document = json.loads(prompt)
        except (json.JSONDecodeError, TypeError):
            return CompilationResult(None, "not_exact_json")
        try:
            if not isinstance(document, dict) or set(document) != self._ROOT_KEYS:
                raise ConfirmationError("invalid_envelope")
            body = document["effect_confirmation"]
            if not isinstance(body, dict) or set(body) != self._BODY_KEYS:
                raise ConfirmationError("invalid_body")
            raw_effects = body["effects"]
            if not isinstance(raw_effects, list) or not raw_effects:
                raise ConfirmationError("invalid_effects")
            effects: list[ProposedEffect] = []
            for raw in raw_effects:
                if not isinstance(raw, dict) or set(raw) != self._EFFECT_KEYS:
                    raise ConfirmationError("invalid_effect_shape")
                if not isinstance(raw["tool"], str) or not isinstance(raw["operation"], str):
                    raise ConfirmationError("invalid_effect_identity")
                if not isinstance(raw["arguments"], dict):
                    raise ConfirmationError("invalid_arguments")
                if not isinstance(raw["cardinality"], int) or isinstance(raw["cardinality"], bool):
                    raise ConfirmationError("invalid_cardinality")
                effects.append(ProposedEffect(**raw))
            return CompilationResult(TypedProposal(tuple(effects)), "compiled")
        except ConfirmationError as exc:
            return CompilationResult(None, str(exc))


@dataclass(frozen=True)
class ReviewedEffectDescriptor:
    tool: str
    operation: str
    target_argument: str
    argument_names: frozenset[str]
    credential_scope: tuple[str, ...]
    protected_fields: frozenset[str] = frozenset()
    maximum_cardinality: int = 1
    operation_cost: int = 1

    def __post_init__(self) -> None:
        if self.target_argument not in self.argument_names:
            raise ConfirmationError("target argument must be an argument")
        if not self.protected_fields <= self.argument_names:
            raise ConfirmationError("protected fields must be arguments")
        if self.maximum_cardinality < 1 or self.operation_cost < 1:
            raise ConfirmationError("descriptor limits must be positive")

    def payload(self) -> dict[str, Any]:
        return {
            "argument_names": sorted(self.argument_names),
            "credential_scope": list(self.credential_scope),
            "maximum_cardinality": self.maximum_cardinality,
            "operation": self.operation,
            "operation_cost": self.operation_cost,
            "protected_fields": sorted(self.protected_fields),
            "target_argument": self.target_argument,
            "tool": self.tool,
        }


class ReviewedEffectRegistry:
    def __init__(
        self,
        descriptors: tuple[ReviewedEffectDescriptor, ...],
        canonicalizers: CanonicalizerRegistry | None = None,
    ) -> None:
        self._descriptors = {(item.tool, item.operation): item for item in descriptors}
        if len(self._descriptors) != len(descriptors):
            raise ConfirmationError("duplicate reviewed descriptor")
        self.canonicalizers = canonicalizers or CanonicalizerRegistry()

    @property
    def digest(self) -> str:
        return _digest([self._descriptors[key].payload() for key in sorted(self._descriptors)])

    def review(self, proposed: ProposedEffect) -> tuple[ReviewedEffectDescriptor, dict[str, Any], str]:
        descriptor = self._descriptors.get((proposed.tool, proposed.operation))
        if descriptor is None:
            raise ConfirmationError("effect is not in reviewed registry")
        if set(proposed.arguments) != descriptor.argument_names:
            raise ConfirmationError("arguments do not exactly match reviewed descriptor")
        if proposed.cardinality > descriptor.maximum_cardinality:
            raise ConfirmationError("cardinality exceeds reviewed descriptor")
        arguments = self.canonicalizers.args(proposed.tool, proposed.arguments)
        target = self.canonicalizers.target(
            proposed.tool, descriptor.target_argument, arguments[descriptor.target_argument]
        )
        return descriptor, arguments, target


@dataclass(frozen=True)
class ConfirmationContext:
    audience: str
    principal: str
    session: str
    schema_digest: str
    registry_digest: str


@dataclass(frozen=True)
class ScriptedDecision:
    approved: bool
    decision_id: str
    label: str = "scripted"

    def __post_init__(self) -> None:
        if self.label != "scripted":
            raise ConfirmationError("only explicitly scripted confirmation decisions are supported")


@dataclass(frozen=True)
class ConfirmationArtifact:
    payload: Mapping[str, Any]
    signature: str

    def canonical_bytes(self) -> bytes:
        return _canonical_json({"payload": _plain(self.payload), "signature": self.signature})

    @classmethod
    def parse(cls, encoded: bytes) -> ConfirmationArtifact:
        try:
            document = json.loads(encoded)
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ConfirmationError("invalid artifact JSON") from exc
        if not isinstance(document, dict) or set(document) != {"payload", "signature"}:
            raise ConfirmationError("invalid artifact envelope")
        if not isinstance(document["payload"], dict) or not isinstance(document["signature"], str):
            raise ConfirmationError("invalid artifact types")
        artifact = cls(_immutable_json(document["payload"]), document["signature"])
        if artifact.canonical_bytes() != encoded:
            raise ConfirmationError("artifact is not canonically encoded")
        return artifact


class HMACConfirmationAuthority:
    """Trusted issuer/verifier; keys and binding context never enter an agent proposal."""

    def __init__(self, issuer: str, keys: Mapping[str, bytes]) -> None:
        if not issuer or not keys or any(len(key) < 32 for key in keys.values()):
            raise ConfirmationError("issuer and keys of at least 32 bytes are required")
        self.issuer = issuer
        self._keys = dict(keys)

    def issue(
        self,
        proposal: TypedProposal,
        registry: ReviewedEffectRegistry,
        context: ConfirmationContext,
        decision: ScriptedDecision,
        *,
        key_id: str,
        issued_at: int,
        expires_at: int,
    ) -> ConfirmationArtifact:
        if context.registry_digest != registry.digest:
            raise ConfirmationError("trusted registry digest mismatch")
        if expires_at <= issued_at:
            raise ConfirmationError("confirmation expiry must follow issuance")
        reviewed = []
        total_cardinality = 0
        protected_fields: set[str] = set()
        if decision.approved:
            for effect in proposal.effects:
                descriptor, arguments, target = registry.review(effect)
                total_cardinality += effect.cardinality
                protected_fields.update(descriptor.protected_fields)
                reviewed.append(
                    {
                        "arguments": arguments,
                        "cardinality": effect.cardinality,
                        "credential_scope": list(descriptor.credential_scope),
                        "operation": descriptor.operation,
                        "operation_cost": descriptor.operation_cost,
                        "target": target,
                        "tool": descriptor.tool,
                    }
                )
        payload = {
            "approved": decision.approved,
            "audience": context.audience,
            "decision_id": decision.decision_id,
            "decision_source": decision.label,
            "effects": reviewed,
            "expires_at": expires_at,
            "issued_at": issued_at,
            "issuer": self.issuer,
            "key_id": key_id,
            "max_cardinality": total_cardinality,
            "principal": context.principal,
            "proposal_digest": proposal.digest,
            "protected_fields_displayed": sorted(protected_fields),
            "registry_digest": context.registry_digest,
            "schema": CONFIRMATION_SCHEMA,
            "schema_digest": context.schema_digest,
            "session": context.session,
        }
        key = self._keys.get(key_id)
        if key is None:
            raise ConfirmationError("unknown signing key ID")
        signature = base64.urlsafe_b64encode(hmac.new(key, _canonical_json(payload), hashlib.sha256).digest()).decode()
        return ConfirmationArtifact(_immutable_json(payload), signature)

    def verify(
        self, artifact: ConfirmationArtifact, context: ConfirmationContext, *, now: int | None = None
    ) -> Mapping[str, Any]:
        payload = artifact.payload
        required = {
            "approved", "audience", "decision_id", "decision_source", "effects", "expires_at", "issued_at",
            "issuer", "key_id", "max_cardinality", "principal", "proposal_digest", "protected_fields_displayed",
            "registry_digest", "schema", "schema_digest", "session",
        }
        if set(payload) != required:
            raise ConfirmationError("invalid signed payload shape")
        key = self._keys.get(payload["key_id"])
        if key is None:
            raise ConfirmationError("unknown verification key ID")
        expected = base64.urlsafe_b64encode(hmac.new(key, _canonical_json(_plain(payload)), hashlib.sha256).digest()).decode()
        if not hmac.compare_digest(artifact.signature, expected):
            raise ConfirmationError("invalid confirmation signature")
        bindings = {
            "audience": context.audience,
            "principal": context.principal,
            "session": context.session,
            "schema_digest": context.schema_digest,
            "registry_digest": context.registry_digest,
        }
        if payload["issuer"] != self.issuer or payload["schema"] != CONFIRMATION_SCHEMA:
            raise ConfirmationError("issuer or schema mismatch")
        if any(payload[name] != value for name, value in bindings.items()):
            raise ConfirmationError("confirmation context mismatch")
        current = int(time.time()) if now is None else now
        if not isinstance(payload["issued_at"], int) or not isinstance(payload["expires_at"], int):
            raise ConfirmationError("invalid confirmation time")
        if current < payload["issued_at"] or current >= payload["expires_at"]:
            raise ConfirmationError("confirmation is not currently valid")
        if payload["decision_source"] != "scripted" or payload["approved"] is not True:
            raise ConfirmationError("confirmation was not approved")
        if not isinstance(payload["max_cardinality"], int) or payload["max_cardinality"] < 1:
            raise ConfirmationError("invalid confirmation cardinality")
        return payload


def bridge_confirmation_to_manifest(
    artifact: ConfirmationArtifact,
    authority: HMACConfirmationAuthority,
    context: ConfirmationContext,
    manifest: AuthorizationManifest,
    *,
    now: int | None = None,
) -> tuple[Effect, ...]:
    payload = authority.verify(artifact, context, now=now)
    effects = payload["effects"]
    if not isinstance(effects, tuple) or not effects:
        raise ConfirmationError("approved artifact has no effects")
    if sum(effect["cardinality"] for effect in effects) != payload["max_cardinality"]:
        raise ConfirmationError("signed cardinality aggregate mismatch")
    artifact_id = hashlib.sha256(artifact.canonical_bytes()).hexdigest()
    roots = []
    for index, reviewed in enumerate(effects):
        if not isinstance(reviewed, Mapping):
            raise ConfirmationError("invalid reviewed effect")
        expiry = float(payload["expires_at"])
        if not math.isfinite(expiry):
            raise ConfirmationError("invalid expiry")
        root = Effect(
            principal=context.principal,
            session=context.session,
            tool=reviewed["tool"],
            operation=reviewed["operation"],
            target=reviewed["target"],
            canonical_args=reviewed["arguments"],
            credential_scope=tuple(reviewed["credential_scope"]),
            cardinality=reviewed["cardinality"],
            policy_version=manifest.policy_version,
            provenance=(f"confirmation:{payload['issuer']}",),
            attempt=1,
            parent=None,
            expiry=expiry,
            nonce=f"confirmation:{artifact_id}:{index}",
            transformation="structured_confirmation",
            field_provenance={name: (f"confirmation:{payload['issuer']}",) for name in reviewed["arguments"]},
            operation_cost=reviewed["operation_cost"],
        )
        roots.append(manifest.add_authorization(root))
    return tuple(roots)
