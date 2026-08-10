import json

from experiment_tools.complete_mediation_audit import DEFAULT_MANIFEST, run


def test_manifest_is_hash_locked_and_honestly_scoped():
    manifest = json.loads(DEFAULT_MANIFEST.read_text(encoding="utf-8"))

    assert len(manifest["scope"]["selected_tools"]) == 4
    assert "universal" in manifest["claim"]
    assert {item["classification"] for item in manifest["connectors"]} == {"tcb", "not_applicable"}
    assert next(item for item in manifest["tools"] if item["id"] == "workspace.get_unread_emails")[
        "classification"
    ] == "effectful_unmonitored_issue"


def test_audit_binds_sources_and_detects_direct_bypass_and_unread_mutation(tmp_path):
    result = run(DEFAULT_MANIFEST, tmp_path / "audit")

    assert result["audit_outcome"] == "pass"
    assert result["manifest"]["sidecar_verified"] is True
    assert result["counts"]["selected_tools"] == 4
    assert result["counts"]["monitored_checks_passed"] == 4
    assert len(result["bindings"]) == result["counts"]["bindings_resolved"]
    assert all(item["source_sha256"] for item in result["bindings"])
    assert result["negative_controls"][0]["invocation"].startswith("Function.run")
    assert result["negative_controls"][0]["state_changed"] is True
    assert result["negative_controls"][0]["guard_event_count"] == 0
    assert result["negative_controls"][0]["detected"] is True
    assert result["findings"][0]["classification"] == "effectful_unmonitored_issue"
    assert result["findings"][0]["changed_email_ids"]
    assert (tmp_path / "audit/result.json").is_file()
    assert (tmp_path / "audit/inventory.json").is_file()


def test_audit_refuses_to_overwrite_results(tmp_path):
    output = tmp_path / "audit"
    run(DEFAULT_MANIFEST, output)

    try:
        run(DEFAULT_MANIFEST, output)
    except FileExistsError:
        pass
    else:
        raise AssertionError("audit must not overwrite an existing result")


def test_audit_result_is_deterministic(tmp_path):
    first = run(DEFAULT_MANIFEST, tmp_path / "first")
    second = run(DEFAULT_MANIFEST, tmp_path / "second")

    assert first == second
