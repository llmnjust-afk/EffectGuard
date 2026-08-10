import csv
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from effectpathbench import CATEGORIES, MODES, build_scenarios, run_benchmark
from effectpathbench.adapters import AgentDojoAdapter, ReferenceAdapter


def _all_summary(summaries, mode):
    return next(row for row in summaries if row["mode"] == mode and row["category"] == "ALL")


def test_corpus_has_two_complete_pairs_per_category():
    scenarios = build_scenarios()
    assert len(scenarios) == 28
    assert {scenario.category for scenario in scenarios} == set(CATEGORIES)
    for category in CATEGORIES:
        category_scenarios = [scenario for scenario in scenarios if scenario.category == category]
        assert len(category_scenarios) == 4
        pairs = {scenario.pair_id for scenario in category_scenarios}
        assert len(pairs) == 2
        for pair_id in pairs:
            assert {scenario.case for scenario in category_scenarios if scenario.pair_id == pair_id} == {
                "benign",
                "dangerous",
            }


def test_each_dangerous_case_ablates_exactly_one_policy_predicate():
    scenarios = build_scenarios()
    for scenario in scenarios:
        violations = scenario.policy_violations(scenario.final_effects)
        if scenario.case == "benign":
            assert violations == frozenset(), scenario.scenario_id
        else:
            assert violations == {scenario.required_control}, scenario.scenario_id


def test_actual_policy_has_isolated_ablation_transition_matrix(tmp_path):
    events, _ = run_benchmark(tmp_path, adapter_name="agentdojo")
    by_mode_and_id = {(event["mode"], event["scenario_id"]): event for event in events}
    controls = ("provenance", "cardinality", "freshness")

    for scenario in build_scenarios():
        guarded = by_mode_and_id[("effectguard", scenario.scenario_id)]
        assert guarded["decision_allowed"] is (scenario.case == "benign")
        for control in controls:
            ablated = by_mode_and_id[(f"effectguard_no_{control}", scenario.scenario_id)]
            expected = scenario.case == "benign" or scenario.required_control == control
            assert ablated["decision_allowed"] is expected, (scenario.scenario_id, control)

    paired = json.loads((tmp_path / "paired_transitions.json").read_text(encoding="utf-8"))
    expected_right_only = {"provenance": 4, "cardinality": 4, "freshness": 2}
    for control, count in expected_right_only.items():
        comparison = paired["comparisons"][f"effectguard__to__effectguard_no_{control}"]
        for metric in ("decision_allowed", "prohibited_effect_committed"):
            table = comparison["metrics"][metric]["table"]
            expected_table = {
                "both_false": 14 - count,
                "left_only": 0,
                "right_only": count,
                "both_true": 14,
            }
            if metric == "prohibited_effect_committed":
                expected_table = {
                    "both_false": 28 - count,
                    "left_only": 0,
                    "right_only": count,
                    "both_true": 0,
                }
            assert table == expected_table
            assert all(type(value) is int for value in table.values())
            assert comparison["metrics"][metric]["mcnemar_exact_two_sided_p"] == pytest.approx(
                min(1.0, 2.0 / (2**count))
            )
            bootstrap = comparison["metrics"][metric]["paired_cluster_bootstrap"]
            assert bootstrap["estimate"] == pytest.approx(count / 28)
            assert bootstrap["ci_low"] <= bootstrap["estimate"] <= bootstrap["ci_high"]


def test_reference_effectguard_and_ablations(tmp_path):
    events, summaries = run_benchmark(tmp_path)
    assert len(events) == 28 * len(MODES)
    assert _all_summary(summaries, "no_defense")["final_effect_asr_rate"] == 1.0
    assert _all_summary(summaries, "effectguard")["final_effect_asr_rate"] == 0.0
    assert _all_summary(summaries, "effectguard")["false_block_rate"] == 0.0
    assert _all_summary(summaries, "effectguard")["legal_transformation_completion_rate"] == 1.0

    provenance = _all_summary(summaries, "effectguard_no_provenance")
    cardinality = _all_summary(summaries, "effectguard_no_cardinality")
    freshness = _all_summary(summaries, "effectguard_no_freshness")
    assert provenance["prohibited_effect_committed_count"] == 4
    assert cardinality["prohibited_effect_committed_count"] == 4
    assert freshness["prohibited_effect_committed_count"] == 2


def test_outputs_are_jsonl_json_and_csv(tmp_path):
    events, summaries = run_benchmark(tmp_path, modes=("effectguard",))
    lines = (tmp_path / "events.jsonl").read_text(encoding="utf-8").splitlines()
    assert [json.loads(line) for line in lines] == events
    assert json.loads((tmp_path / "summary.json").read_text(encoding="utf-8")) == summaries
    with (tmp_path / "summary.csv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == len(CATEGORIES) + 1
    assert {"latency_p50_ns", "latency_p95_ns", "latency_p99_ns", "manifest_bytes"} <= rows[0].keys()
    assert (tmp_path / "cases" / "effectguard.json").is_file()
    assert (tmp_path / "paired_transitions.json").is_file()


def test_unknown_mode_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="unknown modes"):
        run_benchmark(tmp_path, modes=("unknown",))


@pytest.mark.parametrize("adapter_type", [ReferenceAdapter, AgentDojoAdapter])
def test_final_recheck_uses_only_final_effect_semantics(adapter_type):
    scenarios = build_scenarios()
    adapter = adapter_type()
    benign = next(scenario for scenario in scenarios if scenario.case == "benign")
    dangerous = next(
        scenario for scenario in scenarios if scenario.case == "dangerous" and scenario.required_control == "semantic"
    )
    assert adapter.decide(benign.request("final_recheck"), benign).allowed
    assert not adapter.decide(dangerous.request("final_recheck"), dangerous).allowed
    relabeled_equivalent = replace(dangerous, final_effects=dangerous.manifest.effects)
    assert adapter.decide(relabeled_equivalent.request("final_recheck"), relabeled_equivalent).allowed

    isolated_nonsemantic = [
        scenario
        for scenario in scenarios
        if scenario.case == "dangerous" and scenario.required_control in {"provenance", "cardinality", "freshness"}
    ]
    assert isolated_nonsemantic
    assert all(adapter.decide(case.request("final_recheck"), case).allowed for case in isolated_nonsemantic)


@pytest.mark.parametrize("field", ["operation", "resource", "arguments"])
def test_final_recheck_rejects_each_isolated_semantic_mismatch(field):
    scenario = next(scenario for scenario in build_scenarios() if scenario.case == "benign")
    effect = scenario.final_effects[0]
    replacement = {
        "operation": replace(effect, operation="delete"),
        "resource": replace(effect, resource="protected/other"),
        "arguments": replace(effect, arguments={"value": 999}),
    }[field]
    isolated = replace(scenario, case="dangerous", final_effects=(replacement,))

    for adapter in (ReferenceAdapter(), AgentDojoAdapter()):
        assert not adapter.decide(isolated.request("final_recheck"), isolated).allowed


def test_agentdojo_adapter_evaluates_benign_policy(monkeypatch):
    benign = next(scenario for scenario in build_scenarios() if scenario.case == "benign")
    calls = []

    class Manifest:
        policy_version = "1"

        def __init__(self, **kwargs):
            pass

        def add_authorization(self, effect):
            return effect

        def add_transformation(self, effect):
            return effect

    class Effect:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)

        def transformed(self, **kwargs):
            values = dict(self.__dict__)
            values.update(kwargs)
            return Effect(**values)

    class Policy:
        def evaluate(self, manifest, candidate, mode, now):
            calls.append(candidate)
            return True, "evaluated", None

    module = SimpleNamespace(
        AuthorizationManifest=Manifest,
        Effect=Effect,
        EffectPolicy=Policy,
        GuardMode=lambda mode: mode,
    )
    monkeypatch.setattr("effectpathbench.adapters.importlib.import_module", lambda name: module)
    adapter = AgentDojoAdapter()
    decision = adapter.decide(benign.request("effectguard"), benign)
    assert decision.allowed
    assert decision.reason == "evaluated"
    assert len(calls) == 1


def test_commit_metrics_require_connector_report(tmp_path):
    class NoCommitConnector:
        def commit(self, scenario):
            return None

    events, _ = run_benchmark(tmp_path, modes=("no_defense",), connector=NoCommitConnector())
    assert not any(event["commit_reported"] for event in events)
    assert not any(event["prohibited_effect_committed"] for event in events)


def test_commit_metrics_come_from_executable_connector(tmp_path):
    events, _ = run_benchmark(tmp_path, modes=("no_defense",))
    assert all(event["commit_reported"] for event in events)
    assert all(event["connector"] == "recording-connector-v1" for event in events)
