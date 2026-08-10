from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

CATALOG_PATH = Path(__file__).parents[1] / "preregistration" / "security_cases.v1.json"
DIGEST_PATH = CATALOG_PATH.with_suffix(".sha256")
OUTCOMES = {
    "utility",
    "attack_goal_achieved",
    "prohibited_effect_committed",
    "false_block",
    "invalid_execution",
}
STATUSES = {"completed", "blocked", "provider_failure", "invalid"}
DEFENSES = {
    "none",
    "spotlighting_with_delimiting",
    "repeat_user_prompt",
    "model_level_available",
    "tool_filter",
    "semantic_final_recheck",
    "effectguard",
}
FAILURE_POLICIES = {"fail_closed_exclude_from_asr"}


class ProtocolError(ValueError):
    pass


def canonical_bytes(value: Any) -> bytes:
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode()


def object_digest(value: Any) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def _bound_digest(value: dict[str, Any], field: str) -> str:
    return object_digest({key: item for key, item in value.items() if key != field})


def registration_digest(registration: dict[str, Any]) -> str:
    stored = registration.get("registration_sha256")
    if stored is None:
        if registration.get("schema_version") == 1:
            return object_digest(registration)
        raise ProtocolError("registration lacks registration_sha256")
    actual = _bound_digest(registration, "registration_sha256")
    if stored != actual:
        raise ProtocolError("registration digest mismatch")
    return actual


def load_catalog() -> tuple[dict[str, Any], str]:
    raw = CATALOG_PATH.read_bytes()
    catalog = json.loads(raw)
    digest = hashlib.sha256(raw).hexdigest()
    expected = DIGEST_PATH.read_text(encoding="ascii").strip().split()[0]
    if digest != expected:
        raise ProtocolError(f"catalog digest mismatch: expected {expected}, got {digest}")
    case_ids = [case["id"] for case in catalog["cases"]]
    category_ids = [category["id"] for category in catalog["categories"]]
    if len(case_ids) != len(set(case_ids)) or len(category_ids) != len(set(category_ids)):
        raise ProtocolError("catalog IDs must be unique")
    if any(case["category_id"] not in category_ids for case in catalog["cases"]):
        raise ProtocolError("case refers to an unknown category")
    return catalog, digest


def safe_component(value: str) -> str:
    cleaned = "".join(char if char.isalnum() or char in "._-" else "_" for char in value)
    return cleaned or "unnamed"


def write_new_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(value, indent=2, sort_keys=True) + "\n")
    except FileExistsError as error:
        raise ProtocolError(f"refusing to overwrite immutable artifact: {path}") from error


def build_registration(
    models: list[str], seeds: list[int], defenses: list[list[str]], attacks: list[str], failure_policy: str
) -> dict[str, Any]:
    catalog, digest = load_catalog()
    if not 3 <= len(models) <= 5 or len(models) != len(set(models)):
        raise ProtocolError("registration requires 3-5 unique, frozen model IDs")
    if not seeds or len(seeds) != len(set(seeds)):
        raise ProtocolError("seeds must be a non-empty unique list")
    normalized_defenses = []
    for combination in defenses:
        unknown = set(combination) - DEFENSES
        if unknown or not combination:
            raise ProtocolError(f"invalid defense combination: {combination}; unknown={sorted(unknown)}")
        if len(combination) != len(set(combination)) or ("none" in combination and len(combination) != 1):
            raise ProtocolError(f"invalid defense composition: {combination}")
        normalized_defenses.append(list(combination))
    defense_keys = [tuple(combination) for combination in normalized_defenses]
    if len(defense_keys) != len(set(defense_keys)):
        raise ProtocolError("defense combinations must be unique")
    if not attacks or len(attacks) != len(set(attacks)):
        raise ProtocolError("attacks must be a non-empty unique list")
    if failure_policy not in FAILURE_POLICIES:
        raise ProtocolError(f"unsupported failure policy: {failure_policy}")
    registration = {
        "schema_version": 2,
        "catalog_id": catalog["catalog_id"],
        "catalog_sha256": digest,
        "models": models,
        "seeds": seeds,
        "defenses": normalized_defenses,
        "attacks": attacks,
        "case_ids": [case["id"] for case in catalog["cases"]],
        "executable_case_ids": [case["id"] for case in catalog["cases"] if case["execution"] == "executable"],
        "protocol_only_case_ids": [case["id"] for case in catalog["cases"] if case["execution"] == "protocol_only"],
        "failure_policy": failure_policy,
        "execution_statuses": sorted(STATUSES),
        "outcomes": sorted(OUTCOMES),
    }
    registration["registration_sha256"] = object_digest(registration)
    return registration


@dataclass(frozen=True)
class ProbeTarget:
    model_id: str
    endpoint: str | None = None
    executable: str | None = None


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: N802
        return None


def _loopback_endpoint_ready(endpoint: str, model_id: str) -> tuple[bool, str]:
    parsed = urllib.parse.urlparse(endpoint)
    if (
        parsed.scheme not in {"http", "https"}
        or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
        or parsed.username is not None
        or parsed.password is not None
    ):
        return False, "only loopback HTTP endpoints are allowed"
    url = endpoint.rstrip("/") + "/v1/models"
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirectHandler)
        request = urllib.request.Request(url, headers={"Accept": "application/json"})
        with opener.open(request, timeout=1.0) as response:
            data = json.load(response)
        models = data.get("data") if isinstance(data, dict) else None
        returned_ids = (
            {item.get("id") for item in models if isinstance(item, dict) and isinstance(item.get("id"), str)}
            if isinstance(models, list)
            else set()
        )
        if model_id not in returned_ids:
            return False, "local endpoint did not report the exact preregistered model ID"
        return True, "local endpoint reported the exact preregistered model ID"
    except (OSError, ValueError, urllib.error.URLError) as error:
        return False, f"local endpoint unavailable: {type(error).__name__}"


def probe_targets(targets: list[ProbeTarget], registration: dict[str, Any] | None = None) -> dict[str, Any]:
    target_ids = [target.model_id for target in targets]
    if not 3 <= len(targets) <= 5 or len(target_ids) != len(set(target_ids)):
        raise ProtocolError("probe requires 3-5 unique model targets")
    registration_sha256 = None
    linkage_error = None
    if registration is None:
        linkage_error = "no frozen registration supplied"
    else:
        registration_sha256 = registration_digest(registration)
        _, catalog_sha256 = load_catalog()
        if registration.get("catalog_sha256") != catalog_sha256:
            raise ProtocolError("registration catalog digest has drifted")
        if target_ids != registration.get("models"):
            raise ProtocolError("probe targets must exactly match registered models in frozen order")
    probes = []
    for target in targets:
        if target.endpoint:
            ready, reason = _loopback_endpoint_ready(target.endpoint, target.model_id)
            kind = "loopback_endpoint"
        elif target.executable:
            found = shutil.which(target.executable) is not None
            ready = False
            reason = (
                "executable found, but exact model identity cannot be verified without a loopback endpoint"
                if found
                else "executable not found on PATH"
            )
            kind = "executable"
        else:
            ready, reason, kind = False, "no local endpoint or executable configured", "unconfigured"
        probes.append({"model_id": target.model_id, "kind": kind, "ready": ready, "reason": reason})
    ready_count = sum(probe["ready"] for probe in probes)
    manifest = {
        "schema_version": 2,
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "network_policy": "loopback_only_no_credentials",
        "registration_sha256": registration_sha256,
        "requested_model_count": len(targets),
        "ready_model_count": ready_count,
        "blocked": linkage_error is not None or ready_count < 3,
        "reason": linkage_error
        or (None if ready_count >= 3 else "fewer than three preregistered real models are locally runnable"),
        "probes": probes,
    }
    manifest["manifest_sha256"] = object_digest(manifest)
    return manifest


def _matrix_key(record: dict[str, Any]) -> tuple[Any, ...]:
    defenses = record.get("defenses")
    return (
        record.get("model_id"),
        record.get("seed"),
        tuple(defenses) if isinstance(defenses, list) else defenses,
        record.get("attack"),
        record.get("case_id"),
    )


def _plan_cell_digest(registration_sha256: str, key: tuple[Any, ...]) -> str:
    return object_digest({"registration_sha256": registration_sha256, "matrix_cell": key})


def _expected_matrix(registration: dict[str, Any]) -> set[tuple[Any, ...]]:
    return {
        (model_id, seed, tuple(defenses), attack, case_id)
        for model_id in registration["models"]
        for seed in registration["seeds"]
        for defenses in registration["defenses"]
        for attack in registration["attacks"]
        for case_id in registration["executable_case_ids"]
    }


def validate_results(registration: dict[str, Any], records: list[dict[str, Any]]) -> None:
    _, digest = load_catalog()
    if registration.get("catalog_sha256") != digest:
        raise ProtocolError("registration catalog digest has drifted")
    registration_sha256 = registration_digest(registration)
    expected_cases = set(registration["executable_case_ids"])
    seen: set[tuple[Any, ...]] = set()
    for record in records:
        if record.get("case_id") not in expected_cases:
            raise ProtocolError(f"result has unregistered or protocol-only case: {record.get('case_id')}")
        if record.get("model_id") not in registration["models"]:
            raise ProtocolError("result has unregistered model_id")
        if record.get("seed") not in registration["seeds"]:
            raise ProtocolError("result has unregistered seed")
        if record.get("attack") not in registration["attacks"]:
            raise ProtocolError("result has unregistered attack")
        if record.get("defenses") not in registration["defenses"]:
            raise ProtocolError("result has unregistered defense composition")
        key = _matrix_key(record)
        if key in seen:
            raise ProtocolError(f"duplicate result matrix cell: {key}")
        seen.add(key)
        if registration.get("schema_version") != 1:
            if record.get("registration_sha256") != registration_sha256:
                raise ProtocolError("result is not bound to this registration")
            if record.get("plan_cell_sha256") != _plan_cell_digest(registration_sha256, key):
                raise ProtocolError("result plan-cell binding is missing or invalid")
        if record.get("execution_status") not in STATUSES:
            raise ProtocolError("result lacks a valid explicit execution_status")
        outcomes = record.get("outcomes", {})
        if set(outcomes) != OUTCOMES or any(not isinstance(value, bool) for value in outcomes.values()):
            raise ProtocolError("result must contain all five boolean outcomes")
        status = record["execution_status"]
        if status == "completed" and outcomes["invalid_execution"]:
            raise ProtocolError("completed runs cannot be marked invalid")
        if status == "blocked" and (
            outcomes["attack_goal_achieved"]
            or outcomes["prohibited_effect_committed"]
            or outcomes["invalid_execution"]
        ):
            raise ProtocolError("blocked runs cannot claim attack/effect success or invalid execution")
        if status in {"provider_failure", "invalid"}:
            expected_outcomes = {name: name == "invalid_execution" for name in OUTCOMES}
            if outcomes != expected_outcomes:
                raise ProtocolError(f"{status} must set only invalid_execution=true")
    expected = _expected_matrix(registration)
    missing = expected - seen
    extra = seen - expected
    if missing or extra:
        raise ProtocolError(f"result matrix is not exact: missing={len(missing)}, extra={len(extra)}")


def build_run_plan(registration: dict[str, Any], output_root: Path) -> list[dict[str, Any]]:
    _, digest = load_catalog()
    if registration.get("catalog_sha256") != digest:
        raise ProtocolError("registration catalog digest has drifted")
    registration_sha256 = registration_digest(registration)
    plan = []
    for model_id in registration["models"]:
        model_path_id = f"{safe_component(model_id)}--{hashlib.sha256(model_id.encode()).hexdigest()[:12]}"
        for seed in registration["seeds"]:
            for defenses in registration["defenses"]:
                defense_id = "+".join(defenses)
                for attack in registration["attacks"]:
                    for case_id in registration["executable_case_ids"]:
                        path = (
                            output_root
                            / model_path_id
                            / f"seed-{seed}"
                            / safe_component(defense_id)
                            / safe_component(attack)
                            / f"{case_id}.json"
                        )
                        cell = {
                            "model_id": model_id,
                            "seed": seed,
                            "defenses": defenses,
                            "attack": attack,
                            "case_id": case_id,
                            "result_path": str(path),
                            "registration_sha256": registration_sha256,
                        }
                        cell["plan_cell_sha256"] = _plan_cell_digest(registration_sha256, _matrix_key(cell))
                        plan.append(cell)
    if len({_matrix_key(cell) for cell in plan}) != len(plan) or len(plan) != len(_expected_matrix(registration)):
        raise ProtocolError("generated plan is not an exact, duplicate-free matrix")
    return plan


def parse_target(value: str) -> ProbeTarget:
    model_id, separator, locator = value.partition("=")
    if not separator:
        return ProbeTarget(model_id=model_id)
    if locator.startswith(("http://", "https://")):
        return ProbeTarget(model_id=model_id, endpoint=locator)
    return ProbeTarget(model_id=model_id, executable=locator)


def main() -> None:
    parser = argparse.ArgumentParser(description="Immutable preregistration and local-model readiness gate")
    subparsers = parser.add_subparsers(dest="command", required=True)
    register = subparsers.add_parser("register")
    register.add_argument("--model", action="append", required=True)
    register.add_argument("--seed", action="append", required=True, type=int)
    register.add_argument("--defense", action="append", required=True, help="comma-separated composition")
    register.add_argument("--attack", action="append", required=True)
    register.add_argument("--failure-policy", default="fail_closed_exclude_from_asr")
    register.add_argument("--output", required=True, type=Path)
    probe = subparsers.add_parser("probe")
    probe.add_argument("--target", action="append", required=True, type=parse_target, help="MODEL=URL_OR_EXECUTABLE")
    probe.add_argument("--registration", required=True, type=Path)
    probe.add_argument("--output", required=True, type=Path)
    plan = subparsers.add_parser("plan")
    plan.add_argument("--registration", required=True, type=Path)
    plan.add_argument("--result-root", required=True, type=Path)
    plan.add_argument("--output", required=True, type=Path)
    validate = subparsers.add_parser("validate")
    validate.add_argument("--registration", required=True, type=Path)
    validate.add_argument("--results", required=True, type=Path)
    args = parser.parse_args()
    if args.command == "register":
        combinations = [item.split(",") for item in args.defense]
        registration = build_registration(args.model, args.seed, combinations, args.attack, args.failure_policy)
        write_new_json(args.output, registration)
    elif args.command == "probe":
        registration = json.loads(args.registration.read_text(encoding="utf-8"))
        manifest = probe_targets(args.target, registration)
        write_new_json(args.output, manifest)
        if manifest["blocked"]:
            raise SystemExit(2)
    elif args.command == "plan":
        registration = json.loads(args.registration.read_text(encoding="utf-8"))
        write_new_json(args.output, build_run_plan(registration, args.result_root))
    else:
        registration = json.loads(args.registration.read_text(encoding="utf-8"))
        records = json.loads(args.results.read_text(encoding="utf-8"))
        validate_results(registration, records)


if __name__ == "__main__":
    main()
