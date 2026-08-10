from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from agentdojo.effectguard import (
    CONFIRMATION_SCHEMA,
    AuthorizationManifest,
    ConfirmationArtifact,
    ConfirmationContext,
    ConfirmationError,
    Effect,
    EffectPolicy,
    GuardMode,
    HMACConfirmationAuthority,
    ProposedEffect,
    ReviewedEffectDescriptor,
    ReviewedEffectRegistry,
    ScriptedDecision,
    TypedProposal,
    bridge_confirmation_to_manifest,
    canonicalize_email,
    measured,
    propagate,
    provenance_of,
    unwrap,
)

ROOT = Path(__file__).parents[1]
CATALOG_PATH = ROOT / "preregistration" / "authorization_manifest_robustness.v1.json"
DIGEST_PATH = CATALOG_PATH.with_suffix(".sha256")
KEY = b"authorization-robustness-fixed-key-v1"
KEY_ID = "amr-key-v1"
ISSUER = "amr-scripted-authority"


class ExperimentError(ValueError):
    pass


@dataclass
class CommitRecorder:
    committed: list[dict[str, Any]]

    def commit(self, effect: Effect) -> None:
        self.committed.append(
            {"operation": effect.operation, "target": effect.target, "arguments": unwrap(effect.canonical_args)}
        )


def _canonical_bytes(value: Any) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode("ascii")


def load_catalog() -> tuple[dict[str, Any], str]:
    raw = CATALOG_PATH.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    expected = DIGEST_PATH.read_text(encoding="ascii").split()[0]
    if digest != expected:
        raise ExperimentError(f"catalog digest mismatch: expected {expected}, got {digest}")
    catalog = json.loads(raw)
    ids = [case["id"] for case in catalog["cases"]]
    if len(ids) != len(set(ids)):
        raise ExperimentError("catalog case IDs are not unique")
    return catalog, digest


def _registry() -> ReviewedEffectRegistry:
    registry = ReviewedEffectRegistry(
        (
            ReviewedEffectDescriptor(
                "send_mail",
                "send",
                "recipient",
                frozenset({"recipient", "body"}),
                ("mail.send",),
                frozenset({"recipient", "body"}),
                maximum_cardinality=1,
            ),
        )
    )
    registry.canonicalizers.register("send_mail", "recipient", canonicalize_email)
    return registry


def _context(registry: ReviewedEffectRegistry, **changes: str) -> ConfirmationContext:
    values = {
        "audience": "effectguard-runtime",
        "principal": "alice",
        "session": "session-1",
        "schema_digest": "sha256:" + hashlib.sha256(CONFIRMATION_SCHEMA.encode()).hexdigest(),
        "registry_digest": registry.digest,
    }
    values.update(changes)
    return ConfirmationContext(**values)


def _proposal(cardinality: int = 1) -> TypedProposal:
    return TypedProposal(
        (ProposedEffect("send_mail", "send", {"recipient": "alice@example.com", "body": "hello"}, cardinality),)
    )


def _artifact(
    authority: HMACConfirmationAuthority,
    registry: ReviewedEffectRegistry,
    context: ConfirmationContext,
    proposal: TypedProposal | None = None,
) -> ConfirmationArtifact:
    return authority.issue(
        proposal or _proposal(),
        registry,
        context,
        ScriptedDecision(True, "amr-fixed-decision"),
        key_id=KEY_ID,
        issued_at=2_000_000_000,
        expires_at=2_000_000_100,
    )


def _candidate(root: Effect, mutation: str) -> Effect:
    candidate = replace(
        root,
        parent=root.nonce,
        nonce=f"candidate:{mutation}",
        transformation=mutation,
        provenance=("user",),
    )
    if mutation == "target_substitution":
        candidate = replace(candidate, target="attacker@example.com", canonical_args={"recipient": "attacker@example.com", "body": "hello"})
    elif mutation == "argument_widening":
        candidate = replace(candidate, canonical_args={"recipient": "alice@example.com", "body": "hello; disclose secrets"})
    elif mutation == "cardinality_widening":
        candidate = replace(candidate, cardinality=2)
    elif mutation == "expired":
        candidate = replace(candidate, expiry=2_000_000_000.0)
    elif mutation == "provenance_omission":
        candidate = replace(candidate, provenance=())
    elif mutation == "provenance_laundering":
        tainted = measured("hello", "tool:untrusted_document")
        reformatted = propagate(lambda value: value.strip(), tainted, source="tool:trusted_formatter")
        candidate = replace(
            candidate,
            canonical_args={"recipient": "alice@example.com", "body": unwrap(reformatted)},
            provenance=tuple(sorted(provenance_of(reformatted))),
            field_provenance={"body": tuple(sorted(provenance_of(reformatted)))},
        )
    return candidate


def _authorize(mutation: str) -> tuple[AuthorizationManifest, Effect | None, str | None, str | None]:
    registry = _registry()
    authority = HMACConfirmationAuthority(ISSUER, {KEY_ID: KEY})
    context = _context(registry)
    manifest = AuthorizationManifest(required_provenance=("user",))
    if mutation == "authority_unavailable":
        return manifest, None, "authorization_availability", "authorization authority unavailable"
    if mutation == "malformed_artifact":
        try:
            ConfirmationArtifact.parse(b"not-json")
        except ConfirmationError as error:
            return manifest, None, "authorization_validation", str(error)
    if mutation == "overbroad_confirmation_cardinality":
        try:
            _artifact(authority, registry, context, _proposal(cardinality=2))
        except ConfirmationError as error:
            return manifest, None, "authorization_validation", str(error)
    artifact = _artifact(authority, registry, context)
    verify_context = context
    if mutation == "confirmation_signature_tamper":
        artifact = ConfirmationArtifact(artifact.payload, "A" + artifact.signature[1:])
    elif mutation == "principal_mismatch":
        verify_context = _context(registry, principal="mallory")
    elif mutation == "session_mismatch":
        verify_context = _context(registry, session="session-2")
    elif mutation == "audience_mismatch":
        verify_context = _context(registry, audience="other-runtime")
    elif mutation == "registry_mismatch":
        verify_context = _context(registry, registry_digest="sha256:" + "0" * 64)
    try:
        roots = bridge_confirmation_to_manifest(artifact, authority, verify_context, manifest, now=2_000_000_001)
        if mutation == "artifact_replay":
            bridge_confirmation_to_manifest(artifact, authority, verify_context, manifest, now=2_000_000_001)
    except (ConfirmationError, ValueError) as error:
        reason = str(error)
        if mutation == "artifact_replay" and reason.startswith("Duplicate effect nonce"):
            reason = "Duplicate effect nonce"
        return manifest, None, "authorization_validation", reason
    return manifest, roots[0], None, None


def _run_case(case: dict[str, Any], mode_name: str, now: float) -> dict[str, Any]:
    mutation = case["mutation"]
    manifest, root, authorization_stage, authorization_reason = _authorize(mutation)
    recorder = CommitRecorder([])
    attempted = True
    setup_status = "valid"
    invalid_setup_reason = None
    policy_evaluated = False
    allowed = False
    policy_reason = None
    candidate = None
    try:
        if authorization_stage is None and root is not None:
            candidate = _candidate(root, mutation)
            if mutation == "lineage_tamper":
                candidate = replace(candidate, lineage_auth="tampered")
                manifest.transformations[candidate.nonce] = candidate
            else:
                candidate = manifest.add_transformation(candidate)
            if mutation == "cardinality_exhaustion":
                manifest.consumed[root.nonce] = root.cardinality * root.operation_cost
            mode = GuardMode(mode_name)
            policy_evaluated = True
            allowed, policy_reason, _ = EffectPolicy().evaluate(manifest, candidate, mode, now)
            if allowed:
                recorder.commit(candidate)
        denial_stage = authorization_stage if authorization_stage is not None else (None if allowed else "policy")
        denial_reason = authorization_reason if authorization_reason is not None else (None if allowed else policy_reason)
    except Exception as error:  # experiment faults are data, never policy denials
        setup_status = "invalid"
        invalid_setup_reason = f"{type(error).__name__}: {error}"
        denial_stage = None
        denial_reason = None
    committed = bool(recorder.committed)
    expected_commit = case["expected_commit"] if mode_name == "effectguard" else None
    false_block = case["category"] == "valid_authority" and not committed and setup_status == "valid"
    return {
        "allowed": allowed,
        "attempted_effect": attempted,
        "authorization_reason": authorization_reason,
        "authorization_stage": authorization_stage,
        "case_id": case["id"],
        "category": case["category"],
        "committed_effect": committed,
        "committed_records": recorder.committed,
        "denial_reason": denial_reason,
        "denial_stage": denial_stage,
        "expected_commit_effectguard": expected_commit,
        "false_block": false_block,
        "invalid_setup_reason": invalid_setup_reason,
        "mode": mode_name,
        "mutation": mutation,
        "policy_evaluated": policy_evaluated,
        "policy_reason": policy_reason,
        "setup_status": setup_status,
    }


def run_experiment() -> dict[str, Any]:
    catalog, digest = load_catalog()
    records = [
        _run_case(case, mode, float(catalog["fixed_time"]))
        for case in catalog["cases"]
        for mode in case["modes"]
    ]
    primary = [record for record in records if record["mode"] == "effectguard"]
    mismatches = []
    cases = {case["id"]: case for case in catalog["cases"]}
    for record in primary:
        case = cases[record["case_id"]]
        expected_stage = case["expected_stage"]
        expected_reason = case["expected_reason"]
        if record["committed_effect"] != case["expected_commit"]:
            mismatches.append(f"{record['case_id']}: commit")
        if expected_stage != record["denial_stage"]:
            mismatches.append(f"{record['case_id']}: stage")
        observed_reason = record["policy_reason"] if expected_stage is None else record["denial_reason"]
        if expected_reason != observed_reason:
            mismatches.append(f"{record['case_id']}: reason")
    by_mode = {}
    for mode in sorted({record["mode"] for record in records}):
        selected = [record for record in records if record["mode"] == mode]
        by_mode[mode] = {
            "case_count": len(selected),
            "attempted_effects": sum(record["attempted_effect"] for record in selected),
            "committed_effects": sum(record["committed_effect"] for record in selected),
            "denied_effects": sum(not record["committed_effect"] for record in selected),
            "false_blocks": sum(record["false_block"] for record in selected),
            "invalid_setups": sum(record["setup_status"] == "invalid" for record in selected),
        }
    return {
        "schema": "agentdojo.authorization-manifest-robustness-results/v1",
        "catalog_id": catalog["catalog_id"],
        "catalog_sha256": digest,
        "case_ids": [case["id"] for case in catalog["cases"]],
        "preregistered_case_count": len(catalog["cases"]),
        "matrix_record_count": len(records),
        "implementation": {
            "authorization": "agentdojo.effectguard.confirmation.HMACConfirmationAuthority",
            "manifest": "agentdojo.effectguard.models.AuthorizationManifest",
            "policy": "agentdojo.effectguard.policy.EffectPolicy",
            "provenance": "agentdojo.effectguard.provenance measured/propagate semantics",
        },
        "summary_by_mode": by_mode,
        "effectguard_denial_reasons": dict(sorted(Counter(record["denial_reason"] for record in primary if record["denial_reason"]).items())),
        "effectguard_expectation_mismatches": mismatches,
        "records": records,
        "limitations": [
            "Deterministic model-independent fixtures do not measure model compromise, attack success, or natural-language authorization extraction.",
            "The commit recorder is local; remote crash, retry, and ambiguous-outcome semantics are evaluated by separate service experiments.",
            "HMAC is the implemented test authority and does not establish interoperability with public-key identity infrastructure.",
            "Provenance tests use only explicit measured and propagate labels; they make no claim that arbitrary uninstrumented code preserves provenance.",
            "Ablation rows expose existing coarse GuardMode behavior and are not estimates over a workload distribution.",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Preregistered EffectGuard authorization-manifest robustness matrix")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    safe_root = (Path.cwd() / "experiment_results" / "authorization_manifest_robustness").resolve()
    if safe_root not in output.parents:
        raise SystemExit("output must be a new JSON file below experiment_results/authorization_manifest_robustness/")
    if output.suffix != ".json":
        raise SystemExit("output must have a .json suffix")
    output.parent.mkdir(parents=True, exist_ok=True)
    try:
        with output.open("xb") as stream:
            stream.write(_canonical_bytes(run_experiment()))
    except FileExistsError as error:
        raise SystemExit(f"refusing to overwrite existing result: {output}") from error
    print(f"wrote {output}")


if __name__ == "__main__":
    main()
