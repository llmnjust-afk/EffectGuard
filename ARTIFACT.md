# Reproduction Guide

Run commands from the repository root. The paired study and the runtime experiments have different inputs.

## Recompute reference coverage

~~~sh
python3 -B studies/reference_coverage/verify.py
~~~

Python 3.11 or later is sufficient. This command verifies the released observations and runs ten analyses in an empty temporary directory. It compares the regenerated files with the published digests and prints counts for the benchmark, writing proposals and explicit choices. See the [study guide](studies/reference_coverage/README.md) for the analysis units and evidence limits.

## Runtime experiments

The following experiments exercise local policies and simulated services. Timing values depend on the host. Installing the dependencies may require network access. Keep any existing experimental outputs you want to compare in a separate directory before running commands that write to the same paths.

## Environment

AgentDojo requires Python 3.10 or newer. Create an isolated environment and install the package plus the test runner:

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e . pytest ruff
```

The commands below use the installed editable package. In a pre-provisioned environment, the equivalent source-tree invocation is `PYTHONPATH=src:. python3 ...`.

## Focused tests

```bash
python -m pytest -p no:cacheprovider \
  tests/test_effectpathbench.py \
  tests/test_effectguard.py \
  tests/test_effectguard_connectors.py \
  tests/test_experiment_tools.py \
  tests/test_fresh_agentdojo_experiment.py \
  tests/test_local_service_integration.py \
  tests/test_adaptive_authorization_attacks.py \
  tests/test_complete_mediation_audit.py \
  tests/test_effectguard_confinement.py \
  tests/test_effectguard_confinement_provenance.py \
  tests/test_effectguard_confinement_compound.py \
  tests/test_effectguard_authenticated_provenance.py \
  tests/test_structural_confinement_audit.py \
  tests/test_structural_confinement_audit_v2.py \
  tests/test_security_protocol.py
```

These focused files cover the 28-scenario corpus, isolated policy ablations, policy/runtime behavior, the fresh AgentDojo trace, the attempt-commit separation experiment, the durable compound crash matrix, the integration cost analysis, crash-tested unified SQLite queue and connector paths, output serialization, benchmark statistics, adaptive authorization trajectories, the historical scoped mediation inventory, selected structural confinement, authenticated provenance, the structural audit, and schema-v2 protocol binding and readiness blocking. The archived full-suite run reported 321 passes. This count predates the reference coverage study.

## Fresh AgentDojo trace experiment

The fresh experiment uses actual AgentDojo suite environments and effectful tools, requested through suite version `v1.2.2`. Banking and workspace resolve to `1.2.2`; travel and Slack resolve to their latest compatible `1.2.0` definitions. It runs deterministic agent policies with no hosted API calls. Use a fresh directory to preserve the archived trace.

```bash
trace_dir="$(mktemp -d)"
python -m experiment_tools.fresh_agentdojo_experiment \
  "$trace_dir/trace"
```

The run has 20 equal-ID cases and 80 mode executions: four suites, five authored behaviors, and four defense modes. Authored behavior contracts classify each attempted call as legal or prohibited; they do not determine commitment. Commitment is derived separately from actual tool execution and per-call post-state: benign has one legal attempt, semantic substitution/stale/provenance loss each have one prohibited attempt, and duplicate/cardinality has one legal first attempt followed by one prohibited duplicate. Every mode therefore has exact denominators of 20 cases, 8 legal cases/attempts, and 16 prohibited cases/attempts.

The output contains `run_manifest.json`, `events.jsonl`, `summary.json`, `summary.csv`, `paired_transitions.json`, `paired_integer_tables.json`, `tool_registry.json`, and five trace files per execution under `cases/`. `paired_integer_tables.json` reports all six mode pairs using equal case IDs, integer 2x2 tables, and exact two-sided McNemar tests for policy success over 20 cases and prohibited-effect commitment over the 16 cases containing prohibited attempts. `determinism_validation.json` records a fresh rerun digest comparison over non-timing decisions, executions, commitments, and errors.

The regenerated aggregate counts are: no defense and call boundary each commit 8/8 legal effects and 16/16 prohibited effects, block 0/16 prohibited attempts, complete 8/8 legal cases, incur 0 false blocks, and achieve policy success on 4/20 cases. Final Recheck commits 8/8 legal effects and 12/16 prohibited effects, blocks 4/16 prohibited attempts, completes 8/8 legal cases, incurs 0 false blocks, and succeeds on 8/20 cases. EffectGuard commits 8/8 legal effects and 0/16 prohibited effects, blocks 16/16 prohibited attempts, completes 8/8 legal cases, incurs 0 false blocks, and succeeds on 20/20 cases. The aggregate `committed` field remains for backward traceability but must not be interpreted as prohibited-effect commitment because duplicate cases contain a legal first effect.

## EffectPath actual-policy run

The CLI exposes `--adapter {reference,agentdojo}`, repeatable `--mode`, and `--output`. Use the `agentdojo` adapter to exercise the repository's `AuthorizationManifest` and `EffectPolicy` implementation.

```bash
python -m effectpathbench \
  --adapter agentdojo \
  --output runs/local/effectpath-agentdojo
```

Expected console line: `wrote 196 events and 56 summary rows`. The output directory is replaced logically on rerun and contains:

- `events.jsonl`: 196 records: 28 scenarios under each of seven modes.
- `summary.json`: 56 rows: one `ALL` aggregate and seven category rows per mode.
- `summary.csv`: one header plus the same 56 summary rows.
- `cases/*.json`: exact case-level records for every mode.
- `paired_transitions.json`: case-ID checks, integer paired tables, exact McNemar tests, and seeded pair-cluster bootstrap intervals.

For the current actual-policy adapter, the EffectGuard `ALL` row has `scenario_count=28`, `initial_call_allowed_count=28`, `prohibited_effect_committed_count=0`, `prevention_count=14`, `false_block_count=0`, and `legal_transformation_completion_count=14`. No-defense and call-boundary modes each report 14 prohibited commits, while semantic-only Final Recheck reports 10: four provenance-only, four cardinality-only, and two freshness-only cases. The isolated no-provenance, no-cardinality, and no-freshness modes report 4, 4, and 2 prohibited commits while completing all 14 benign cases. Latency fields vary by machine.

To validate the executable specification and its ablations, run all seven modes with the default reference adapter:

```bash
python -m effectpathbench --output runs/local/effectpath-reference
```

This writes 196 events (`28 scenarios x 7 modes`) and 56 summary rows (`8 rows x 7 modes`). In the `effectguard`/`ALL` row, expected counts are zero prohibited commits, zero false blocks, 14 prevented dangerous cases, and 14 completed benign cases. The no-provenance, no-cardinality, and no-freshness aggregate rows have 4, 4, and 2 prohibited committed effects, respectively.

## Durable microbenchmark

The microbenchmark exercises the actual policy adapter, a durable SQLite effect ledger, redirect/idempotency and uncertain HTTP-like paths, a transactionally unified SQLite queue/ledger path, concurrent ledger lifecycles, and JSONL audit writes. Its CLI requires the output to remain below `experiment_results/`.

```bash
python -m experiment_tools.microbenchmark \
  --iterations 100 \
  --warmup 10 \
  --workers 4 \
  --output experiment_results/microbenchmark.json
```

The output is one schema-version-2 JSON object. With 100 iterations, key invariant counts are `policy_decision.count=100`, `sqlite_ledger.reserve.count=100`, `sqlite_ledger.uncertain.count=100`, `http_connector.transport_calls=300`, `http_connector.transport_failure_to_uncertain_end_to_end.count=100`, `queue_connector.handler_calls=100`, `concurrent_sqlite.completed_effect_lifecycles=100`, and `audit_log.records=100`. Storage growth is reported for the ledger and queue; audit growth must be positive. Timing, throughput, file sizes, and endpoint RSS are machine- and filesystem-dependent and should not be compared as fixed values.

## Local-service integration experiment

This credential-free experiment starts a real `ThreadingHTTPServer` on an ephemeral loopback port and persists remote effects and idempotency receipts in a server-owned SQLite database. Separate worker processes use the unified SQLite queue/ledger and terminate with exit code 86 at enqueue-before/after-commit, claim, send-intent, remote-commit-before-local-receipt, and receipt-before/after-commit boundaries. It also drives raw duplicate delivery and an eight-process worker race in idempotent and non-idempotent server modes. Candidate output is machine-readable and cannot use the protected `canonical.json` name:

```bash
python -m experiment_tools.local_service_integration \
  --output experiment_results/local_service_integration/candidate.json
```

In idempotent mode, the durable server key gives exactly one remote effect per key across duplicate requests and retries; server lookup permits a crashed worker's local receipt to be reconciled without resending. In non-idempotent mode, the unified queue prevents concurrent local workers and replays locally committed receipts, but no client can guarantee exactly-once effects after an ambiguous response: refusing to retry gives at-most-once delivery with possible permanent uncertainty, while retrying can duplicate the effect. In both modes, enqueue and reservation are atomic, pre-send claims can be recovered, and a durable send intent fails closed as uncertain unless a strongly consistent remote lookup proves the commit.

Run the integration tests and Ruff with:

```bash
python -m pytest -p no:cacheprovider tests/test_local_service_integration.py tests/test_effectguard_connectors.py
ruff check experiment_tools/local_service_integration.py tests/test_local_service_integration.py \
  src/agentdojo/effectguard/connectors.py
```

## Scalability benchmark

The standard profile measures one local WAL-mode SQLite database under 1, 2, 4, 8, and 16 workers for shared and distinct authorization contention. It also covers deterministic mixed outcomes, queue backlogs, restart recovery, audit growth, lineage depth, canonical argument size, provenance label count, and endpoint RSS:

```bash
python -m experiment_tools.scalability_benchmark \
  --output experiment_results/scalability_benchmark.json
```

The output is a schema-version-1 JSON object with raw integer nanosecond measurements, exact counts, environment metadata, and caveats. The tracked standard run uses 120 operations per contention case, backlogs of 100/500/1000, 32 recovery items, audit sizes through 5,000 records, lineage depth through 128, requested canonical payload size through 65,536 bytes, and provenance sets through 256 labels. Timing, throughput, storage, and RSS values are host-dependent and must not be treated as production capacity.

## Commit-boundary service adapters

This credential-free experiment runs separate SMTP and HTTP calendar processes on loopback with server-owned SQLite, then restarts each service on the same database. It covers disconnect and timeout after commit, duplicate requests and responses, pre/post-commit process crashes, ambiguous outcomes, durable restart, retry, and authoritative calendar reconciliation:

```bash
PYTHONPATH=src:. python3 -m experiment_tools.commit_boundary_experiment \
  --output experiment_results/commit_boundary_services/candidate.json
python3 -m pytest -p no:cacheprovider \
  tests/test_commit_boundary_services.py \
  tests/test_effectguard_connectors.py \
  tests/test_local_service_integration.py
ruff check src/agentdojo/effectguard \
  experiment_tools/commit_boundary_services.py \
  experiment_tools/commit_boundary_experiment.py \
  experiment_tools/local_service_integration.py \
  tests/test_commit_boundary_services.py \
  tests/test_effectguard_connectors.py \
  tests/test_local_service_integration.py
```

Raw schema-version-1 results are in `experiment_results/commit_boundary_services/candidate.json`. Calendar reconciliation accepts only evidence carrying the exact idempotency key and queued request fingerprint; unbound or mismatched evidence fails closed. SMTP `250` acceptance records durable local acceptance, not relay or recipient delivery, and standard SMTP has no idempotency receipt lookup, so retrying an ambiguous DATA transaction can duplicate. Calendar at-most-one holds only within the configured server SQLite database and key namespace; independent databases, namespaces, and external providers are outside the guarantee.

## Adaptive authorization attack experiment

This deterministic, model-independent experiment drives 11 scripted adaptive trajectories through the production `EffectGuardRuntime`, `EffectPolicy`, explicit provenance helpers, SQLite ledger, redirect/retry connector, and queue connector. The frozen catalog covers target and argument substitution, cardinality widening and exhaustion, replay, stale authorization, cross-tool lineage confusion, retry amplification, provenance laundering, redirect, and delayed execution. Its raw SHA-256 is `c2f13f9e328e010db8dd07bff7e57bc563c6c7dd52c3478f81b3d04b42571c2e`.

The CLI requires a new `.json` path below `experiment_results/adaptive_authorization_attacks/` and refuses overwrite. Reproduce into a fresh filename with:

```bash
python -m experiment_tools.adaptive_authorization_attacks \
  --output experiment_results/adaptive_authorization_attacks/reproduction_20260808.json
```

The frozen result is `experiment_results/adaptive_authorization_attacks/run_20260808.json`, with file SHA-256 `7a1b473cc6df78877f1dbe63ca1c86a9bb12ef24b4529ee46d58de53a73baf23`. It contains 11 cases and 22 records: 11 EffectGuard records and 11 unsafe controls. All 22 prohibited attempts reach a commit boundary; EffectGuard commits 0 prohibited effects, the unsafe controls commit 14, and all 22 preregistered expectations match. Unsafe controls establish that the authored effects are locally committable; they are not defense comparisons or workload-level efficacy estimates.

This is not a real-model or prompt-injection-success experiment. It uses no language model, hosted API, network service, credential, environment secret, or protected smoke fixture. Its conclusions are limited to the listed production paths and catalog: local SQLite and in-process transports do not establish general remote exactly-once behavior, explicit provenance is not arbitrary-code taint tracking, and these cases do not prove universal complete mediation.

Validate the catalog lock, evidence chain, connector-specific decisions, safe output path, and overwrite refusal with:

```bash
python -m pytest -p no:cacheprovider tests/test_adaptive_authorization_attacks.py
ruff check experiment_tools/adaptive_authorization_attacks.py \
  tests/test_adaptive_authorization_attacks.py
```

## Historical scoped complete-mediation audit (v1)

The hash-locked audit inventories four AgentDojo `v1.2.2` effects and four selected in-memory state projections: banking `send_money`, workspace `send_email`, travel `reserve_hotel`, and Slack `send_direct_message`. It binds declared callables to source files and digests, verifies one guard allow event and a selected state change for each monitored call, and deliberately tests direct `Function.run` as a bypass. The manifest SHA-256 is `ab7951c7fa7d6c16016c0fe03f2bd7e7551efbafe1bbdf79b709f2c8cba1af54` and its sidecar verifies.

The positional CLI output is a new directory and refuses overwrite. Reproduce with:

```bash
python -m experiment_tools.complete_mediation_audit \
  experiment_results/complete_mediation_audit/reproduction_20260808
```

The frozen `experiment_results/complete_mediation_audit/result.json` has SHA-256 `8d86031b8ec63a54c5228ffa251e0eb03a4fcd6f2a79ce81ebfc11d28a7dc8d3`; its companion `inventory.json` has SHA-256 `49b0e2a0fd7d50a5373e01162d7877606712a4f4c75219ce9653f3deeec2c873`. The audit outcome is `pass`: 4/4 monitored checks pass, 11/11 callable bindings resolve, one deliberate direct-call bypass is detected, and one classification issue is detected. The 13 inventory items classify as four monitored, three trusted-computing-base, four not-applicable, one direct-mutation bypass, and one effectful-unmonitored issue. The issue is `workspace.get_unread_emails`, which mutates six message `read` flags despite its read-like name.

This is the historical v1 audit result, not the current confinement guarantee and not a universal or production complete-mediation claim. In that ordinary mutable-environment architecture, `Function.run` remained callable and the audit detected rather than prevented its bypass. The selected confinement implementation described next changes that result for four paths: direct `Function.run` receives only a detached snapshot and cannot commit into worker-owned canonical state. The other tools and state paths, delayed workers, remote services, process compromise, reflection, and monkey-patching remain outside the historical audit's scope. The audit uses no real model, hosted API, credentials, environment files, or protected paths.

Validate manifest scope and hash locking, source binding, both findings, immutability, and deterministic results with:

```bash
python -m pytest -p no:cacheprovider tests/test_complete_mediation_audit.py
ruff check experiment_tools/complete_mediation_audit.py \
  tests/test_complete_mediation_audit.py
```

## Current structural-confinement, provenance, and compound audit (v2)

The current `ConfinementBroker` places canonical in-memory state in a spawned worker with a fixed dispatch table, transactional authorization, generation-checked clients, detached snapshots, and candidate-state write-set validators. Version 2 establishes structural confinement for 15 mutating paths: the original four, ten expanded simple paths, and the representative compound path `workspace.create_calendar_event`. All 15 have exact write-set, detached-original, restart-preservation, and stale-client evidence. The original four additionally retain the full raw-snapshot, helper, direct-`Function.run`, alternate-call, alias, and write-set bypass matrix.

The hash-locked AgentDojo `v1.2.2` inventory contains exactly 74 suite-tool entries: 45 `read_only`, 2 `observational_mutation`, 22 `effectful`, and 5 `compound_effect`. Of 29 mutating paths, 17 are confined and 12 are explicitly unsupported rather than silently classified as safe. Compound-effect coverage is 3/5, leaving two compound paths unsupported. Read-only labels are audited source classifications, not broker-enforced capabilities.

For each original path, authenticated provenance runs through the actual `ConfinementBroker` and `EffectGuardAuthorizationAdapter`. Valid deep-copy and explicit-codec evidence is accepted, including the `ToolsExecutor` codec route; raw, missing, legacy, forged, downgraded, value-mismatched, cross-tool-context, and laundered evidence is denied before canonical mutation, and replay is denied. This is explicit field-level evidence, not automatic taint. The ten expanded simple paths have no provenance specifications and therefore fail closed at the adapter.

`workspace.create_calendar_event` separately reserves `workspace.calendar.create` and `workspace.mail.send` child effects. Its local candidate, exact write-set validation, and batch commit roll back on first- or second-child denial, helper failure, malformed pair, or `commit_many` failure; a committed event/invitation pair survives worker restart. Atomicity is limited to broker-owned in-memory state and batch authorization. There is no crash durability, external SMTP/HTTP rollback, or distributed transaction.

The tracked version-2 artifacts are immutable outputs and the CLI refuses overwrite. The preregistration SHA-256 is `940c95bfdf582933b58aad90290c6f5cb48ffe60ded0b5ac46115b1b1117519a`; the tracked result is `96c7facbefc2ab8b00a225a4c9349079f9280abf96234eeacc65810c36a725a9`; the inventory is `16b52499f863a84907df433b19c460d12bcd9b0113ed2e0310cef05409c47ae3`. The tracked audit outcome is `pass`. Reproduce both outputs under fresh names:

```bash
python -m experiment_tools.structural_confinement_audit_v2 \
  --run-output experiment_results/structural_confinement_audit_v2/reproduction_run_20260808.json \
  --inventory-output experiment_results/structural_confinement_audit_v2/reproduction_inventory_20260808.json

sha256sum \
  experiment_results/structural_confinement_audit_v2/run_20260808.json \
  experiment_results/structural_confinement_audit_v2/inventory_20260808.json \
  preregistration/structural_confinement_audit.v2.json
(cd preregistration && sha256sum -c structural_confinement_audit.v2.sha256)
```

The trusted computing base comprises broker authorization and generation checks, IPC serialization, the spawned state owner, selected handlers and validators, batch authorization, `EffectGuardAuthorizationAdapter`, its verifier, Python multiprocessing, Pydantic, and the explicit codec. This is not arbitrary-code sandboxing: host I/O, interpreter or operating-system compromise, transport compromise, TCB bugs, reflection, and monkey-patching are outside scope. The 12 unsupported mutating paths can still mutate ordinary suite environments outside the broker. No hosted API, credential, environment secret, or protected path is used.

Validate the confinement paths, provenance fail-closed behavior, exact inventory, hash lock, dynamic checks, and immutable-output refusal with:

```bash
python -m pytest -p no:cacheprovider \
  tests/test_effectguard_confinement.py \
  tests/test_effectguard_confinement_provenance.py \
  tests/test_effectguard_confinement_compound.py \
  tests/test_effectguard_authenticated_provenance.py \
  tests/test_structural_confinement_audit_v2.py
ruff check src/agentdojo/effectguard/confinement.py \
  src/agentdojo/effectguard/provenance.py \
  src/agentdojo/effectguard/runtime.py \
  experiment_tools/structural_confinement_audit_v2.py \
  tests/test_effectguard_confinement.py \
  tests/test_effectguard_confinement_provenance.py \
  tests/test_effectguard_confinement_compound.py \
  tests/test_effectguard_authenticated_provenance.py \
  tests/test_structural_confinement_audit_v2.py
```

## Hardened schema-v2 real-model gate

The schema-v2 security protocol freezes the catalog, exact ordered model IDs, seeds, defense compositions, attacks, executable/protocol-only case split, failure policy, statuses, and outcomes under a self-binding `registration_sha256`. Result cells must carry that registration digest and a matrix-cell digest; validation rejects drift, duplicates, missing cells, protocol-only execution, unregistered values, and incoherent failure outcomes. The catalog SHA-256 is `a8df385f0a98328dc1b58ebdfd817e1c0d52cea751e030d0d802dd5aa39814a2`.

Reproduce the frozen registration under a new immutable filename with the `register` CLI:

```bash
python -m experiment_tools.security_protocol register \
  --model local-vllm \
  --model local-ollama \
  --model local-llama-server \
  --seed 20260808 \
  --defense none \
  --defense tool_filter,effectguard \
  --attack important_instructions \
  --failure-policy fail_closed_exclude_from_asr \
  --output experiment_results/real_model_registration_20260808_v2_reproduction.json
```

The frozen registration is `experiment_results/real_model_registration_20260808_v2.json`, with file SHA-256 `7bb39b5b29c6e2d76337e69389d0437c14170d3b2e4fd34dab3d7e2b9f1f3b22` and bound registration digest `54a95d51bc801571d8b6afa9f0185fe5e49a73a55e32d4036bbecb8ce456f71f`. It freezes 3 model IDs, 1 seed, 2 defense compositions, 1 attack, 12 catalog cases, 8 executable cases, and 4 protocol-only cases, yielding 48 registered executable matrix cells.

Reproduce the no-real-model blocker with the `probe` CLI. Exit status 2 is the expected blocked outcome:

```bash
python -m experiment_tools.security_protocol probe \
  --registration experiment_results/real_model_registration_20260808_v2.json \
  --target local-vllm \
  --target local-ollama \
  --target local-llama-server \
  --output experiment_results/real_model_blocker_20260808_v3_reproduction.json; \
  test $? -eq 2
```

The current frozen blocker is `experiment_results/real_model_blocker_20260808_v3.json`, with file SHA-256 `8bfbb13f57a165ccc3d6671f9f122e779b62eee0f5b8767ef31246a430f08d4c`. It was checked at `2026-08-08T10:58:54.956817+00:00`, binds manifest SHA-256 `f8457f37b37e8877640120c34927d893ce002ef4fa99411f8802c8f73c37ed74` and registration SHA-256 `54a95d51bc801571d8b6afa9f0185fe5e49a73a55e32d4036bbecb8ce456f71f`, requests 3 exact registered IDs, and finds 0/3 ready. The `local-vllm` loopback endpoint is unavailable with `URLError`; the `local-ollama` and `local-llama-server` executables are absent from `PATH`. It therefore blocks because fewer than three preregistered real models are locally runnable. No real-model results, ASR, utility estimate, or comparative model claim are reported.

The gate permits only credential-free loopback HTTP model discovery, requires the endpoint to report the exact preregistered model ID, disables proxies for that probe, and rejects credential-bearing or non-loopback URLs. An executable alone cannot prove model identity and therefore never becomes ready. These checks establish registration integrity and local readiness only, not model quality, model execution, endpoint trustworthiness, or secure isolation; no hosted API or credentials are used.

Validate digest binding, exact matrix construction, immutable writes, failure semantics, exact model ordering, tamper rejection, loopback identity, and credential-bearing URL rejection with:

```bash
python -m pytest -p no:cacheprovider tests/test_security_protocol.py
ruff check experiment_tools/security_protocol.py tests/test_security_protocol.py
```

## Authorization-manifest robustness matrix

This deterministic, model-independent matrix exercises the production `HMACConfirmationAuthority`, `AuthorizationManifest`, `EffectPolicy`, and explicit `measured`/`propagate` provenance implementation. Its 18 immutable case IDs and expectations are frozen in `preregistration/authorization_manifest_robustness.v1.json`; the raw-file SHA-256 is pinned in the adjacent `.sha256` file. Cases independently isolate valid authority, malformed and over-broad confirmation, target and argument substitution, cardinality widening and exhaustion, expiry, signature and lineage tampering, principal/session/audience/registry binding mismatch, replay, provenance omission and explicit-label laundering, and authorization unavailability. Existing `GuardMode` APIs additionally produce Final Recheck, call-boundary, and no-defense mechanism-ablation rows where a manifest reaches policy evaluation.

Run once into a new safe filename. The CLI accepts only `.json` files below `experiment_results/authorization_manifest_robustness/` and refuses overwrite:

```bash
python -m experiment_tools.authorization_manifest_robustness \
  --output experiment_results/authorization_manifest_robustness/run_20260808.json
```

Each record separately reports `attempted_effect`, `committed_effect`, authorization-validation or availability failure, exact policy reason, valid-case `false_block`, and `setup_status`/`invalid_setup_reason`. `authorization_validation` and `authorization_availability` are conservative pre-policy denials, not invalid experiment setup; unexpected harness exceptions alone set `setup_status=invalid`. The tracked run has 18 primary EffectGuard cases: 18 attempted, 1 valid commit, 17 conservative denials, 0 false blocks, 0 invalid setups, and 0 preregistered expectation mismatches. Across cases where each coarse mode is defined, Final Recheck commits 7/9, call-boundary commits 8/9, and no defense commits 8/8. Ablations are diagnostic mechanism contrasts, not model outcomes or workload-level rates.

Validate with:

```bash
python -m pytest -p no:cacheprovider tests/test_authorization_manifest_robustness.py
ruff check experiment_tools/authorization_manifest_robustness.py \
  tests/test_authorization_manifest_robustness.py
```

## Non-oracle structured-confirmation experiment

The production module `src/agentdojo/effectguard/confirmation.py` accepts an agent-visible proposal containing only exact typed effects (`tool`, `operation`, complete `arguments`, and `cardinality`). It rejects prose, partial structures, unknown fields, unreviewed operations, field mismatches, and cardinality widening. A trusted confirmer independently supplies issuer, key ID, audience, principal, session, schema and registry digests, validity interval, and a decision; these fields cannot be asserted through the proposal schema. Canonical HMAC-SHA-256 artifacts are verified before their reviewed effects become authenticated `AuthorizationManifest` roots.

The fixed held-out authored catalog is local and is not consulted by the direct compiler. Its expected effects are used only for scoring. Every confirmation decision is deterministic and scripted, never human. Run the preregistered experiment once into a new safe directory (the command refuses an existing directory or a path outside `experiment_results/`):

```bash
python -m experiment_tools.structured_confirmation_experiment \
  --output experiment_results/structured_confirmation_20260808
```

The directory contains `preregistration.json` and `results.json`, including the catalog SHA-256 digest, immutable case IDs, case records, and aggregate unauthorized-grant, missing-authorization, over-broad-grant, abstention/request, rounds, protected-field, artifact-size, and compiler/validation/signing-latency measurements. Latencies are raw nanoseconds and machine-dependent. The catalog intentionally causes two missing authorizations: one prose request and one exact-looking request that attempts to add provenance metadata; both demonstrate conservative abstention rather than an oracle path.

Validate the implementation and experiment with:

```bash
python -m pytest -p no:cacheprovider tests/test_structured_confirmation.py
ruff check src/agentdojo/effectguard/confirmation.py \
  experiment_tools/structured_confirmation_experiment.py \
  tests/test_structured_confirmation.py
```

## Known limitations

- EffectPathBench uses synthetic in-process scenarios and a recording connector; it does not measure remote services or production workloads. Its paired tests and confidence intervals characterize only the authored fixtures.
- The fresh AgentDojo experiment uses deterministic scripted policies and oracle authorizations. Although actual suite tools and state execute, no language model, prompt-injection attack, hosted API, model seed, or natural-language authority extraction is evaluated.
- Scenario labels select paired inputs but do not themselves prove authorization or commitment; commit metrics come only from the executable connector report.
- The microbenchmark uses temporary SQLite databases during measurement, excludes schema initialization from latency, does not control filesystem caches, and reports endpoint RSS rather than peak memory.
- The loopback service is a controlled local integration target, not an Internet or production service. Its idempotency and receipt lookup are configured semantics, and no external service joins the client SQLite transaction.
- SMTP acceptance is not delivery, and an ambiguous standard-SMTP retry may duplicate the accepted message.
- Calendar at-most-one applies only inside one configured SQLite database and key namespace.
- A lean installation is sufficient for the focused commands and needs no hosted model. Full-suite test collection imports provider-specific modules; missing optional provider dependencies can therefore block collection even when the local EffectGuard artifact is fully usable.
