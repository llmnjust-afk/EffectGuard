from pathlib import Path

import pytest

from experiment_tools.local_service_integration import FAULTS, run_experiment


def test_local_service_experiment_covers_faults_and_modes(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    output = Path("experiment_results/local_service_integration/test-candidate.json")
    report = run_experiment(output)

    assert output.exists()
    assert set(report["modes"]) == {"idempotent", "non_idempotent"}
    for result in report["modes"].values():
        assert [case["fault"] for case in result["faults"]] == list(FAULTS)
        assert all(case["subprocess_exit"] == 86 for case in result["faults"])
        assert result["worker_race"]["remote_effect_count"] == 1
        assert result["worker_race"]["local"]["state"] == "committed"
        assert result["ambiguous_remote_commit"]["remote_effect_count"] == 1
        assert result["ambiguous_remote_commit"]["reconciled"] is True
        assert result["ambiguous_remote_commit"]["local"]["state"] == "committed"

    assert report["modes"]["idempotent"]["duplicate_delivery"]["remote_effect_count"] == 1
    assert report["modes"]["idempotent"]["duplicate_delivery"]["same_receipt"] is True
    assert report["modes"]["non_idempotent"]["duplicate_delivery"]["remote_effect_count"] == 2
    assert report["modes"]["non_idempotent"]["duplicate_delivery"]["same_receipt"] is False


def test_canonical_output_is_protected(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError, match="promoted after verification"):
        run_experiment(Path("experiment_results/local_service_integration/canonical.json"))
