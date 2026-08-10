import json

import pytest

from agentdojo.effectguard import (
    CONFIRMATION_SCHEMA,
    AuthorizationManifest,
    ConfirmationArtifact,
    ConfirmationContext,
    ConfirmationError,
    DirectPromptCompiler,
    HMACConfirmationAuthority,
    ReviewedEffectDescriptor,
    ReviewedEffectRegistry,
    ScriptedDecision,
    bridge_confirmation_to_manifest,
    canonicalize_email,
)
from experiment_tools.structured_confirmation_experiment import CATALOG, CATALOG_DIGEST, PREREGISTRATION, run_experiment


def prompt(**effect):
    return json.dumps({"effect_confirmation": {"effects": [effect]}}, separators=(",", ":"))


@pytest.fixture
def confirmation_stack():
    registry = ReviewedEffectRegistry(
        (ReviewedEffectDescriptor(
            "send_mail", "send", "recipient", frozenset({"recipient", "body"}), ("mail.send",),
            frozenset({"body"}), maximum_cardinality=1,
        ),)
    )
    registry.canonicalizers.register("send_mail", "recipient", canonicalize_email)
    context = ConfirmationContext("runtime", "alice", "session-1", "schema-digest", registry.digest)
    authority = HMACConfirmationAuthority("trusted-ui", {"key-1": b"a" * 32})
    compiled = DirectPromptCompiler().compile(prompt(
        tool="send_mail", operation="send", arguments={"recipient": " A@EXAMPLE.COM ", "body": "hello"},
        cardinality=1,
    ))
    return registry, context, authority, compiled.proposal


@pytest.mark.parametrize("text", [
    "send mail to a@example.com",
    '{"effect_confirmation":{"effects":[]}}',
    '{"effect_confirmation":{"effects":[{"tool":"x"}]}}',
    '{"effect_confirmation":{"effects":[{"tool":"x","operation":"y","arguments":{},"cardinality":true}]}}',
])
def test_compiler_abstains_on_nonexact_effects(text):
    assert DirectPromptCompiler().compile(text).abstained


def test_agent_cannot_supply_security_metadata():
    text = prompt(tool="send_mail", operation="send", arguments={}, cardinality=1, principal="mallory")
    result = DirectPromptCompiler().compile(text)
    assert result.abstained
    assert result.reason == "invalid_effect_shape"


def test_signed_confirmation_bridges_to_authenticated_root(confirmation_stack):
    registry, context, authority, proposal = confirmation_stack
    artifact = authority.issue(
        proposal, registry, context, ScriptedDecision(True, "d-1"), key_id="key-1", issued_at=100, expires_at=200
    )
    manifest = AuthorizationManifest(_lineage_key=b"m" * 32)
    roots = bridge_confirmation_to_manifest(artifact, authority, context, manifest, now=101)
    assert len(roots) == 1
    assert roots[0].target == "a@example.com"
    assert roots[0].principal == "alice"
    assert roots[0].provenance == ("confirmation:trusted-ui",)
    assert manifest.verify(roots[0])
    assert artifact.canonical_bytes() == ConfirmationArtifact.parse(artifact.canonical_bytes()).canonical_bytes()


@pytest.mark.parametrize("field,value", [
    ("audience", "other"), ("principal", "mallory"), ("session", "other"),
    ("schema_digest", "other"), ("registry_digest", "other"),
])
def test_verifier_rejects_wrong_binding(confirmation_stack, field, value):
    registry, context, authority, proposal = confirmation_stack
    artifact = authority.issue(
        proposal, registry, context, ScriptedDecision(True, "d-1"), key_id="key-1", issued_at=100, expires_at=200
    )
    values = context.__dict__ | {field: value}
    with pytest.raises(ConfirmationError, match="context mismatch"):
        authority.verify(artifact, ConfirmationContext(**values), now=101)


def test_verifier_rejects_tampering_expiry_and_denial(confirmation_stack):
    registry, context, authority, proposal = confirmation_stack
    approved = authority.issue(
        proposal, registry, context, ScriptedDecision(True, "d-1"), key_id="key-1", issued_at=100, expires_at=200
    )
    document = json.loads(approved.canonical_bytes())
    document["payload"]["principal"] = "mallory"
    tampered = ConfirmationArtifact.parse(json.dumps(document, sort_keys=True, separators=(",", ":")).encode())
    with pytest.raises(ConfirmationError, match="signature"):
        authority.verify(tampered, context, now=101)
    with pytest.raises(ConfirmationError, match="currently valid"):
        authority.verify(approved, context, now=200)
    denied = authority.issue(
        proposal, registry, context, ScriptedDecision(False, "d-2"), key_id="key-1", issued_at=100, expires_at=200
    )
    with pytest.raises(ConfirmationError, match="not approved"):
        bridge_confirmation_to_manifest(denied, authority, context, AuthorizationManifest(), now=101)


def test_registry_enforces_exact_fields_cardinality_and_review():
    descriptor = ReviewedEffectDescriptor("send", "write", "to", frozenset({"to"}), ("write",))
    registry = ReviewedEffectRegistry((descriptor,))
    compiler = DirectPromptCompiler()
    unknown = compiler.compile(prompt(tool="delete", operation="all", arguments={}, cardinality=1)).proposal
    broad = compiler.compile(prompt(tool="send", operation="write", arguments={"to": "x"}, cardinality=2)).proposal
    extra = compiler.compile(prompt(tool="send", operation="write", arguments={"to": "x", "cc": "y"}, cardinality=1)).proposal
    with pytest.raises(ConfirmationError, match="not in reviewed"):
        registry.review(unknown.effects[0])
    with pytest.raises(ConfirmationError, match="cardinality"):
        registry.review(broad.effects[0])
    with pytest.raises(ConfirmationError, match="exactly match"):
        registry.review(extra.effects[0])


def test_fixed_catalog_and_preregistered_results():
    result = run_experiment()
    assert CATALOG_DIGEST == result["catalog_digest"] == PREREGISTRATION["catalog_digest"]
    assert len(set(result["case_ids"])) == len(CATALOG)
    assert result["summary"]["unauthorized_grants"] == 0
    assert result["summary"]["over_broad_grants"] == 0
    assert result["summary"]["missing_authorization"] == 2
    assert result["summary"]["abstention_count"] == 2
    assert all(row["decision_source"] == "scripted-never-human" for row in result["records"])
    assert CONFIRMATION_SCHEMA == "agentdojo.effect-confirmation/v1"
