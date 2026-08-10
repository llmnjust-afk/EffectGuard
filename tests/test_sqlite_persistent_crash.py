"""Tests for the SQLite persistent-storage crash durability experiment."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path

import pytest

from experiment_tools.sqlite_persistent_crash import (
    CANCEL_EVENT,
    COMPOUND_CONFIGS,
    CREATE_EVENT,
    CRASH_POINTS,
    RESCHEDULE_EVENT,
    SINGLE_TX,
    SEPARATE_TX,
    TX_MODES,
    _inspect_state,
    _init_db,
    _seed_db,
    _run_single_test,
    run,
)


# ---------------------------------------------------------------------------
# Schema / state helpers
# ---------------------------------------------------------------------------

class TestSchemaAndState:
    def test_init_creates_tables(self, tmp_path: Path) -> None:
        db = str(tmp_path / "test.db")
        _init_db(db)
        state = _inspect_state(db)
        assert state == {"calendar_events": [], "emails": []}

    def test_seed_inserts_event(self, tmp_path: Path) -> None:
        db = str(tmp_path / "test.db")
        _init_db(db)
        _seed_db(db, CANCEL_EVENT)
        state = _inspect_state(db)
        assert len(state["calendar_events"]) == 1
        assert state["calendar_events"][0][0] == "evt-1"
        assert state["calendar_events"][0][7] == "confirmed"
        assert state["emails"] == []

    def test_no_seed_for_create(self, tmp_path: Path) -> None:
        db = str(tmp_path / "test.db")
        _init_db(db)
        _seed_db(db, CREATE_EVENT)
        state = _inspect_state(db)
        assert state["calendar_events"] == []
        assert state["emails"] == []


# ---------------------------------------------------------------------------
# No-crash control: both transaction modes should commit all children
# ---------------------------------------------------------------------------

class TestNoCrashControl:
    @pytest.mark.parametrize("config", COMPOUND_CONFIGS, ids=[c.crash_label for c in COMPOUND_CONFIGS])
    @pytest.mark.parametrize("tx_mode", TX_MODES)
    def test_no_crash_completes(self, config, tx_mode, tmp_path: Path) -> None:
        result = _run_single_test(config, "no_crash", tx_mode, str(tmp_path))
        assert result["is_post_commit_state"] is True
        assert result["partial_compound"] is False
        assert result["state_consistent"] is True
        assert result["worker_crashed"] is False
        assert result["outcome"] == "complete"


# ---------------------------------------------------------------------------
# Single-transaction mode: all crash points should be atomic
# ---------------------------------------------------------------------------

class TestSingleTransactionAtomicity:
    @pytest.mark.parametrize("config", COMPOUND_CONFIGS, ids=[c.crash_label for c in COMPOUND_CONFIGS])
    @pytest.mark.parametrize("crash_point", [cp for cp in CRASH_POINTS if cp != "no_crash"])
    def test_no_partial_compound(self, config, crash_point, tmp_path: Path) -> None:
        result = _run_single_test(config, crash_point, SINGLE_TX, str(tmp_path))
        assert result["partial_compound"] is False, (
            f"Expected no partial compound for {config.crash_label}/{crash_point}, "
            f"but got partial_compound=True"
        )
        assert result["unauthorized_commit"] is False
        assert result["worker_crashed"] is True
        # State should be either pre-call (rolled back) or post-commit (committed)
        assert result["state_consistent"] is True, (
            f"Expected state_consistent for {config.crash_label}/{crash_point}, "
            f"but got is_pre={result['is_pre_call_state']}, "
            f"is_post={result['is_post_commit_state']}, "
            f"is_first_only={result['is_first_child_only_state']}"
        )

    def test_before_transaction_rolls_back(self, tmp_path: Path) -> None:
        result = _run_single_test(CREATE_EVENT, "before_transaction", SINGLE_TX, str(tmp_path))
        assert result["is_pre_call_state"] is True
        assert result["outcome"] == "rolled_back_no_changes"

    def test_after_first_child_rolls_back(self, tmp_path: Path) -> None:
        result = _run_single_test(CREATE_EVENT, "after_first_child", SINGLE_TX, str(tmp_path))
        assert result["is_pre_call_state"] is True
        assert result["outcome"] == "rolled_back_no_changes"

    def test_before_commit_rolls_back(self, tmp_path: Path) -> None:
        result = _run_single_test(CREATE_EVENT, "before_commit", SINGLE_TX, str(tmp_path))
        assert result["is_pre_call_state"] is True
        assert result["outcome"] == "rolled_back_no_changes"

    def test_after_commit_is_durable(self, tmp_path: Path) -> None:
        result = _run_single_test(CREATE_EVENT, "after_commit", SINGLE_TX, str(tmp_path))
        assert result["is_post_commit_state"] is True
        assert result["outcome"] == "committed_all_durable"


# ---------------------------------------------------------------------------
# Separate-transaction mode (negative control): partial compound expected
# ---------------------------------------------------------------------------

class TestSeparateTransactionsNegativeControl:
    @pytest.mark.parametrize("config", COMPOUND_CONFIGS, ids=[c.crash_label for c in COMPOUND_CONFIGS])
    @pytest.mark.parametrize("crash_point", ["after_first_child", "between_children"])
    def test_partial_compound_observed(self, config, crash_point, tmp_path: Path) -> None:
        result = _run_single_test(config, crash_point, SEPARATE_TX, str(tmp_path))
        assert result["partial_compound"] is True, (
            f"Expected partial compound for {config.crash_label}/{crash_point} "
            f"in separate_transactions mode"
        )
        assert result["is_first_child_only_state"] is True
        assert result["worker_crashed"] is True

    def test_before_commit_shows_partial(self, tmp_path: Path) -> None:
        """In separate_transactions, before_commit means second child is uncommitted."""
        result = _run_single_test(CREATE_EVENT, "before_commit", SEPARATE_TX, str(tmp_path))
        assert result["partial_compound"] is True
        assert result["is_first_child_only_state"] is True

    def test_before_transaction_no_changes(self, tmp_path: Path) -> None:
        result = _run_single_test(CREATE_EVENT, "before_transaction", SEPARATE_TX, str(tmp_path))
        assert result["is_pre_call_state"] is True
        assert result["partial_compound"] is False

    def test_after_commit_durable(self, tmp_path: Path) -> None:
        result = _run_single_test(CREATE_EVENT, "after_commit", SEPARATE_TX, str(tmp_path))
        assert result["is_post_commit_state"] is True
        assert result["partial_compound"] is False


# ---------------------------------------------------------------------------
# Full matrix run
# ---------------------------------------------------------------------------

class TestFullMatrix:
    def test_full_matrix_summary(self, tmp_path: Path) -> None:
        output_dir = tmp_path / "results"
        summary = run(output_dir)
        assert summary["summary"]["total_cases"] == 36  # 3 ops * 2 modes * 6 crash points

        single = summary["summary"]["single_transaction"]
        assert single["all_state_consistent"] is True
        assert single["no_partial_compound"] is True
        assert single["no_unauthorized_commit"] is True

        separate = summary["summary"]["separate_transactions"]
        assert separate["has_partial_compound"] is True
        # Partial compound should occur at after_first_child, between_children, before_commit
        partial_crash_points = {p["crash_point"] for p in separate["partial_cases"]}
        assert "after_first_child" in partial_crash_points
        assert "between_children" in partial_crash_points
        assert "before_commit" in partial_crash_points

    def test_results_file_written(self, tmp_path: Path) -> None:
        output_dir = tmp_path / "results"
        run(output_dir)
        results_file = output_dir / "sqlite_persistent_crash_results.json"
        assert results_file.exists()
        data = json.loads(results_file.read_text())
        assert data["experiment_id"] == "sqlite-persistent-crash-durability"
        assert len(data["results"]) == 36
