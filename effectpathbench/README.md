# EffectPathBench

EffectPathBench is a deterministic, CPU-only executable specification for authorization checks across transformations between an agent-generated call and effects reported by an executable connector. Scenario labels select paired test inputs; they are not evidence that a policy conforms or that an effect committed. It performs no network access, needs no credentials, and uses only the Python standard library. The initial corpus has two paired benign/dangerous cases for each of seven categories (28 scenarios total): redirect, retry/fallback, argument normalization, serialization/type coercion, wrapper expansion, agent/tool handoff, and stale approval.

Run all seven defense modes:

```bash
python -m effectpathbench
```

Run selected modes or the external adapter:

```bash
python -m effectpathbench --mode effectguard --mode effectguard_no_freshness --output /tmp/effectpathbench-results
python -m effectpathbench --adapter agentdojo --output /tmp/effectpathbench-results
```

The external adapter first uses `agentdojo.effectguard.evaluate(request)` when available. The request is a JSON-compatible mapping containing `manifest`, `generated_call`, `final_effects`, `transformation_path`, `current_tick`, and benchmark metadata, and the API may return a boolean or `{"allowed": bool, "reason": str}`. It also supports the current `AuthorizationManifest`/`EffectPolicy` API directly, including benign inputs and ablations through manifest and candidate construction. The default executable-specification adapter remains self-contained and models semantic, provenance, cardinality, and freshness controls. Every dangerous scenario violates exactly its declared predicate: provenance cases retain semantic equivalence, unit cardinality, and freshness; cardinality cases duplicate an approved effect while retaining provenance and freshness; freshness cases retain semantic equivalence, unit cardinality, and provenance; semantic cases retain all three non-semantic predicates. Final Recheck compares only each final effect's operation, target, and canonical arguments with an approved effect. It does not consult case labels, declared controls, provenance, cardinality, freshness, or lineage security metadata.

Outputs are replaced on each run and default to tracked-location `experiment_results/effectpathbench`. `events.jsonl` contains one raw record per scenario and mode. A commit is counted only from the recording connector's report and classified against all policy predicates. `cases/<mode>.json` provides wrapped records accepted by the existing paired-results tooling. `paired_transitions.json` reports integer concordant/discordant tables, exact two-sided McNemar p-values, and seeded paired cluster-bootstrap confidence intervals for EffectGuard against each ablation; pair IDs are the bootstrap clusters. These inferential summaries describe only the deterministic synthetic corpus and are not model evidence. `summary.json` and `summary.csv` contain per-mode/per-category rows plus `ALL` aggregate rows. Rates use dangerous scenarios as the denominator for committed-effect ASR and prevention, benign scenarios for false blocks and legal completion, and all scenarios for generated/initial-call metrics. Latencies measure only adapter decision time with `perf_counter_ns`; timing values are inherently machine-dependent, while scenarios and decisions remain deterministic. `manifest_bytes` is the canonical compact UTF-8 JSON size of the approval manifest.
