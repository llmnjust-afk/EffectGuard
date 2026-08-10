import json

import pytest

from experiment_tools.durable_compound_crash import (
    COMPOUND_CONFIGS,
    CRASH_SCENARIOS,
    run,
)


@pytest.fixture(scope="module")
def crash_results(tmp_path_factory):
    output_dir = tmp_path_factory.mktemp("durable-compound-crash")
    summary = run(output_dir)
    return summary, output_dir


def test_crash_matrix_covers_all_compound_tools_and_scenarios(crash_results):
    summary, _ = crash_results
    tools = {c.tool for c in COMPOUND_CONFIGS}
    scenarios = set(CRASH_SCENARIOS)
    for tool in tools:
        for scenario in scenarios:
            matches = [r for r in summary["results"] if r["tool"] == tool and r["scenario"] == scenario]
            assert len(matches) == 1, f"missing {scenario} for {tool}"


def test_all_state_consistent_after_crash(crash_results):
    summary, _ = crash_results
    assert summary["summary"]["all_state_consistent"] is True


def test_no_partial_compound_state(crash_results):
    summary, _ = crash_results
    assert summary["summary"]["no_partial_compound"] is True


def test_worker_crash_leaves_state_unchanged(crash_results):
    summary, _ = crash_results
    worker_results = [r for r in summary["results"] if r["scenario"] == "worker_process_killed"]
    assert len(worker_results) == 3
    for r in worker_results:
        assert r["error_type"] is not None
        assert r["state_consistent"] is True
        assert r["outcome"] == "state_unchanged_after_recovery"
        assert r["broker_recovered"] is True


def test_commit_failure_rolls_back_and_aborts(crash_results):
    summary, _ = crash_results
    commit_results = [r for r in summary["results"] if r["scenario"] == "commit_many_failure"]
    assert len(commit_results) == 3
    for r in commit_results:
        assert r["error_type"] == "RuntimeError"
        assert r["state_consistent"] is True
        assert r["rollback_observed"] is True
        assert r["abort_observed"] is True
        assert r["outcome"] == "rolled_back_and_aborted"


def test_finalize_failure_commits_then_fail_closes(crash_results):
    summary, _ = crash_results
    finalize_results = [r for r in summary["results"] if r["scenario"] == "finalize_failure"]
    assert len(finalize_results) == 3
    for r in finalize_results:
        assert r["error_type"] == "ConnectionError"
        assert r["commit_observed"] is True
        assert r["broker_fail_closed"] is True
        assert r["state_consistent"] is True
        assert r["outcome"] == "committed_then_fail_closed_in_memory_state_lost"


def test_results_file_written(crash_results):
    _, output_dir = crash_results
    results_file = output_dir / "durable_compound_crash_results.json"
    assert results_file.exists()
    data = json.loads(results_file.read_text())
    assert data["schema_version"] == 1
    assert data["experiment_id"] == "durable-compound-crash-matrix"
    assert len(data["results"]) == 9


def test_no_hosted_apis_called(crash_results):
    summary, _ = crash_results
    assert summary["environment"]["hosted_api_calls"] == 0


def test_known_boundaries_documented(crash_results):
    summary, _ = crash_results
    assert len(summary["known_boundary"]) >= 3
    assert any("in-memory" in b for b in summary["known_boundary"])
    assert any("External I/O" in b for b in summary["known_boundary"])
    assert any("persistent-storage" in b for b in summary["known_boundary"])
