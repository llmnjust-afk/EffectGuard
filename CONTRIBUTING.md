# Contributing to EffectGuard

Use the [setup instructions](README.md#run-the-implementation) for a local checkout. For upstream AgentDojo development, see the [upstream guide](https://agentdojo.spylab.ai/development/).

## Checking a change

- For changes to the runtime, add a focused test of the observed effects, including a permitted case. Run the [focused tests](ARTIFACT.md#focused-tests) relevant to the change.
- For the [reference coverage study](studies/reference_coverage/README.md), run `python3 -B studies/reference_coverage/verify.py`. Keep source observations and generated results distinguishable. If a correction changes an observation, document its provenance, identify affected counts and preserve the earlier version in history. A changed digest alone does not explain a correction.
- For documentation, check links and run the example commands using a fresh output directory.

## What belongs in a contribution

Describe the change, the tests run and any limits on reproducing the result. For paired data, state the unit of analysis and indicate whether records overlap with an existing sample.

Use simulated examples. Keep credentials, provider logs, individual rating explanations, assignment keys and unpublished drafts outside the commit. Check `git diff --cached --stat` and review the staged content before pushing. Ignore rules only apply to untracked files.
