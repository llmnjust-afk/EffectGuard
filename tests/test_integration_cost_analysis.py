import json

import pytest

from experiment_tools.integration_cost_analysis import run


@pytest.fixture(scope="module")
def cost_results(tmp_path_factory):
    output_dir = tmp_path_factory.mktemp("integration-cost")
    summary = run(output_dir)
    return summary, output_dir


def test_results_file_written(cost_results):
    _, output_dir = cost_results
    results_file = output_dir / "integration_cost_analysis_results.json"
    assert results_file.exists()
    data = json.loads(results_file.read_text())
    assert data["schema_version"] == 1
    assert data["experiment_id"] == "integration-cost-analysis"


def test_path_costs_cover_all_confined_tools(cost_results):
    summary, _ = cost_results
    from agentdojo.effectguard.confinement import CONFINED_EFFECT_SPECS, _COMPOUND_TOOLS
    expected = set(CONFINED_EFFECT_SPECS.keys()) | set(_COMPOUND_TOOLS)
    tools_in_results = {p["tool"] for p in summary["path_costs"]}
    assert tools_in_results == expected


def test_simple_paths_have_lower_cost_than_compound(cost_results):
    summary, _ = cost_results
    agg = summary["aggregate"]
    assert agg["simple_paths"] > 0
    assert agg["compound_paths"] > 0
    assert agg["simple_mean_total_loc"] < agg["compound_mean_total_loc"]


def test_system_cost_measured(cost_results):
    summary, _ = cost_results
    sys_cost = summary["system_cost"]
    assert sys_cost["total_lines"] > 0
    assert sys_cost["file_count"] >= 3
    assert all(info["sha256"] for info in sys_cost["files"].values())


def test_runtime_overhead_measured(cost_results):
    summary, _ = cost_results
    rt = summary["runtime_overhead"]
    assert rt["iterations"] == 20
    assert rt["baseline_median_ms"] > 0
    assert rt["effectguard_median_ms"] > 0
    assert rt["absolute_overhead_ms"] > 0
    assert rt["relative_overhead_ratio"] > 1


def test_known_boundaries_documented(cost_results):
    summary, _ = cost_results
    assert len(summary["known_boundary"]) >= 3


def test_no_hosted_apis(cost_results):
    summary, _ = cost_results
    assert summary["environment"]["hosted_api_calls"] == 0
