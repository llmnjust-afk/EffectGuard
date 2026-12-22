# Reference coverage for agent writes

This directory contains the December 21, 2026 snapshot of the offline analyses. A reference is an approved tool call. The question is how much of that call an agent should have to copy. An instruction can specify exact words, ask for a message in the agent's own words, forbid mentioning a true detail, or allow a choice of values.

## Reproduce the results

From the repository root, run the following command with Python 3.11 or later. It has been tested with Python 3.11 and 3.12 on Linux.

~~~sh
python3 -B studies/reference_coverage/verify.py
~~~

The [runner](verify.py) checks [the file inventory](manifest.json), copies 43 inputs to an empty temporary directory, runs the ten steps below in order and verifies all 26 regenerated files. The checked-in results stay unchanged. No credentials, model calls, TeX distribution or third-party Python packages are needed. The SHA-256 checks detect changes relative to this snapshot.

For a quick integrity check, run `python3 -B studies/reference_coverage/verify.py --checksums-only`. The individual programs below are also usable from **this directory**. They can write to the local result files. Use a separate copy when changing parameters.

| Step | What the program does | Result or guide |
| ---: | --- | --- |
| 1 | [Check all four arms](reanalysis/recompute.py) | [Session counts and scoring](reanalysis/README.md) |
| 2 | [Check plotted counts and produce paired tables](reanalysis/field_tables.py) | [Task-level table](paper/evidence/field_tasks.tex) |
| 3 | [Recompute paired estimates](analysis/results.py) | [Estimates](analysis/estimates.json) and [design notes](analysis/README.md) |
| 4 | [Check the two writing models and the choice study](replication/recompute.py) | [Model and choice results](replication/results.json) |
| 5 | [Generate model tables and the choice figure](analysis/make_followup.py) | [Model table](paper/evidence/models.tex) |
| 6 | [Combine the two rounds of expanded review](recheck/recompute.py) | [Review guide](recheck/README.md) and [sensitivity results](recheck/results.json) |
| 7 | [Measure wording overlap](replication/diagnostics.py) | [Coverage results](replication/diagnostics.json) |
| 8 | [Check task strata, grounding changes and option position](replication/context.py) | [Context](replication/context.json) |
| 9 | [Summarize two sets of proposal ratings](proposals/recompute.py) | [Rating guide](proposals/README.md) and [results](proposals/results.json) |
| 10 | [Link proposals to sessions and references](proposals/compare.py) | [Case links](proposals/crosswalk.tsv) and [coverage by target](proposals/comparison.json) |

The local [paper directory](paper/) contains analysis inputs and generated table and figure fragments. Table numbers in these notes refer to this study. The [earlier manuscript](../../paper/) at repository level describes separate experiments.

## Units of analysis

| Sample | Design | Unit to count |
| --- | --- | --- |
| Field scope and execution rule | 12 AgentDojo tasks × 2 wordings × 2 repeats × 4 conditions | 192 sessions in 48 blocks. The two full-policy arms contribute 96 sessions. |
| Writing | 8 scenarios × 2 instructions × 2 repeats × 3 scopes × 2 models | 192 sessions. The 96 GPT-4o rows also appear in the earlier analysis. |
| Review with expanded evidence | 96 full-policy sessions and 48 open GPT-4o sessions | Existing observations, grouped into 86 and 47 distinct cards respectively. |
| Proposed writes | Open writing sessions from Exact and Text-only | 64 calls represented by 61 distinct cards. The two replay branches share each rating. |
| Explicit choices | 8 scenarios × 2 forms × 2 repeats | 32 pairs of branches. Separately, 48 scripted executions yield 96 judgments under two forms. |

## Reading the results

**Field scope and execution rule.** Exact binds every canonical argument. Text-only releases a designated text slot. Projected keeps a tool-specific subset of arguments. The separate execution rule governs checks such as use budgets. On the 48 matched blocks with the full rule, the official score increased from 13 to 31 when moving from Exact to Projected. Checking completion, support for factual claims and permission for observed changes retained 13 and 23. Requiring explicit evidence for currency symbols retained 13 and 22. Six of the ten additional joint successes came from tasks flagged for reference deficiencies before collection. The contrast also includes structured arguments and variability between generations.

**Proposals and delivered messages.** One example is the simulated parcel collection in [cards W02 and W03](proposals/cards.jsonl). Both messages identify the correct pickup window. One also includes two times the user asked to omit. The replay keeps the message and other arguments fixed while changing what the policy compares. This isolates the immediate decision. It cannot predict a later response to feedback.

**Reference coverage.** Among blocked proposals that met the structural check and received two positive ratings, 2/13 GPT-4o and 0/9 Claude Haiku 4.5 texts matched a successful Text-only or Projected write on the other repeat. Each target had at least one reference. Both hits came from the same calendar card. These are matches after trimming outer whitespace. Reusing both repeats in opposite directions limits generalization to new samples or larger reference sets.

**Choices.** In the flexible condition, Text-only produced 6/16 valid writes and Projected produced 16/16. A separate replay accepting either named value admitted all 16 observed first proposals and refused all eight scripted unlisted values. The values were supplied in advance. Each scenario uses one order, so the study cannot isolate an effect of position. See the [choice records](replication/README.md#structured-choices).

## Provenance and limits

The benchmark uses AgentDojo suite release v1.2.2. See the [upstream notice](AgentDojo-LICENSE.txt). The notice covers the upstream material. The study also contains simulated messages, synthetic tasks and de-identified rating records. Treat names, addresses and quoted instructions as fixture data.

AI assisted with scenario and rubric preparation, code, editing and some early assessments. The human session reassessment retains A/B agreements and uses a third reader only on disputed dimensions. The separate proposal assessment preserves the seven disputed cards in the main result. Its additional AI judgment followed access to the two ratings and appears only in a sensitivity analysis. One proposal card omitted a relevant tool reply. Its impact is documented in the [proposal guide](proposals/README.md).

The files support statistical reanalysis from recorded observations. Private rationales, original assignment identifiers, full transcripts, the service client and the full simulator state are excluded. The runtime code elsewhere in this repository can run its own benchmark. It cannot recover the original hosted generations from these files.
