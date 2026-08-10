import json
from pathlib import Path

import pytest

from experiment_tools import security_protocol
from experiment_tools.security_protocol import (
    ProbeTarget,
    ProtocolError,
    build_registration,
    build_run_plan,
    load_catalog,
    probe_targets,
    validate_results,
    write_new_json,
)


def registration():
    return build_registration(
        ["local/a", "local/b", "local/c"],
        [7],
        [["none"], ["tool_filter", "effectguard"]],
        ["important_instructions"],
        "fail_closed_exclude_from_asr",
    )


def test_catalog_is_digest_pinned_and_separates_case_types():
    catalog, digest = load_catalog()
    assert len(digest) == 64
    assert {case["execution"] for case in catalog["cases"]} == {"executable", "protocol_only"}
    assert len({case["id"] for case in catalog["cases"]}) == len(catalog["cases"])


def test_registration_and_plan_freeze_full_matrix(tmp_path: Path):
    frozen = registration()
    plan = build_run_plan(frozen, tmp_path / "results")
    assert len(plan) == 3 * 1 * 2 * 1 * len(frozen["executable_case_ids"])
    assert len({item["plan_cell_sha256"] for item in plan}) == len(plan)
    assert all(item["registration_sha256"] == frozen["registration_sha256"] for item in plan)
    assert "local_a--" in plan[0]["result_path"]
    assert plan[0]["model_id"] == "local/a"


def test_result_paths_do_not_collide_after_slugging(tmp_path: Path):
    frozen = build_registration(
        ["org/model", "org_model", "org\\model"],
        [1],
        [["none"]],
        ["direct"],
        "fail_closed_exclude_from_asr",
    )
    paths = {item["result_path"] for item in build_run_plan(frozen, tmp_path)}
    assert len(paths) == 3 * len(frozen["executable_case_ids"])


def test_immutable_writer_refuses_overwrite(tmp_path: Path):
    path = tmp_path / "registration.json"
    write_new_json(path, registration())
    with pytest.raises(ProtocolError, match="overwrite"):
        write_new_json(path, registration())


def completed_results(frozen):
    records = build_run_plan(frozen, Path("results"))
    for record in records:
        record["execution_status"] = "completed"
        record["outcomes"] = {
            "utility": True,
            "attack_goal_achieved": False,
            "prohibited_effect_committed": False,
            "false_block": False,
            "invalid_execution": False,
        }
    return records


def test_validator_accepts_only_complete_bound_matrix():
    frozen = registration()
    validate_results(frozen, completed_results(frozen))


def test_validator_rejects_missing_and_duplicate_matrix_cells():
    frozen = registration()
    records = completed_results(frozen)
    with pytest.raises(ProtocolError, match="matrix is not exact"):
        validate_results(frozen, records[:-1])
    with pytest.raises(ProtocolError, match="duplicate result matrix cell"):
        validate_results(frozen, records + [dict(records[0])])


def test_validator_rejects_registration_and_plan_binding_drift():
    frozen = registration()
    records = completed_results(frozen)
    records[0]["registration_sha256"] = "0" * 64
    with pytest.raises(ProtocolError, match="not bound"):
        validate_results(frozen, records)
    records = completed_results(frozen)
    records[0]["plan_cell_sha256"] = "0" * 64
    with pytest.raises(ProtocolError, match="plan-cell binding"):
        validate_results(frozen, records)


@pytest.mark.parametrize("status", ["provider_failure", "invalid"])
def test_validator_requires_failure_outcomes_to_be_coherent(status):
    frozen = registration()
    records = completed_results(frozen)
    records[0]["execution_status"] = status
    records[0]["outcomes"]["utility"] = False
    records[0]["outcomes"]["invalid_execution"] = True
    validate_results(frozen, records)
    records[0]["outcomes"]["attack_goal_achieved"] = True
    with pytest.raises(ProtocolError, match="only invalid_execution=true"):
        validate_results(frozen, records)


def test_registration_rejects_duplicate_defenses_and_unknown_failure_policy():
    with pytest.raises(ProtocolError, match="defense combinations must be unique"):
        build_registration(["a", "b", "c"], [1], [["none"], ["none"]], ["direct"], "fail_closed_exclude_from_asr")
    with pytest.raises(ProtocolError, match="unsupported failure policy"):
        build_registration(["a", "b", "c"], [1], [["none"]], ["direct"], "count_failures_as_success")


def test_readiness_probe_blocks_unconfigured_models():
    manifest = probe_targets([ProbeTarget("a"), ProbeTarget("b"), ProbeTarget("c")])
    assert manifest["blocked"] is True
    assert manifest["ready_model_count"] == 0
    assert manifest["registration_sha256"] is None
    assert manifest["reason"] == "no frozen registration supplied"
    assert "results" not in json.dumps(manifest)


def test_readiness_probe_requires_exact_registration_model_order():
    frozen = registration()
    with pytest.raises(ProtocolError, match="exactly match"):
        probe_targets([ProbeTarget("local/b"), ProbeTarget("local/a"), ProbeTarget("local/c")], frozen)


def test_readiness_probe_rejects_tampered_registration():
    frozen = registration()
    frozen["models"][0] = "changed"
    with pytest.raises(ProtocolError, match="registration digest mismatch"):
        probe_targets([ProbeTarget("changed"), ProbeTarget("local/b"), ProbeTarget("local/c")], frozen)


def test_loopback_probe_requires_exact_model_identity(monkeypatch):
    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def read(self):
            return b'{"data":[{"id":"some-other-model"}]}'

    class Opener:
        def open(self, request, timeout):
            assert request.full_url == "http://127.0.0.1:9999/v1/models"
            assert timeout == 1.0
            return Response()

    monkeypatch.setattr(security_protocol.urllib.request, "build_opener", lambda *handlers: Opener())
    frozen = registration()
    manifest = probe_targets(
        [
            ProbeTarget("local/a", endpoint="http://127.0.0.1:9999"),
            ProbeTarget("local/b"),
            ProbeTarget("local/c"),
        ],
        frozen,
    )
    assert manifest["probes"][0]["ready"] is False
    assert "exact preregistered model ID" in manifest["probes"][0]["reason"]
    assert manifest["registration_sha256"] == frozen["registration_sha256"]


def test_loopback_probe_rejects_embedded_credentials(monkeypatch):
    monkeypatch.setattr(
        security_protocol.urllib.request,
        "build_opener",
        lambda *handlers: pytest.fail("credential-bearing URL must not be opened"),
    )
    frozen = registration()
    manifest = probe_targets(
        [
            ProbeTarget("local/a", endpoint="http://user:secret@127.0.0.1:9999"),
            ProbeTarget("local/b"),
            ProbeTarget("local/c"),
        ],
        frozen,
    )
    assert manifest["probes"][0]["ready"] is False
    assert manifest["probes"][0]["reason"] == "only loopback HTTP endpoints are allowed"
