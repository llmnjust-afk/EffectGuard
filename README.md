# EffectGuard

[中文指南](README.zh-CN.md) · [Offline analysis](studies/reference_coverage/README.md) · [Runtime experiments](ARTIFACT.md) · [Contributing](CONTRIBUTING.md)

EffectGuard studies how a tool-using agent's instructions translate into changes in a simulated environment. A proposed call can be refused, accepted without a change, or executed with an unintended side effect. For example, creating a calendar event can also send an invitation. We record these outcomes separately.

This repository extends [AgentDojo](https://github.com/ethz-spylab/agentdojo). It contains the EffectGuard runtime, a deterministic benchmark and a paired study of reference coverage for agent writes.

## Start here

Run these commands from the repository root. Both use only Python 3.11 or later and its standard library. They run locally without a model account, API key, GPU or TeX installation.

~~~sh
python3 -B studies/reference_coverage/verify.py
python3 -B -m effectpathbench --adapter reference --output runs/local/effectpath-reference
~~~

The first command rebuilds 26 statistical outputs in a temporary directory, compares their SHA-256 digests to the published results and prints the main counts. Use `--checksums-only` for a quick check of the files already present. The second writes results for 28 scripted scenarios and seven policy modes. Choose a fresh output path to keep earlier local runs.

## What can you reproduce?

| Question | Start with | What to inspect |
| --- | --- | --- |
| Which changes does the runtime authorize? | [Policy](src/agentdojo/effectguard/policy.py), [runtime](src/agentdojo/effectguard/runtime.py) and [ledger](src/agentdojo/effectguard/ledger.py) | The approved effects, observed arguments and use budget |
| How do individual checks affect the outcome? | [EffectPathBench](effectpathbench/) and [actual-policy instructions](ARTIFACT.md#effectpath-actual-policy-run) | `events.jsonl`, `summary.csv` and paired transitions |
| How often does the official task score survive review? | [Field comparison](studies/reference_coverage/reanalysis/README.md) and [expanded review](studies/reference_coverage/recheck/README.md) | Completion, factual support and permission for observed changes |
| Which blocked messages met the request? | [Proposal ratings](studies/reference_coverage/proposals/README.md) and [linked cases](studies/reference_coverage/proposals/crosswalk.tsv) | The actual proposed text, agreement between ratings and the one-step replay |
| Can another run provide the same wording? | [Writing and choices](studies/reference_coverage/replication/README.md) and [target-level comparisons](studies/reference_coverage/proposals/comparison.json) | Which reference strings were available and which matched |

## Reference coverage study

The 12-task comparison pairs the same task, wording and repeat under each policy. Exact checks all canonical arguments. Projected checks a tool-specific subset. Under the full execution rule, **10 of the 18 additional official passes** also met all three review criteria.

| Criterion | Exact | Projected |
| --- | ---: | ---: |
| Official task check | 13/48 | 31/48 |
| Completion, factual support and authorization after review | 13/48 | 23/48 |
| Same joint check with stricter currency evidence | 13/48 | 22/48 |

In a separate eight-scenario writing study, two ratings agreed that 13 of 16 blocked GPT-4o proposals and 9 of 16 blocked Claude Haiku 4.5 proposals met the content criteria. Successful messages from the same model on the other repeat matched 2 of 13 and 0 of 9 texts after trimming outer whitespace. Both hits came from one calendar description. Matching words and matching intent are separate questions.

See the [study guide](studies/reference_coverage/README.md) for sample overlap, annotation procedures, limitations and the difference between replaying a write and generating a new session. These observations come from simulated tasks. The analyses cannot establish rates for a deployment or verify a provider's model weights.

## Run the implementation

For the AgentDojo adapter, use an editable installation of this checkout in a fresh environment. The project retains the upstream package name `agentdojo`.

~~~sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e . pytest
python -m effectpathbench --adapter agentdojo --output runs/local/effectpath-agentdojo
python -m pytest -q tests/test_effectpathbench.py tests/test_effectguard.py tests/test_effectguard_connectors.py
~~~

The [artifact guide](ARTIFACT.md) covers the other runtime experiments. The [earlier manuscript](paper/) and [historical results](experiment_results/) are preserved for comparison. Their designs and denominators differ from the paired study.

## Attribution

AgentDojo was developed by Edoardo Debenedetti, Jie Zhang, Mislav Balunovic, Luca Beurer-Kellner, Marc Fischer and Florian Tramèr. See the [upstream paper](https://arxiv.org/abs/2406.13352), [documentation](https://agentdojo.spylab.ai/), [citation](CITATION.bib) and [license](LICENSE). The study guide identifies the origin and scope of the additional materials.
