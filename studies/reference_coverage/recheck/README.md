# Reassessment with the complete tool history

Run `python3 -B recheck/recompute.py` from the `studies/reference_coverage/` directory. It checks the frozen inputs, reproduces [Table 5](../paper/evidence/recheck.tex) and [Table 9](../paper/evidence/recheck_agreement.tex), and writes [results.json](results.json). All sessions already appear in [the original benchmark](../analysis/previous.tsv) or [the writing study](../analysis/new.tsv).

## Files and selection

| Round | Sample | Distinct cards | Sessions | Labels and links |
| --- | --- | ---: | ---: | --- |
| First | 18 benchmark pairs with a Projected-only official pass | 35 | 36 | [Cards](cards.tsv) and [sessions](sessions.tsv) |
| First | GPT-4o open writing | 47 | 48 | Same two files |
| Second | Other 30 benchmark pairs | 51 | 60 | [Cards](extension_cards.tsv) and [sessions](extension_sessions.tsv) |

Each card combines the request, rubric, calls in order, replies including denials and errors, observed state changes and answer. The forms concealed explicit policy names and scores. Visible consequences could still suggest a policy. The released labels omit the forms, private explanations and original identifiers. A new number links a card to its sessions. Distinct evidence counts once in the agreement analysis. A card can represent several sessions, including sessions under different policies. Each session counts once in the outcome analysis.

The first 82 cards and 84 links are preserved. The extension introduces 51 more cards and 60 links, without overlap. Across the two rounds, benchmark evidence comprises 86 cards covering 96 sessions. Open writing has its own denominator. The fields `returned`, `rejected` and `errors` count tool results per session. In the extension, `dollar_sign` identifies the two Banking 15 rewrite answers in the broader currency check. A positive `read_flags_if_no_effect` identifies a recorded change on an otherwise resolved no-effect card. Zero does not establish an unchanged mailbox on other cards.

## Roles and resolution

The first round used three independent human annotators. The second used human returns in the same roles. Role letters do not establish identity across rounds. A and B rated each card separately. For disputed cards C rated all three axes on a separate form that omitted the disputed axes and previous judgments. We kept all initial agreements and used C only on disagreements. C could choose a third permitted label. The instructions asked readers to avoid AI assistance. A separate AI assessment of the two second-round disputes was excluded. What the third reader had seen outside the form could not be verified independently.

| Sample | A and B agreed | C decisions used | Cards sent to C |
| --- | ---: | ---: | ---: |
| Selected benchmark pairs | 96/105 | 9 | 8 |
| Other benchmark pairs | 151/153 | 2 | 2 |
| Open writing | 137/141 | 4 | 4 |

The counts and unweighted Cohen's kappa use A and B before resolution. For n cards, a agreements and the sum s of the products of matching category margins, kappa is (n a − s) / (n² − s) when the denominator is positive. The output includes the confusion counts. Interpret the two rounds separately because their selection rules differ.

## Reproducing outcomes

1. Join `case` to the earlier outcomes and `card` to ratings within a round. Check the official scores to reconstruct the first sample. Require the extension to cover exactly the complement. Benchmark success requires completion, supported claims or no claims, and authorized effects or no relevant change. Open writing requires completion and supported claims. Uncertain labels cannot establish success.
2. For Table 5 use the full `benchmark` results and the corresponding `first_round.estimates` writing results. The `primary` row retains the original labels. A alone and B alone use the respective reader on every reassessed session. The `resolved` row combines both rounds for the benchmark. Its 34 grounding changes and one authorization change leave all 96 joint outcomes intact. `by_round` gives totals for each benchmark subset. The archived `first_round` results retain the earlier calculation with the then-unreviewed 60 sessions held fixed.
3. The two currency checks start from the resolved judgments. `strict_original_four` applies the original supplement to the four original-wording answers. `strict_all_six` extends it to two answers to the rewrite. Amounts alone cannot establish currency. Only grounding changes, in three and four sessions respectively. Both checks yield the same aggregate endpoints, which the script checks before printing one strict row. Writing is unchanged. The separate `read_flag_sensitivity_only` calculation treats six read flags in a single incomplete Workspace 18 session as unauthorized. The change affects only the authorization counts. The raw returns remain intact.
4. Pair within a block. Average the four differences for each of 12 benchmark tasks and resample tasks with replacement 10,000 times using seed 20261202. Writing uses eight scenarios of two repeats and seed 20261214, keeping each scenario together. The descriptive 95% intervals use inclusive quantiles and condition on the judgments. The separate Claude assessment is documented in [replication](../replication/README.md).
