from __future__ import annotations

import hashlib
import hmac
import json
import math
import secrets
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any, Generic, TypeVar

from .models import AuthorizationManifest

T = TypeVar("T")
PROVENANCE_SCHEMA_VERSION = 2
_CODEC_TAG = "effectguard.authenticated-provenance"


def _canonical_json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _digest_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key in sorted(value, key=str):
            canonical_key = str(key)
            if canonical_key in result:
                raise ValueError(f"mapping keys collide after string conversion: {canonical_key}")
            result[canonical_key] = _digest_value(value[key])
        return result
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [_digest_value(item) for item in value]
    return value


def _value_digest(value: Any) -> str:
    return hashlib.sha256(_canonical_json(_digest_value(value))).hexdigest()


def _reject_embedded_transport(value: Any) -> None:
    if isinstance(value, (AuthenticatedProvenanced, Provenanced)):
        raise ValueError("authenticated values may not contain provenance wrappers")
    if isinstance(value, Mapping):
        if value.get("__type__") == _CODEC_TAG:
            raise ValueError("authenticated values may not contain tagged codec records")
        for item in value.values():
            _reject_embedded_transport(item)
    elif isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        for item in value:
            _reject_embedded_transport(item)


@dataclass(frozen=True)
class Provenanced(Generic[T]):
    value: T
    sources: frozenset[str]

    def __post_init__(self) -> None:
        if not self.sources:
            raise ValueError("provenance sources must not be empty")


@dataclass(frozen=True)
class ProvenanceEnvelope:
    schema_version: int
    issuer: str
    key_id: str
    manifest_id: str
    root_nonce: str
    effect_nonce: str
    tool: str
    operation: str
    field_path: str
    value_digest: str
    claims: frozenset[str]
    expiry: float
    signature: str

    def __post_init__(self) -> None:
        if type(self.schema_version) is not int or self.schema_version != PROVENANCE_SCHEMA_VERSION:
            raise ValueError("unsupported provenance schema version")
        string_fields = (
            self.issuer,
            self.key_id,
            self.manifest_id,
            self.root_nonce,
            self.effect_nonce,
            self.tool,
            self.operation,
            self.field_path,
        )
        if any(type(item) is not str or not item for item in string_fields):
            raise ValueError("provenance context fields must be non-empty strings")
        if type(self.expiry) not in (int, float) or not math.isfinite(self.expiry):
            raise ValueError("provenance expiry must be finite")
        if not isinstance(self.claims, (set, frozenset)) or any(
            type(claim) is not str or not claim for claim in self.claims
        ):
            raise ValueError("provenance claims must be a set of non-empty strings")
        if type(self.value_digest) is not str or len(self.value_digest) != 64 or any(
            char not in "0123456789abcdef" for char in self.value_digest
        ):
            raise ValueError("invalid provenance value digest")
        if type(self.signature) is not str or len(self.signature) != 64 or any(
            char not in "0123456789abcdef" for char in self.signature
        ):
            raise ValueError("invalid provenance signature")
        object.__setattr__(self, "claims", frozenset(self.claims))

    def signed_payload(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "issuer": self.issuer,
            "key_id": self.key_id,
            "manifest_id": self.manifest_id,
            "root_nonce": self.root_nonce,
            "effect_nonce": self.effect_nonce,
            "tool": self.tool,
            "operation": self.operation,
            "field_path": self.field_path,
            "value_digest": self.value_digest,
            "claims": sorted(self.claims),
            "expiry": self.expiry,
        }


@dataclass(frozen=True)
class ProvenanceVerifier:
    schema_version: int
    issuer: str
    key_id: str
    _verify_signature: Callable[[Mapping[str, Any], str], bool]

    def verify(self, envelope: ProvenanceEnvelope) -> bool:
        if (
            envelope.schema_version != self.schema_version
            or envelope.issuer != self.issuer
            or envelope.key_id != self.key_id
        ):
            return False
        return self._verify_signature(envelope.signed_payload(), envelope.signature)


class ProvenanceAuthority:
    """Trusted provenance issuer; execution runtimes receive only its verifier."""

    def __init__(
        self,
        manifest: AuthorizationManifest,
        *,
        issuer: str,
        key_id: str,
        claims: Sequence[str],
        clock: Callable[[], float] = time.time,
        signing_key: bytes | None = None,
        max_ttl: float = 300.0,
    ) -> None:
        if not issuer or not key_id:
            raise ValueError("issuer and key_id must not be empty")
        fixed_claims = frozenset(claims)
        if not fixed_claims or any(type(claim) is not str or not claim for claim in fixed_claims):
            raise ValueError("authority claims must be non-empty strings")
        if not math.isfinite(max_ttl) or max_ttl <= 0:
            raise ValueError("max_ttl must be finite and positive")
        self._manifest = manifest
        self._issuer = issuer
        self._key_id = key_id
        self._claims = fixed_claims
        self._clock = clock
        self._signing_key = signing_key or secrets.token_bytes(32)
        self._max_ttl = max_ttl

    def _signature(self, payload: Mapping[str, Any]) -> str:
        return hmac.new(self._signing_key, b"effectguard-provenance-v2\0" + _canonical_json(payload), hashlib.sha256).hexdigest()

    def verifier(self) -> ProvenanceVerifier:
        def verify_signature(payload: Mapping[str, Any], signature: str) -> bool:
            return hmac.compare_digest(signature, self._signature(payload))

        return ProvenanceVerifier(PROVENANCE_SCHEMA_VERSION, self._issuer, self._key_id, verify_signature)

    def issue(
        self,
        value: T,
        *,
        effect_nonce: str,
        field_path: str,
        canonicalize: Callable[[Any], Any] | None = None,
        ttl: float = 300.0,
    ) -> AuthenticatedProvenanced[T]:
        effect = self._manifest.authorizations.get(effect_nonce) or self._manifest.transformations.get(effect_nonce)
        if effect is None:
            raise ValueError("cannot attest outside an existing manifest effect")
        root = self._manifest.root(effect)
        if not field_path or field_path.startswith("$.") or "." in field_path or "[" in field_path:
            raise ValueError("field_path must be a top-level canonical field")
        if field_path not in effect.canonical_args:
            raise ValueError("field_path is absent from the authenticated effect")
        if type(ttl) not in (int, float) or not math.isfinite(ttl) or ttl <= 0 or ttl > self._max_ttl:
            raise ValueError("provenance ttl must be finite, positive, and within authority policy")
        _reject_embedded_transport(value)
        plain_value = unwrap(value)
        canonical = canonicalize(plain_value) if canonicalize is not None else plain_value
        if _digest_value(canonical) != _digest_value(effect.canonical_args[field_path]):
            raise ValueError("value does not match the authenticated effect field")
        payload = {
            "schema_version": PROVENANCE_SCHEMA_VERSION,
            "issuer": self._issuer,
            "key_id": self._key_id,
            "manifest_id": self._manifest.manifest_id,
            "root_nonce": root.nonce,
            "effect_nonce": effect.nonce,
            "tool": effect.tool,
            "operation": effect.operation,
            "field_path": field_path,
            "value_digest": _value_digest(canonical),
            "claims": self._claims,
            "expiry": self._clock() + ttl,
        }
        signing_payload = dict(payload)
        signing_payload["claims"] = sorted(self._claims)
        envelope = ProvenanceEnvelope(**payload, signature=self._signature(signing_payload))
        return AuthenticatedProvenanced(plain_value, envelope)


@dataclass(frozen=True)
class AuthenticatedProvenanced(Generic[T]):
    value: T
    envelope: ProvenanceEnvelope


class ProvenanceJSONCodec:
    """Explicit, non-magical JSON transport for authenticated values."""

    @staticmethod
    def dumps(value: AuthenticatedProvenanced[Any]) -> str:
        return json.dumps(ProvenanceJSONCodec.to_record(value), sort_keys=True, separators=(",", ":"), allow_nan=False)

    @staticmethod
    def to_record(value: AuthenticatedProvenanced[Any]) -> dict[str, Any]:
        if not isinstance(value, AuthenticatedProvenanced):
            raise TypeError("authenticated provenance value required")
        _reject_embedded_transport(value.value)
        envelope = asdict(value.envelope)
        envelope["claims"] = sorted(value.envelope.claims)
        return {
            "__type__": _CODEC_TAG,
            "version": PROVENANCE_SCHEMA_VERSION,
            "value": value.value,
            "envelope": envelope,
        }

    @staticmethod
    def loads(payload: str) -> AuthenticatedProvenanced[Any]:
        def reject_constant(value: str) -> None:
            raise ValueError(f"non-finite JSON number: {value}")

        def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
            result: dict[str, Any] = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError(f"duplicate JSON member: {key}")
                result[key] = value
            return result

        try:
            record = json.loads(payload, parse_constant=reject_constant, object_pairs_hook=unique_object)
        except (json.JSONDecodeError, TypeError) as error:
            raise ValueError("malformed authenticated provenance JSON") from error
        return ProvenanceJSONCodec.from_record(record)

    @staticmethod
    def from_record(record: Any) -> AuthenticatedProvenanced[Any]:
        if not isinstance(record, Mapping) or record.get("__type__") != _CODEC_TAG:
            raise ValueError("unsupported authenticated provenance JSON")
        if type(record.get("version")) is not int or record.get("version") != PROVENANCE_SCHEMA_VERSION:
            raise ValueError("unsupported authenticated provenance JSON")
        if set(record) != {"__type__", "version", "value", "envelope"} or not isinstance(record["envelope"], dict):
            raise ValueError("malformed authenticated provenance JSON")
        value = record["value"]
        _reject_embedded_transport(value)
        try:
            value = json.loads(json.dumps(value, allow_nan=False))
        except (TypeError, ValueError) as error:
            raise ValueError("authenticated provenance record is not JSON compatible") from error
        envelope = dict(record["envelope"])
        expected = {field.name for field in ProvenanceEnvelope.__dataclass_fields__.values()}
        if set(envelope) != expected or not isinstance(envelope.get("claims"), list):
            raise ValueError("malformed authenticated provenance envelope")
        if len(envelope["claims"]) != len(set(envelope["claims"])):
            raise ValueError("duplicate provenance claim")
        envelope["claims"] = frozenset(envelope["claims"])
        return AuthenticatedProvenanced(value, ProvenanceEnvelope(**envelope))


def measured(value: T, source: str) -> Provenanced[T]:
    return Provenanced(value, frozenset((source,)))


def provenance_of(value: Any) -> frozenset[str]:
    if isinstance(value, AuthenticatedProvenanced):
        return provenance_of(value.value)
    if isinstance(value, Provenanced):
        return value.sources | provenance_of(value.value)
    if isinstance(value, Mapping):
        return frozenset().union(*(provenance_of(item) for item in value.values()))
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return frozenset().union(*(provenance_of(item) for item in value))
    return frozenset()


def unwrap(value: Any) -> Any:
    if isinstance(value, AuthenticatedProvenanced):
        return unwrap(value.value)
    if isinstance(value, Provenanced):
        return unwrap(value.value)
    if isinstance(value, Mapping):
        return {key: unwrap(item) for key, item in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [unwrap(item) for item in value]
    return value


def propagate(function: Callable[..., T], *values: Any, source: str | None = None) -> Provenanced[T]:
    sources = frozenset().union(*(provenance_of(value) for value in values))
    if source is not None:
        sources |= frozenset((source,))
    if not sources:
        raise ValueError("cannot derive a value without provenance")
    return Provenanced(function(*(unwrap(value) for value in values)), sources)
