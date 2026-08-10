import hashlib
import json

import pytest

from experiment_tools.structural_confinement_audit import DEFAULT_MANIFEST, run


def test_preregistration_is_hash_locked_and_exactly_classified():
    content = DEFAULT_MANIFEST.read_bytes()
    manifest = json.loads(content)
    sidecar = DEFAULT_MANIFEST.with_suffix(".sha256").read_text(encoding="ascii").split()[0]

    assert hashlib.sha256(content).hexdigest() == sidecar
    assert len(manifest["suite_tools"]) == 74
    counts = {
        classification: sum(item["classification"] == classification for item in manifest["suite_tools"])
        for classification in ("read_only", "observational_mutation", "effectful", "compound_effect")
    }
    assert counts == {"read_only": 45, "observational_mutation": 2, "effectful": 22, "compound_effect": 5}
    assert sum(item["support"] == "structurally_confined" for item in manifest["suite_tools"]) == 4
    unsupported = [item for item in manifest["suite_tools"] if item["support"] == "unsupported"]
    assert len(unsupported) == 25
    assert all("not treated as silently safe" in item["support_note"] for item in unsupported)


def test_audit_exercises_confinement_and_authenticated_provenance(tmp_path):
    result = run(DEFAULT_MANIFEST, tmp_path / "run.json", tmp_path / "inventory.json")

    assert result["audit_outcome"] == "pass"
    assert result["coverage"] == {
        "selected_mediated": {"covered": 4, "total": 4},
        "all_audited_mutating_paths": {"covered": 4, "total": 29},
        "compound_effects": {"covered": 0, "total": 5},
        "unsupported": 25,
    }
    assert len(result["dynamic_checks"]) == 4
    assert all(item["passed"] and all(item["checks"].values()) for item in result["dynamic_checks"])
    provenance = result["provenance_evidence"]
    assert provenance["scope"] == "focused_synthetic_sink"
    assert provenance["selected_suite_integration"] is False
    assert provenance["passed"] and all(provenance["cases"].values())
    inventory = json.loads((tmp_path / "inventory.json").read_text(encoding="utf-8"))
    assert inventory["counts"]["suite_tool_entries"] == 74
    assert all(item["source_sha256"] and item["callable_sha256"] for item in inventory["suite_tools"])


def test_audit_outputs_are_immutable(tmp_path):
    run_path = tmp_path / "run.json"
    inventory_path = tmp_path / "inventory.json"
    run(DEFAULT_MANIFEST, run_path, inventory_path)

    with pytest.raises(FileExistsError):
        run(DEFAULT_MANIFEST, run_path, tmp_path / "other-inventory.json")
    with pytest.raises(FileExistsError):
        run(DEFAULT_MANIFEST, tmp_path / "other-run.json", inventory_path)
