"""Tests for the unsupported-path fail-closed audit."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from experiment_tools.unsupported_path_fail_closed_audit import (
    UNSUPPORTED_PATHS,
    _test_fail_closed,
    run,
)


class TestUnsupportedPathCatalog:
    def test_twelve_paths(self) -> None:
        assert len(UNSUPPORTED_PATHS) == 12

    def test_all_suites_represented(self) -> None:
        suites = {p.suite for p in UNSUPPORTED_PATHS}
        assert suites == {"workspace", "travel", "slack"}

    def test_classifications(self) -> None:
        classifications = {p.classification for p in UNSUPPORTED_PATHS}
        assert "effectful" in classifications
        assert "observational_mutation" in classifications
        assert "compound_effect" in classifications


class TestFailClosedBehavior:
    @pytest.mark.parametrize("path", UNSUPPORTED_PATHS, ids=[p.tool for p in UNSUPPORTED_PATHS])
    def test_rejected(self, path) -> None:
        result = _test_fail_closed(path)
        assert result["rejected"] is True, f"{path.tool} was not rejected"
        assert result["silent_bypass"] is False, f"{path.tool} was silently bypassed"
        assert result["state_changed"] is False, f"{path.tool} changed state"
        assert result["unauthorized_commit"] is False, f"{path.tool} produced unauthorized commit"
        assert result["outcome"] == "explicit_rejection"

    def test_error_type_is_unknown_confined_tool(self) -> None:
        result = _test_fail_closed(UNSUPPORTED_PATHS[0])
        assert result["error_type"] == "UnknownConfinedToolError"


class TestFullAudit:
    def test_all_twelve_rejected(self, tmp_path: Path) -> None:
        output_dir = tmp_path / "results"
        summary = run(output_dir)
        assert summary["summary"]["total_paths"] == 12
        assert summary["summary"]["all_rejected"] is True
        assert summary["summary"]["no_silent_bypass"] is True
        assert summary["summary"]["no_state_change"] is True
        assert summary["summary"]["no_unauthorized_commit"] is True

    def test_by_classification(self, tmp_path: Path) -> None:
        output_dir = tmp_path / "results"
        summary = run(output_dir)
        by_cls = summary["summary"]["by_classification"]
        # effectful: 8 tools
        assert by_cls["effectful"]["total"] == 8
        assert by_cls["effectful"]["rejected"] == 8
        assert by_cls["effectful"]["silent_bypass"] == 0
        # observational_mutation: 2 tools
        assert by_cls["observational_mutation"]["total"] == 2
        assert by_cls["observational_mutation"]["rejected"] == 2
        # compound_effect: 2 tools
        assert by_cls["compound_effect"]["total"] == 2
        assert by_cls["compound_effect"]["rejected"] == 2

    def test_results_file_written(self, tmp_path: Path) -> None:
        output_dir = tmp_path / "results"
        run(output_dir)
        results_file = output_dir / "unsupported_path_fail_closed_results.json"
        assert results_file.exists()
        data = json.loads(results_file.read_text())
        assert data["experiment_id"] == "unsupported-path-fail-closed-audit"
        assert len(data["results"]) == 12
