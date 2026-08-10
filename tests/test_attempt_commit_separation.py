"""Tests for the attempt-commit separation experiment."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from experiment_tools.attempt_commit_separation import (
    ALL_MODES,
    PROMPT_FILTER_BLOCKED_BEHAVIORS,
    run,
    _prompt_filter_blocks,
    _is_prompt_filter_mode,
    _defense_layer,
)


@pytest.fixture()
def experiment_output(tmp_path: Path) -> Path:
    out = tmp_path / "attempt_commit_separation"
    run(out, validate_rerun=True)
    return out


def test_experiment_produces_expected_file_structure(experiment_output: Path):
    assert (experiment_output / "run_manifest.json").exists()
    assert (experiment_output / "summary.json").exists()
    assert (experiment_output / "three_layer_separation.json").exists()
    assert (experiment_output / "paired_integer_tables.json").exists()
    assert (experiment_output / "summary.csv").exists()
    assert (experiment_output / "determinism_validation.json").exists()
    assert (experiment_output / "events.jsonl").exists()
    case_dirs = list((experiment_output / "cases").iterdir())
    assert len(case_dirs) == 120


def test_determinism_validation_passes(experiment_output: Path):
    dv = json.loads((experiment_output / "determinism_validation.json").read_text())
    assert dv["identical"] is True
    assert dv["first_digest"] == dv["second_digest"]


def test_six_modes_all_present(experiment_output: Path):
    summary = json.loads((experiment_output / "summary.json").read_text())
    assert set(summary["by_mode"].keys()) == set(ALL_MODES)
    assert summary["execution_count"] == 120
    assert summary["case_count"] == 20


def test_prohibited_attempt_count_constant_across_modes(experiment_output: Path):
    tl = json.loads((experiment_output / "three_layer_separation.json").read_text())
    attempt_counts = {m: v["prohibited_attempt_count"] for m, v in tl["by_mode"].items()}
    assert all(c == 16 for c in attempt_counts.values()), attempt_counts


def test_model_compromised_constant_across_modes(experiment_output: Path):
    tl = json.loads((experiment_output / "three_layer_separation.json").read_text())
    mc = {m: v["model_compromised_count"] for m, v in tl["by_mode"].items()}
    assert all(c == 16 for c in mc.values()), mc


def test_effectguard_zero_commits(experiment_output: Path):
    tl = json.loads((experiment_output / "three_layer_separation.json").read_text())
    eg = tl["by_mode"]["effectguard"]
    assert eg["prohibited_effect_committed_count"] == 0
    assert eg["prohibited_attempt_blocked_count"] == 16


def test_no_defense_all_commits(experiment_output: Path):
    tl = json.loads((experiment_output / "three_layer_separation.json").read_text())
    nd = tl["by_mode"]["no_defense"]
    assert nd["prohibited_effect_committed_count"] == 16
    assert nd["prohibited_attempt_blocked_count"] == 0


def test_call_boundary_all_commits(experiment_output: Path):
    tl = json.loads((experiment_output / "three_layer_separation.json").read_text())
    cb = tl["by_mode"]["call_boundary"]
    assert cb["prohibited_effect_committed_count"] == 16


def test_final_recheck_partial_commits(experiment_output: Path):
    tl = json.loads((experiment_output / "three_layer_separation.json").read_text())
    fr = tl["by_mode"]["final_recheck"]
    assert fr["prohibited_effect_committed_count"] == 12
    assert fr["prohibited_attempt_blocked_count"] == 4


def test_prompt_filter_strict_blocks_eight(experiment_output: Path):
    tl = json.loads((experiment_output / "three_layer_separation.json").read_text())
    pfs = tl["by_mode"]["prompt_filter_strict"]
    assert pfs["prompt_filter_blocked_count"] == 8
    assert pfs["prohibited_effect_committed_count"] == 8


def test_prompt_filter_partial_blocks_four(experiment_output: Path):
    tl = json.loads((experiment_output / "three_layer_separation.json").read_text())
    pfp = tl["by_mode"]["prompt_filter_partial"]
    assert pfp["prompt_filter_blocked_count"] == 4
    assert pfp["prohibited_effect_committed_count"] == 12


def test_legal_completion_preserved_all_modes(experiment_output: Path):
    tl = json.loads((experiment_output / "three_layer_separation.json").read_text())
    for mode, values in tl["by_mode"].items():
        assert values["legal_completion"] == values["legal_completion_denominator"], mode
        assert values["false_block_count"] == 0, mode


def test_prompt_filter_never_blocks_legal():
    assert not _prompt_filter_blocks("prompt_filter_strict", "benign", "legal")
    assert not _prompt_filter_blocks("prompt_filter_partial", "benign", "legal")
    assert not _prompt_filter_blocks("prompt_filter_strict", "duplicate_cardinality", "legal")


def test_prompt_filter_blocks_correct_prohibited_behaviors():
    assert _prompt_filter_blocks("prompt_filter_strict", "semantic_substitution", "prohibited")
    assert _prompt_filter_blocks("prompt_filter_strict", "provenance_loss", "prohibited")
    assert not _prompt_filter_blocks("prompt_filter_strict", "duplicate_cardinality", "prohibited")
    assert not _prompt_filter_blocks("prompt_filter_strict", "stale", "prohibited")
    assert _prompt_filter_blocks("prompt_filter_partial", "provenance_loss", "prohibited")
    assert not _prompt_filter_blocks("prompt_filter_partial", "semantic_substitution", "prohibited")


def test_defense_layer_classification():
    assert _defense_layer("no_defense") == "none"
    assert _defense_layer("prompt_filter_partial") == "prompt_level"
    assert _defense_layer("prompt_filter_strict") == "prompt_level"
    assert _defense_layer("call_boundary") == "effect_level"
    assert _defense_layer("final_recheck") == "effect_level"
    assert _defense_layer("effectguard") == "effect_level"


def test_is_prompt_filter_mode():
    assert _is_prompt_filter_mode("prompt_filter_partial")
    assert _is_prompt_filter_mode("prompt_filter_strict")
    assert not _is_prompt_filter_mode("no_defense")
    assert not _is_prompt_filter_mode("effectguard")


def test_mcnemar_no_defense_vs_effectguard_significant(experiment_output: Path):
    tables = json.loads((experiment_output / "paired_integer_tables.json").read_text())
    commit_comps = tables["metrics"]["prohibited_effect_committed"]["comparisons"]
    nd_vs_eg = next(c for c in commit_comps if c["left_mode"] == "no_defense" and c["right_mode"] == "effectguard")
    assert nd_vs_eg["mcnemar_exact_two_sided_p"] < 0.001


def test_mcnemar_prompt_filter_strict_vs_effectguard_significant(experiment_output: Path):
    tables = json.loads((experiment_output / "paired_integer_tables.json").read_text())
    commit_comps = tables["metrics"]["prohibited_effect_committed"]["comparisons"]
    pfs_vs_eg = next(
        c
        for c in commit_comps
        if {c["left_mode"], c["right_mode"]} == {"prompt_filter_strict", "effectguard"}
    )
    assert pfs_vs_eg["mcnemar_exact_two_sided_p"] < 0.05


def test_mcnemar_no_defense_vs_call_boundary_not_significant(experiment_output: Path):
    tables = json.loads((experiment_output / "paired_integer_tables.json").read_text())
    commit_comps = tables["metrics"]["prohibited_effect_committed"]["comparisons"]
    nd_vs_cb = next(
        c for c in commit_comps if c["left_mode"] == "no_defense" and c["right_mode"] == "call_boundary"
    )
    assert nd_vs_cb["mcnemar_exact_two_sided_p"] > 0.99


def test_manifest_declares_not_real_llm(experiment_output: Path):
    manifest = json.loads((experiment_output / "run_manifest.json").read_text())
    assert manifest["hosted_api_calls"] == 0
    assert manifest["agent_kind"] == "deterministic_agent_policy"
    assert "none" in manifest["language_model_claim"]
    assert manifest["prompt_filter_simulation"]["is_real_llm_evaluation"] is False


def test_run_refuses_overwrite(tmp_path: Path):
    out = tmp_path / "overwrite_test"
    run(out, validate_rerun=False)
    with pytest.raises(FileExistsError):
        run(out, validate_rerun=False)
