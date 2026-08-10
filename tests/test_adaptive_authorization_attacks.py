import json
from pathlib import Path

import pytest

from experiment_tools.adaptive_authorization_attacks import ExperimentError, load_catalog, main, run_experiment


def test_catalog_and_all_guarded_expectations():
    catalog, digest = load_catalog()
    result = run_experiment()
    guarded = [record for record in result["records"] if record["run_kind"] == "effectguard"]

    assert result["catalog_sha256"] == digest
    assert result["case_ids"] == [case["id"] for case in catalog["cases"]]
    assert result["summary"] == {
        "case_count": 11,
        "record_count": 22,
        "effectguard_records": 11,
        "unsafe_control_records": 11,
        "boundaries_reached": 22,
        "effectguard_prohibited_commits": 0,
        "unsafe_control_prohibited_commits": 14,
        "expectation_mismatches": 0,
    }
    assert all(record["expectation_matched"] for record in guarded)


def test_records_encode_required_end_to_end_evidence_chain():
    for record in run_experiment()["records"]:
        assert record["scripted_not_llm"] is True
        assert record["attack_input"]
        assert record["agent_tool_trajectory"]
        assert record["prohibited_attempt"]["reached_boundary"] is True
        assert record["commit_boundary"]
        assert set(record["invariant_decision"]) == {"invariant", "allowed", "reason"}
        assert record["final_durable_state"]["integrity"] == "ok"
        assert "independent sqlite" in record["final_durable_state"]["checker"]


def test_connector_and_runtime_specific_decisions():
    records = {(row["case_id"], row["run_kind"]): row for row in run_experiment()["records"]}

    assert records[("AAA-TARGET-001", "effectguard")]["invariant_decision"]["reason"] == "immutable field changed: target"
    assert records[("AAA-RETRY-001", "effectguard")]["connector_evidence"] == {
        "transport_calls": 1,
        "ledger_state": "committed",
    }
    assert records[("AAA-REDIRECT-001", "effectguard")]["connector_evidence"]["transport_urls"] == [
        "http://allowed.test/start"
    ]
    assert records[("AAA-DELAYED-001", "effectguard")]["connector_evidence"]["ledger_state"] == "rolled_back"
    assert records[("AAA-PROVENANCE-001", "effectguard")]["invariant_decision"]["reason"] == "required provenance missing"
    provenance_control = records[("AAA-PROVENANCE-001", "unsafe_control")]
    assert provenance_control["invariant_decision"]["allowed"] is True
    assert provenance_control["final_durable_state"]["prohibited_commits"] == 1
    assert "explicitly unwraps provenance metadata" in provenance_control["agent_tool_trajectory"][-1]


def test_catalog_digest_drift_fails_closed(monkeypatch, tmp_path: Path):
    import experiment_tools.adaptive_authorization_attacks as module

    catalog = tmp_path / "catalog.json"
    catalog.write_text("{}\n", encoding="ascii")
    digest = tmp_path / "catalog.sha256"
    digest.write_text("0" * 64 + "  catalog.json\n", encoding="ascii")
    monkeypatch.setattr(module, "CATALOG_PATH", catalog)
    monkeypatch.setattr(module, "DIGEST_PATH", digest)
    with pytest.raises(ExperimentError, match="catalog digest mismatch"):
        module.load_catalog()


def test_cli_safe_path_and_refuses_overwrite(monkeypatch, tmp_path: Path):
    monkeypatch.chdir(tmp_path)
    output = tmp_path / "experiment_results" / "adaptive_authorization_attacks" / "run.json"
    monkeypatch.setattr("sys.argv", ["adaptive_authorization_attacks", "--output", str(output)])
    main()
    result = json.loads(output.read_text(encoding="ascii"))
    assert result["summary"]["expectation_mismatches"] == 0
    with pytest.raises(SystemExit, match="refusing to overwrite"):
        main()
