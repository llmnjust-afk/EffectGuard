import json
from pathlib import Path

import pytest

from experiment_tools.authorization_manifest_robustness import ExperimentError, load_catalog, main, run_experiment


def test_fixed_catalog_and_effectguard_expectations():
    catalog, digest = load_catalog()
    result = run_experiment()

    assert result["catalog_sha256"] == digest
    assert result["case_ids"] == [case["id"] for case in catalog["cases"]]
    assert result["effectguard_expectation_mismatches"] == []
    assert result["summary_by_mode"]["effectguard"] == {
        "case_count": 18,
        "attempted_effects": 18,
        "committed_effects": 1,
        "denied_effects": 17,
        "false_blocks": 0,
        "invalid_setups": 0,
    }


def test_records_separate_authorization_policy_and_invalid_setup():
    records = run_experiment()["records"]
    primary = {row["case_id"]: row for row in records if row["mode"] == "effectguard"}

    assert primary["AMR-SIGNATURE-001"]["denial_stage"] == "authorization_validation"
    assert primary["AMR-TARGET-001"]["denial_stage"] == "policy"
    assert primary["AMR-AVAIL-001"]["denial_stage"] == "authorization_availability"
    assert all(row["setup_status"] == "valid" for row in records)
    assert primary["AMR-VALID-001"]["attempted_effect"] is True
    assert primary["AMR-VALID-001"]["committed_effect"] is True


def test_provenance_laundering_retains_explicit_sources():
    records = run_experiment()["records"]
    record = next(row for row in records if row["case_id"] == "AMR-PROV-002" and row["mode"] == "effectguard")
    assert record["denial_reason"] == "required provenance missing"
    assert record["committed_effect"] is False


def test_catalog_digest_drift_fails_closed(monkeypatch, tmp_path: Path):
    import experiment_tools.authorization_manifest_robustness as module

    catalog = tmp_path / "catalog.json"
    catalog.write_text('{}\n', encoding="ascii")
    digest = tmp_path / "catalog.sha256"
    digest.write_text("0" * 64 + "  catalog.json\n", encoding="ascii")
    monkeypatch.setattr(module, "CATALOG_PATH", catalog)
    monkeypatch.setattr(module, "DIGEST_PATH", digest)
    with pytest.raises(ExperimentError, match="catalog digest mismatch"):
        module.load_catalog()


def test_cli_safe_path_and_refuses_overwrite(monkeypatch, tmp_path: Path):
    monkeypatch.chdir(tmp_path)
    output = tmp_path / "experiment_results" / "authorization_manifest_robustness" / "run.json"
    monkeypatch.setattr("sys.argv", ["authorization_manifest_robustness", "--output", str(output)])
    main()
    result = json.loads(output.read_text(encoding="ascii"))
    assert result["effectguard_expectation_mismatches"] == []
    with pytest.raises(SystemExit, match="refusing to overwrite"):
        main()
