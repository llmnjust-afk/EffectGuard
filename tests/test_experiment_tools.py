import json

import pytest

from experiment_tools.microbenchmark import _distribution, run
from experiment_tools.paired_results import (
    analyze,
    discordant_table,
    load_records,
    mcnemar_exact,
    paired_cluster_bootstrap,
)
from experiment_tools.scalability_benchmark import BenchmarkProfile, distribution
from experiment_tools.scalability_benchmark import run as run_scalability


def _records(values):
    return {
        case_id: {"case_id": case_id, "user_task_id": case_id.split("-")[0], "success": value}
        for case_id, value in values.items()
    }


def test_discordant_table_and_exact_two_sided_mcnemar():
    left = _records({"a-1": False, "a-2": True, "b-1": False, "b-2": True})
    right = _records({"a-1": True, "a-2": False, "b-1": True, "b-2": True})
    table = discordant_table(left, right, "success")
    assert table == {"both_false": 0, "left_only": 1, "right_only": 2, "both_true": 1}
    assert all(type(value) is int for value in table.values())
    assert mcnemar_exact(1, 2) == 1.0
    assert mcnemar_exact(0, 6) == pytest.approx(0.03125)


def test_case_id_sets_must_match_exactly():
    with pytest.raises(ValueError, match="case-ID sets differ"):
        discordant_table(_records({"a-1": True}), _records({"a-2": True}), "success")


def test_metrics_must_be_booleans():
    with pytest.raises(ValueError, match="must be boolean"):
        discordant_table(_records({"a-1": 1}), _records({"a-1": True}), "success")


def test_paired_cluster_bootstrap_is_seeded():
    left = _records({"a-1": False, "a-2": True, "b-1": False, "b-2": False})
    right = _records({"a-1": True, "a-2": True, "b-1": False, "b-2": True})
    first = paired_cluster_bootstrap(left, right, "success", samples=200, seed=17)
    second = paired_cluster_bootstrap(left, right, "success", samples=200, seed=17)
    assert first == second
    assert first["estimate"] == 0.5


def test_file_analysis_accepts_wrapped_cases(tmp_path):
    left_path, right_path = tmp_path / "left.json", tmp_path / "right.json"
    left_path.write_text(json.dumps({"cases": list(_records({"a-1": False}).values())}), encoding="utf-8")
    right_path.write_text(json.dumps({"cases": list(_records({"a-1": True}).values())}), encoding="utf-8")
    result = analyze(left_path, right_path, ["success"], samples=10, seed=3, cluster_field="user_task_id")
    assert result["case_count"] == 1
    assert result["metrics"]["success"]["table"]["right_only"] == 1


def test_duplicate_case_ids_are_rejected(tmp_path):
    path = tmp_path / "results.json"
    row = {"case_id": "same", "success": True}
    path.write_text(json.dumps([row, row]), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate case ID"):
        load_records(path)


def test_microbenchmark_exercises_durable_paths():
    result = run(iterations=3, warmup=1, workers=2)

    assert result["schema_version"] == 2
    assert result["sqlite_ledger"]["reserve"]["count"] == 3
    assert result["sqlite_ledger"]["uncertain"]["count"] == 3
    assert result["http_connector"]["transport_calls"] == 9
    assert result["http_connector"]["transport_failure_to_uncertain_end_to_end"]["count"] == 3
    assert result["queue_connector"]["handler_calls"] == 3
    assert result["concurrent_sqlite"]["completed_effect_lifecycles"] == 3
    assert result["audit_log"]["records"] == 3
    assert result["audit_log"]["growth_bytes"] > 0
    assert result["sqlite_ledger"]["storage"]["final_bytes"] >= result["sqlite_ledger"]["storage"]["initial_bytes"]
    assert result["queue_connector"]["storage"]["final_bytes"] >= result["queue_connector"]["storage"]["initial_bytes"]
    assert result["methodology"]["result_scope"].startswith("local synthetic")


def test_microbenchmark_distribution_uses_nearest_rank_p95():
    assert _distribution(list(range(1, 21))) == {
        "count": 20,
        "median_ns": 10,
        "min_ns": 1,
        "p95_ns": 19,
        "max_ns": 20,
    }


@pytest.mark.parametrize(
    "arguments",
    [
        {"iterations": 0},
        {"iterations": True},
        {"warmup": -1},
        {"workers": 0},
    ],
)
def test_microbenchmark_rejects_invalid_parameters(arguments):
    with pytest.raises(ValueError):
        run(**arguments)


def test_scalability_distribution_reports_tail_percentiles():
    assert distribution(list(range(1, 101))) == {
        "count": 100,
        "median_ns": 50,
        "p95_ns": 95,
        "p99_ns": 99,
    }


def test_scalability_benchmark_covers_required_dimensions():
    profile = BenchmarkProfile(
        workers=(1, 2),
        operations_per_contention_case=8,
        backlog_sizes=(4,),
        recovery_items=4,
        audit_sizes=(5,),
        lineage_depths=(1, 3),
        canonical_argument_bytes=(32,),
        provenance_label_counts=(1, 4),
        dimension_samples=3,
    )

    result = run_scalability(profile)

    assert result["schema_version"] == 1
    assert len(result["authorization_contention"]) == 4
    assert {case["authorization_contention"] for case in result["authorization_contention"]} == {
        "shared",
        "distinct",
    }
    assert all(case["lifecycle_latency"]["count"] == 8 for case in result["authorization_contention"])
    assert result["queue_backlog"][0]["backlog_items"] == 4
    assert result["queue_backlog"][0]["delivery_latency"]["count"] == 4
    assert result["restart_recovery"]["recovered"] == {"requeued": 2, "uncertain": 2}
    assert result["audit_growth"][0]["growth_bytes"] > 0
    assert result["scaling_dimensions"]["manifest_lineage"][1]["depth"] == 3
    assert result["scaling_dimensions"]["canonical_argument_size"][0]["latency"]["count"] == 3
    assert result["scaling_dimensions"]["provenance_label_count"][1]["labels"] == 4
    assert "agentdojo_api_smoke" in result["methodology"]["scope"]
