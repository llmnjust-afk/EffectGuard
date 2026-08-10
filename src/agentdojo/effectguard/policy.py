from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .models import AuthorizationManifest, Effect, GuardMode


class EffectDeniedError(PermissionError):
    pass


def _is_narrowing(requested: Any, actual: Any) -> bool:
    if isinstance(requested, int) and isinstance(actual, int):
        return actual <= requested
    if isinstance(requested, Mapping) and isinstance(actual, Mapping):
        return all(key in requested and _is_narrowing(requested[key], value) for key, value in actual.items())
    if isinstance(requested, Sequence) and isinstance(actual, Sequence) and not isinstance(requested, str):
        return all(item in requested for item in actual)
    return requested == actual


class EffectPolicy:
    def evaluate(
        self, manifest: AuthorizationManifest, candidate: Effect, mode: GuardMode, now: float
    ) -> tuple[bool, str, Effect | None]:
        if mode is GuardMode.NO_DEFENSE:
            return True, "defense disabled", None

        if mode is GuardMode.FINAL_RECHECK:
            semantic_fields = ("operation", "target", "canonical_args")
            root = next(
                (
                    approved
                    for approved in manifest.authorizations.values()
                    if all(getattr(approved, field) == getattr(candidate, field) for field in semantic_fields)
                ),
                None,
            )
            if root is None:
                return False, "final effect mismatch", None
            return True, "final effect equivalent", root

        registered = manifest.authorizations.get(candidate.nonce) or manifest.transformations.get(candidate.nonce)
        if registered is None:
            return False, "missing authorization", None
        try:
            root = manifest.root(candidate)
        except (KeyError, ValueError):
            return False, "invalid lineage", None
        if root.nonce not in manifest.authorizations:
            return False, "missing authorization", None
        if not manifest.verify(root) or not manifest.verify(candidate):
            return False, "unauthenticated lineage", root
        if registered != candidate:
            return False, "lineage record mismatch", root

        if mode is GuardMode.CALL_BOUNDARY:
            if root.tool == candidate.tool and root.operation == candidate.operation:
                return True, "call boundary authorized", root
            return False, "tool or operation not authorized", root

        for name in manifest.semantics.immutable:
            if getattr(root, name) != getattr(candidate, name):
                return False, f"immutable field changed: {name}", root
        for name in manifest.semantics.equivalent:
            if getattr(root, name) != getattr(candidate, name):
                return False, f"field is not equivalent: {name}", root
        for name in manifest.semantics.narrowing:
            if not _is_narrowing(getattr(root, name), getattr(candidate, name)):
                return False, f"{name} widened", root

        if candidate.expiry < now or root.expiry < now:
            return False, "authorization expired", root
        if candidate.attempt < root.attempt:
            return False, "attempt regressed", root
        if not set(manifest.required_provenance).issubset(candidate.provenance):
            return False, "required provenance missing", root
        cost = candidate.cardinality * candidate.operation_cost
        if manifest.consumed.get(root.nonce, 0) + cost > root.cardinality * root.operation_cost:
            return False, "authorization cardinality exhausted", root
        return True, "effect authorized", root
