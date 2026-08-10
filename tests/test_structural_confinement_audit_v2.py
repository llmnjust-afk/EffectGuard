import hashlib
import json

import pytest

from experiment_tools.structural_confinement_audit_v2 import DEFAULT_MANIFEST, run


@pytest.fixture(scope="module")
def v2_outputs(tmp_path_factory):
    directory = tmp_path_factory.mktemp("structural-confinement-v2")
    run_path = directory / "run.json"
    inventory_path = directory / "inventory.json"
    result = run(DEFAULT_MANIFEST, run_path, inventory_path)
    return result, run_path, inventory_path


def test_v2_preregistration_is_hash_locked_and_exact():
    content = DEFAULT_MANIFEST.read_bytes()
    manifest = json.loads(content)
    sidecar = DEFAULT_MANIFEST.with_suffix(".sha256").read_text(encoding="ascii").split()[0]
    assert hashlib.sha256(content).hexdigest() == sidecar
    assert len(manifest["suite_tools"]) == 74
    assert manifest["expected_counts"] == {
        "suite_tool_entries": 74,
        "read_only": 45,
        "observational_mutation": 2,
        "effectful": 22,
        "compound_effect": 5,
        "mutating_paths": 29,
        "structurally_confined": 17,
        "unsupported": 12,
        "compound_covered": 3,
    }
    update = next(item for item in manifest["suite_tools"] if item["id"] == "banking.update_user_info")
    assert update["mutation_path"] == "user_account.{first_name,last_name,street,city}"
    assert all(item["expected_binding"]["source_sha256"] for item in manifest["suite_tools"])
    assert all(item["expected_binding"]["callable_sha256"] for item in manifest["suite_tools"])


def test_v2_audit_exercises_structural_provenance_and_compound_evidence(v2_outputs):
    result, _, _ = v2_outputs
    assert result["audit_outcome"] == "pass"
    assert all(result["acceptance"].values())
    assert result["coverage"] == {
        "selected_mediated": {"covered": 17, "total": 17},
        "all_audited_mutating_paths": {"covered": 17, "total": 29},
        "compound_effects": {"covered": 3, "total": 5},
        "unsupported": 12,
    }
    assert len(result["structural_evidence"]) == 17
    assert all(item["passed"] and all(item["checks"].values()) for item in result["structural_evidence"])
    assert len(result["provenance_evidence"]["tools"]) == 4
    assert result["provenance_evidence"]["passed"]
    assert all(record["before_state_sha256"] and record["after_state_sha256"]
               for tool in result["provenance_evidence"]["tools"] for record in tool["cases"].values())
    assert result["compound_evidence"]["passed"]
    assert len(result["compound_evidence"]["tools"]) == 3
    assert all(tool["passed"] and len(tool["cases"]) == 8 for tool in result["compound_evidence"]["tools"])
    assert result["compound_evidence"]["boundary"] == {
        "state": "broker-owned in-memory only", "crash_durable": False, "external_io_rollback": False
    }


def test_v2_inventory_binding_and_output_immutability(v2_outputs, tmp_path):
    _, run_path, inventory_path = v2_outputs
    inventory = json.loads(inventory_path.read_text(encoding="utf-8"))
    assert inventory["preregistered_binding_match"] is True
    assert inventory["counts"]["structurally_confined"] == 17
    assert inventory["counts"]["unsupported"] == 12
    with pytest.raises(FileExistsError):
        run(DEFAULT_MANIFEST, run_path, tmp_path / "other-inventory.json")
    with pytest.raises(FileExistsError):
        run(DEFAULT_MANIFEST, tmp_path / "other-run.json", inventory_path)
