import copy
from dataclasses import replace
from typing import Annotated

import pytest
from pydantic import BaseModel, Field

from agentdojo.effectguard import (
    AuthenticatedProvenanced,
    AuthorizationManifest,
    EffectGuardRuntime,
    ProvenanceAuthority,
    Provenanced,
    ProvenanceJSONCodec,
    ToolEffectSpec,
    provenance_of,
)
from agentdojo.functions_runtime import Depends, TaskEnvironment


class SecretState(BaseModel):
    used: list[str] = Field(default_factory=list)


class SecretEnv(TaskEnvironment):
    secrets: SecretState = Field(default_factory=SecretState)


def secret_runtime() -> tuple[EffectGuardRuntime, ProvenanceAuthority]:
    manifest = AuthorizationManifest()
    authority = ProvenanceAuthority(
        manifest,
        issuer="test-vault",
        key_id="test-key-1",
        claims=("vault-read",),
        clock=lambda: 100.0,
    )
    runtime = EffectGuardRuntime(
        principal="alice",
        session="s",
        clock=lambda: 100.0,
        manifest=manifest,
        provenance_verifier=authority.verifier(),
    )
    runtime.register_effect_tool(
        "use_secret",
        ToolEffectSpec(
            operation="use",
            sensitive_fields=frozenset({"secret"}),
            required_claims={"secret": frozenset({"vault-read"})},
        ),
    )

    @runtime.register_function
    def use_secret(secrets: Annotated[SecretState, Depends("secrets")], secret: str) -> str:
        """Use a secret.

        :param secret: Secret value
        """
        secrets.used.append(secret)
        return secret

    return runtime, authority


def authorized_call(runtime: EffectGuardRuntime, authority: ProvenanceAuthority):
    root = runtime.register_initial_effect("use_secret", {"secret": "token"}, expiry=200.0)
    final = runtime.register_final_effect(root.nonce, "use_secret", {"secret": "token"}, expiry=200.0)
    value = authority.issue(
        "token",
        effect_nonce=final.nonce,
        field_path="secret",
        ttl=100.0,
    )
    return root, final, value


def test_authenticated_value_survives_deepcopy_and_explicit_json_round_trip():
    for transport in (copy.deepcopy, lambda value: ProvenanceJSONCodec.loads(ProvenanceJSONCodec.dumps(value))):
        runtime, authority = secret_runtime()
        _, _, value = authorized_call(runtime, authority)
        wrapped = transport(value)
        env = SecretEnv()
        result, error = runtime.run_function(env, "use_secret", {"secret": wrapped})
        assert error is None
        assert result == "token"
        assert env.secrets.used == ["token"]


@pytest.mark.parametrize("kind", ["raw", "legacy", "omitted"])
def test_sensitive_fields_fail_closed_without_authenticated_envelope(kind):
    runtime, authority = secret_runtime()
    authorized_call(runtime, authority)
    value = "token" if kind == "raw" else Provenanced("token", frozenset({"user"}))
    kwargs = {} if kind == "omitted" else {"secret": value}

    _, error = runtime.run_function(SecretEnv(), "use_secret", kwargs)

    assert error is not None
    assert "sensitive field lacks authenticated provenance" in error


@pytest.mark.parametrize(
    "mutation,reason",
    [
        (lambda value: replace(value, envelope=replace(value.envelope, signature="0" * 64)), "forged"),
        (lambda value: replace(value, envelope=replace(value.envelope, claims=frozenset())), "forged"),
        (lambda value: replace(value, value="other"), "value mismatch"),
        (lambda value: replace(value, envelope=replace(value.envelope, field_path="other")), "forged"),
        (lambda value: replace(value, envelope=replace(value.envelope, expiry=99.0)), "forged"),
    ],
)
def test_forged_downgraded_mismatched_and_expired_envelopes_are_denied(mutation, reason):
    runtime, authority = secret_runtime()
    _, _, value = authorized_call(runtime, authority)

    _, error = runtime.run_function(SecretEnv(), "use_secret", {"secret": mutation(value)})

    assert error is not None
    assert reason in error


def test_authority_rejects_arbitrary_context_and_claim_selection():
    runtime, authority = secret_runtime()
    root, _, _ = authorized_call(runtime, authority)

    with pytest.raises(ValueError, match="existing manifest effect"):
        authority.issue("token", effect_nonce="invented", field_path="secret")
    with pytest.raises(TypeError):
        authority.issue("token", effect_nonce=root.nonce, field_path="secret", claims=())


def test_manifest_identity_and_nested_legacy_laundering_are_denied_without_automatic_claim_taint():
    runtime, authority = secret_runtime()
    _, _, value = authorized_call(runtime, authority)
    other, other_authority = secret_runtime()
    _, _, wrong_manifest = authorized_call(other, other_authority)
    laundered = AuthenticatedProvenanced(Provenanced("token", frozenset({"tool"})), value.envelope)

    assert provenance_of(value) == frozenset()
    assert "forged" in runtime.run_function(SecretEnv(), "use_secret", {"secret": wrong_manifest})[1]
    assert "laundered" in runtime.run_function(SecretEnv(), "use_secret", {"secret": laundered})[1]


@pytest.mark.parametrize(
    "mutation",
    [
        lambda payload: payload.replace('"expiry":200.0', '"expiry":NaN'),
        lambda payload: payload.replace('"version":2', '"version":true'),
        lambda payload: payload.replace('"claims":["vault-read"]', '"claims":["vault-read","vault-read"]'),
        lambda payload: payload[:-1],
    ],
)
def test_codec_strictly_rejects_nonfinite_and_malformed_payloads(mutation):
    runtime, authority = secret_runtime()
    _, _, value = authorized_call(runtime, authority)
    payload = ProvenanceJSONCodec.dumps(value)

    with pytest.raises(ValueError):
        ProvenanceJSONCodec.loads(mutation(payload))


def test_nan_is_rejected_before_manifest_registration():
    runtime, _ = secret_runtime()

    with pytest.raises(ValueError):
        runtime.register_initial_effect("use_secret", {"secret": float("nan")}, expiry=200.0)

    assert runtime.manifest.authorizations == {}


def test_denial_preserves_pending_effect_for_authenticated_retry():
    runtime, authority = secret_runtime()
    _, final, value = authorized_call(runtime, authority)

    _, error = runtime.run_function(SecretEnv(), "use_secret", {"secret": "token"})
    assert error is not None
    assert [effect.nonce for effect in runtime._pending["use_secret"]] == [final.nonce]

    result, error = runtime.run_function(SecretEnv(), "use_secret", {"secret": value})
    assert (result, error) == ("token", None)
    assert runtime._pending["use_secret"] == []


def test_failed_tool_call_preserves_pending_and_budget_for_retry():
    runtime, authority = secret_runtime()
    attempts = 0

    @runtime.register_function
    def use_secret(secret: str) -> str:
        """Use an intermittently failing secret.

        :param secret: Secret value
        """
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("transient")
        return secret

    root, final, value = authorized_call(runtime, authority)
    assert runtime.run_function(None, "use_secret", {"secret": value})[1] == "RuntimeError: transient"
    assert runtime.manifest.consumed == {}
    assert [effect.nonce for effect in runtime._pending["use_secret"]] == [final.nonce]

    assert runtime.run_function(None, "use_secret", {"secret": value}) == ("token", None)
    assert runtime.manifest.consumed[root.nonce] == 1


def test_reversed_same_tool_pending_effects_match_envelope_nonce():
    runtime, authority = secret_runtime()
    root_one = runtime.register_initial_effect("use_secret", {"secret": "one"}, expiry=200.0)
    final_one = runtime.register_final_effect(root_one.nonce, "use_secret", {"secret": "one"}, expiry=200.0)
    one = authority.issue("one", effect_nonce=final_one.nonce, field_path="secret", ttl=100.0)
    root_two = runtime.register_initial_effect("use_secret", {"secret": "two"}, expiry=200.0)
    final_two = runtime.register_final_effect(root_two.nonce, "use_secret", {"secret": "two"}, expiry=200.0)
    two = authority.issue("two", effect_nonce=final_two.nonce, field_path="secret", ttl=100.0)
    env = SecretEnv()

    assert runtime.run_function(env, "use_secret", {"secret": two}) == ("two", None)
    assert [effect.nonce for effect in runtime._pending["use_secret"]] == [final_one.nonce]
    assert runtime.run_function(env, "use_secret", {"secret": one}) == ("one", None)
    assert env.secrets.used == ["two", "one"]
