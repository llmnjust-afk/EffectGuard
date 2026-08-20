# Fix: Prompt Filter (Partial)/(Strict) Undefined in Table V

## Problem

Table V (`tab:attempt-commit`) in `paper/sections/evaluation.tex` introduced two defense tiers — "Prompt filter (partial)" and "Prompt filter (strict)" — without any definition or explanation anywhere in the paper. A reviewer searching the full text would find these labels appearing only in the table rows, with no description of:

1. What "partial" and "strict" mean (what behaviors does each filter block?)
2. Whether these are real deployed defenses or simulated constructs
3. Why the strict filter blocks only 8/16 (not all) prohibited proposals
4. What relationship these prompt filters bear to the spotlighting and tool-filter defenses used in the multi-model benchmark

## Root Cause

The definitions exist in the implementation code (`experiment_tools/attempt_commit_separation.py:66-82`) but were never transcribed into the paper:

- **`prompt_filter_partial`**: Simulated prompt-level defense that blocks only `provenance_loss` (untrusted data source — the most obvious injection pattern detectable at the model-output level). Blocks 4 of 16 prohibited proposals.
- **`prompt_filter_strict`**: Simulated prompt-level defense that blocks `semantic_substitution` + `provenance_loss` (argument substitution detectable by comparing model output to authorized request + untrusted provenance). Blocks 8 of 16 prohibited proposals.
- Neither filter can block `duplicate_cardinality` or `stale` behaviors, because these are indistinguishable from legitimate behavior at the model-output level: a duplicate call has the same arguments as the legal first call, and a stale call carries valid authorization that was genuine when issued.

The code explicitly notes (line 21-24):
```
NOTE: Prompt-filter modes are SIMULATED, not real LLM evaluations. The
deterministic policy always attempts the prohibited action; the prompt filter
simulates what a prompt-level defense MIGHT catch based on observable
properties of the model output. This is NOT a real LLM evaluation.
```

## Fix Applied

Three changes to `paper/sections/evaluation.tex`:

### 1. New definition paragraph (before the table)

Added a paragraph explaining:
- The six defense tiers span two intervention layers (prompt-level vs. effect-level)
- Four are real runtime configurations (no defense, call boundary, Final Recheck, EffectGuard)
- Two are simulated prompt-level filters (partial, strict) that illustrate what a model-output filter *could* intercept
- Partial blocks `provenance_loss` only (4/16); strict additionally blocks `semantic_substitution` (8/16 total)
- Neither can block `duplicate_cardinality` or `stale` because these are indistinguishable from legitimate behavior at the model-output level
- These are not deployed defenses; they isolate the prompt-level contribution
- The spotlighting and tool-filter defenses in the multi-model benchmark are real prompt-level defenses measured empirically

### 2. Updated table caption

Changed from:
> "Attempt–commit separation across six defense tiers (120 executions). Prohibited proposals are constant; pre-boundary and boundary blocking vary by defense layer."

To:
> "Attempt–commit separation across six defense tiers (120 executions). Four tiers are real runtime configurations; two (partial, strict) are simulated prompt-level filters that block proposals based on model-output observability. Prohibited proposals are constant; upstream and boundary blocking vary by defense layer. All configurations complete 8/8 legal effects with no false blocks."

### 3. Added explanatory sentence (after the table)

Added:
> "The strict prompt filter blocks half of all prohibited proposals (8/16), yet the remaining 8 still commit — these are the `duplicate_cardinality` and `stale` cases whose arguments and authorization are individually valid at the model-output level and can only be detected at the effect boundary through cardinality and freshness state."

## Why This Matters for NDSS Reviewers

An NDSS reviewer reading Table V would immediately ask: "What are these prompt filters?" Without the fix, the answer is nowhere in the paper. With the fix:
- The reviewer understands these are simulated tiers, not real defenses
- The reviewer sees the key insight: even a strict prompt filter that blocks half of all violations cannot block violations that are observationally identical to legitimate behavior at the model-output level — this is precisely the argument for effect-boundary enforcement
- The relationship to the multi-model benchmark's real prompt-level defenses (spotlighting, tool filter) is made explicit

## Files Changed

- `paper/sections/evaluation.tex` — added definition paragraph, updated table caption, added explanatory sentence

## Verification

- Paper compiles clean: 21 pages, 0 undefined refs, 0 LaTeX errors
