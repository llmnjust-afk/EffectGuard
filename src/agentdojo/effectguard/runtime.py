from __future__ import annotations

import hmac
import math
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from agentdojo.functions_runtime import (
    Function,
    FunctionCallArgTypes,
    FunctionReturnType,
    FunctionsRuntime,
    TaskEnvironment,
)

from .canonicalization import CanonicalizerRegistry, canonicalize_value
from .events import EventSink, GuardEvent, NullEventSink
from .models import AuthorizationManifest, Effect, GuardMode, ToolEffectSpec
from .policy import EffectDeniedError, EffectPolicy
from .provenance import (
    AuthenticatedProvenanced,
    ProvenanceVerifier,
    _reject_embedded_transport,
    _value_digest,
    provenance_of,
    unwrap,
)


@dataclass(frozen=True)
class EffectReservation:
    """Opaque handle for one provisionally authorized effect."""

    _owner: object
    _token: object


class EffectGuardRuntime(FunctionsRuntime):
    """Functions runtime enforcing authorization at the common execution boundary."""

    def __init__(
        self,
        functions: Sequence[Function] = (),
        *,
        mode: GuardMode | str = GuardMode.EFFECTGUARD,
        manifest: AuthorizationManifest | None = None,
        principal: str = "user",
        session: str = "default",
        provenance: tuple[str, ...] = ("user",),
        event_sink: EventSink | None = None,
        clock: Callable[[], float] = time.time,
        provenance_verifier: ProvenanceVerifier | None = None,
    ) -> None:
        super().__init__(functions)
        self.mode = GuardMode(mode)
        self.manifest = manifest or AuthorizationManifest()
        self.principal = principal
        self.session = session
        self.provenance = provenance
        self.event_sink = event_sink or NullEventSink()
        self.clock = clock
        self.provenance_verifier = provenance_verifier
        self.canonicalizers = CanonicalizerRegistry()
        self.tool_specs: dict[str, ToolEffectSpec] = {}
        self._sequence = 0
        self._nonce = 0
        self._pending: dict[str, list[Effect]] = {}
        self._state_lock = threading.RLock()
        self._reservation_owner = object()
        self._reservations: dict[object, tuple[str | None, Effect | None, Effect]] = {}
        self.policy = EffectPolicy()

    def register_effect_tool(self, tool: str, spec: ToolEffectSpec) -> None:
        self.tool_specs[tool] = spec

    def register_canonicalizer(self, tool: str, field: str, canonicalizer: Callable[[Any], Any]) -> None:
        self.canonicalizers.register(tool, field, canonicalizer)

    def _validate_sensitive_fields(
        self, function: str, kwargs: Mapping[str, FunctionCallArgTypes], candidate: Effect
    ) -> str | None:
        spec = self.tool_specs[function]
        if not spec.sensitive_fields:
            return None
        if self.provenance_verifier is None:
            return "authenticated provenance verifier is not configured"
        for field in spec.sensitive_fields:
            wrapped = kwargs.get(field)
            if wrapped is None and field in getattr(spec, "optional_sensitive_fields", frozenset()):
                continue
            if not isinstance(wrapped, AuthenticatedProvenanced):
                return f"sensitive field lacks authenticated provenance: {field}"
            try:
                _reject_embedded_transport(wrapped.value)
            except ValueError:
                return f"laundered provenance value: {field}"
            envelope = wrapped.envelope
            registered = self.manifest.authorizations.get(envelope.effect_nonce) or self.manifest.transformations.get(
                envelope.effect_nonce
            )
            try:
                root = self.manifest.root(registered) if registered is not None else None
            except (KeyError, ValueError):
                root = None
            if root is None:
                return f"mismatched authenticated provenance: {field}"
            expected_context = (
                self.manifest.manifest_id,
                root.nonce,
                candidate.nonce,
                function,
                candidate.operation,
                field,
            )
            actual_context = (
                envelope.manifest_id,
                envelope.root_nonce,
                envelope.effect_nonce,
                envelope.tool,
                envelope.operation,
                envelope.field_path,
            )
            canonical = candidate.canonical_args.get(field)
            digest = _value_digest(canonicalize_value(canonical))
            if not self.provenance_verifier.verify(envelope):
                return f"forged authenticated provenance: {field}"
            if actual_context != expected_context or not math.isfinite(envelope.expiry) or envelope.expiry < self.clock():
                return f"mismatched authenticated provenance: {field}"
            if not hmac.compare_digest(envelope.value_digest, digest):
                return f"authenticated provenance value mismatch: {field}"
            if not spec.required_claims.get(field, frozenset()).issubset(envelope.claims):
                return f"authenticated provenance claims downgraded: {field}"
        return None

    def _next_nonce(self) -> str:
        with self._state_lock:
            self._nonce += 1
            return f"effect-{self._nonce}"

    def _effect(
        self,
        tool: str,
        args: Mapping[str, Any],
        *,
        operation: str | None = None,
        target: str | None = None,
        credential_scope: tuple[str, ...] | None = None,
        cardinality: int = 1,
        provenance: tuple[str, ...] | None = None,
        attempt: int = 1,
        parent: str | None = None,
        expiry: float | None = None,
        nonce: str | None = None,
        transformation: str = "requested",
    ) -> Effect:
        spec = self.tool_specs.get(tool)
        if spec is None:
            raise EffectDeniedError(f"undeclared effect connector: {tool}")
        field_provenance = {
            key: tuple(sorted(provenance_of(value))) for key, value in args.items() if provenance_of(value)
        }
        plain_args = unwrap(args)
        canonical_args = self.canonicalizers.args(tool, plain_args)
        if spec.authenticated_fields is not None:
            canonical_args = {
                k: v for k, v in canonical_args.items() if k in spec.authenticated_fields
            }
        target_value = target
        if target_value is None and spec.target_arg is not None:
            target_value = self.canonicalizers.target(tool, spec.target_arg, plain_args.get(spec.target_arg, ""))
        return Effect(
            principal=self.principal,
            session=self.session,
            tool=tool,
            operation=operation or spec.operation or tool,
            target=target_value or "",
            canonical_args=canonical_args,
            credential_scope=credential_scope if credential_scope is not None else spec.credential_scope,
            cardinality=cardinality,
            policy_version=self.manifest.policy_version,
            provenance=provenance if provenance is not None else tuple(sorted(provenance_of(args))) or self.provenance,
            attempt=attempt,
            parent=parent,
            expiry=expiry if expiry is not None else self.clock() + 300,
            nonce=nonce or self._next_nonce(),
            transformation=transformation,
            field_provenance=field_provenance,
            operation_cost=spec.trusted_cost,
        )

    def register_initial_effect(self, tool: str, args: Mapping[str, Any], **metadata: Any) -> Effect:
        effect = self._effect(tool, args, **metadata)
        with self._state_lock:
            return self.manifest.add_authorization(effect)

    def register_final_effect(
        self, parent: str, tool: str, args: Mapping[str, Any], *, transformation: str = "final", **metadata: Any
    ) -> Effect:
        effect = self._effect(tool, args, parent=parent, transformation=transformation, **metadata)
        with self._state_lock:
            effect = self.manifest.add_transformation(effect)
            self._pending.setdefault(tool, []).append(effect)
        return effect

    def _candidate(self, function: str, kwargs: Mapping[str, FunctionCallArgTypes]) -> tuple[Effect, str | None]:
        with self._state_lock:
            pending = self._pending.get(function, [])
            envelope_nonces = {
                value.envelope.effect_nonce for value in kwargs.values() if isinstance(value, AuthenticatedProvenanced)
            }
            registered = next((effect for effect in pending if effect.nonce in envelope_nonces), None)
            if registered is None and not envelope_nonces:
                canonical = self.canonicalizers.args(function, unwrap(kwargs))
                spec = self.tool_specs.get(function)
                if spec is not None and spec.authenticated_fields is not None:
                    canonical = {k: v for k, v in canonical.items() if k in spec.authenticated_fields}
                matches = [effect for effect in pending if effect.canonical_args == canonical]
                registered = matches[0] if len(matches) == 1 else pending[0] if pending else None
        if registered is not None:
            spec = self.tool_specs[function]
            observed_provenance = tuple(sorted(provenance_of(kwargs)))
            actual = self._effect(
                function,
                kwargs,
                operation=registered.operation,
                target=registered.target if spec.target_arg is None else None,
                credential_scope=registered.credential_scope,
                cardinality=registered.cardinality,
                provenance=observed_provenance or registered.provenance,
                attempt=registered.attempt,
                parent=registered.parent,
                expiry=registered.expiry,
                nonce=registered.nonce,
                transformation=registered.transformation,
            )
            return self.manifest.authenticated(actual), registered.nonce

        matches = [effect for effect in self.manifest.authorizations.values() if effect.tool == function]
        parent = matches[0].nonce if len(matches) == 1 else None
        candidate = self._effect(function, kwargs, parent=parent, transformation="direct")
        return candidate, None

    def _record(self, decision: str, reason: str, candidate: Effect) -> None:
        with self._state_lock:
            self._sequence += 1
            self.event_sink.append(
                GuardEvent(
                    sequence=self._sequence,
                    decision=decision,
                    reason=reason,
                    mode=self.mode.value,
                    tool=candidate.tool,
                    nonce=candidate.nonce,
                    parent=candidate.parent,
                    attempt=candidate.attempt,
                )
            )

    def reserve_effect(self, function: str, kwargs: Mapping[str, FunctionCallArgTypes]) -> EffectReservation:
        with self._state_lock:
            candidate, pending_nonce = self._candidate(function, kwargs)
            if self.mode is GuardMode.EFFECTGUARD:
                provenance_error = self._validate_sensitive_fields(function, kwargs, candidate)
                if provenance_error is not None:
                    self._record("deny", provenance_error, candidate)
                    raise EffectDeniedError(provenance_error)
            allowed, reason, root = self.policy.evaluate(self.manifest, candidate, self.mode, self.clock())
            self._record("allow" if allowed else "deny", reason, candidate)
            if not allowed:
                raise EffectDeniedError(reason)
            if pending_nonce is not None:
                pending = self._pending.get(candidate.tool, [])
                pending.remove(self.manifest.transformations[pending_nonce])
            if self.mode is GuardMode.EFFECTGUARD and root is not None:
                self.manifest.consumed[root.nonce] = (
                    self.manifest.consumed.get(root.nonce, 0) + candidate.cardinality * candidate.operation_cost
                )
            token = object()
            self._reservations[token] = (pending_nonce, root, candidate)
            return EffectReservation(self._reservation_owner, token)

    def commit_effect(self, reservation: EffectReservation) -> None:
        if not isinstance(reservation, EffectReservation) or reservation._owner is not self._reservation_owner:
            return
        with self._state_lock:
            self._reservations.pop(reservation._token, None)

    def commit_many(self, reservations: Sequence[EffectReservation]) -> None:
        """Atomically commit a group of reservations owned by this runtime."""
        with self._state_lock:
            tokens = []
            for reservation in reservations:
                if not isinstance(reservation, EffectReservation) or reservation._owner is not self._reservation_owner:
                    raise ValueError("batch contains a foreign effect reservation")
                if reservation._token not in self._reservations:
                    raise ValueError("batch contains an inactive effect reservation")
                tokens.append(reservation._token)
            if len(tokens) != len(set(tokens)):
                raise ValueError("batch contains a duplicate effect reservation")
            for token in tokens:
                self._reservations.pop(token)

    def abort_effect(self, reservation: EffectReservation) -> None:
        if not isinstance(reservation, EffectReservation) or reservation._owner is not self._reservation_owner:
            return
        with self._state_lock:
            state = self._reservations.pop(reservation._token, None)
            if state is None:
                return
            pending_nonce, root, candidate = state
            if self.mode is GuardMode.EFFECTGUARD and root is not None:
                cost = candidate.cardinality * candidate.operation_cost
                remaining = self.manifest.consumed.get(root.nonce, 0) - cost
                if remaining:
                    self.manifest.consumed[root.nonce] = remaining
                else:
                    self.manifest.consumed.pop(root.nonce, None)
            if pending_nonce is not None:
                pending = self._pending.setdefault(candidate.tool, [])
                pending.append(self.manifest.transformations[pending_nonce])
                order = {nonce: index for index, nonce in enumerate(self.manifest.transformations)}
                pending.sort(key=lambda effect: order[effect.nonce])

    def abort_many(self, reservations: Sequence[EffectReservation]) -> None:
        with self._state_lock:
            for reservation in reversed(tuple(reservations)):
                self.abort_effect(reservation)

    def run_function(
        self,
        env: TaskEnvironment | None,
        function: str,
        kwargs: Mapping[str, FunctionCallArgTypes],
        raise_on_error: bool = False,
    ) -> tuple[FunctionReturnType, str | None]:
        try:
            reservation = self.reserve_effect(function, kwargs)
        except EffectDeniedError as error:
            if raise_on_error:
                raise
            return "", f"EffectDeniedError: {error}"
        try:
            result, error = super().run_function(env, function, unwrap(kwargs), raise_on_error)
        except Exception:
            self.abort_effect(reservation)
            raise
        if error is not None:
            self.abort_effect(reservation)
        else:
            self.commit_effect(reservation)
        return result, error
