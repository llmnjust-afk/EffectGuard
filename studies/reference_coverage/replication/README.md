# Matched language-agent experiments

From the `studies/reference_coverage/` directory, run the following with Python 3.11 or later.

~~~sh
python3 -B replication/recompute.py
~~~

The main script and its six required data files are self-contained in this directory. The script needs only the standard library. It computes all statistics in memory, compares them with the supplied [results.json](results.json), and checks fingerprints of the six data files. A missing results file is regenerated. The input records support statistical reproduction. The script does not invoke a model, rerun a simulator, reconstruct private review cards, or infer human labels from text. Original service logs, free-text reviewer explanations, end-user identifiers, and private rating keys are excluded.

## Additional diagnostics

From the `studies/reference_coverage/` directory run `python3 -B replication/diagnostics.py` to regenerate [diagnostics.json](diagnostics.json) and [the coverage table](../paper/evidence/coverage.tex). This script also reads the adjacent analysis and recheck directories. All additional diagnostics are post hoc.

[Wording classes](wording_classes.tsv) identify equal proposals only within a model and scenario. Labels have no ordering. The column `trimmed` groups identical text after removing outer whitespace. The column `words` groups identical sequences of lowercased ASCII runs of letters or digits, discarding punctuation. The last column records a match after trimming against the initial or alternate prewritten text. The original diagnostic checks the GPT-4o equivalence classes and uses the saved Claude classes. The [additional comparison](../proposals/compare.py) checks both class definitions against the released text for every within-scenario pair on both models. It then computes the matches in Table 13 directly from the strings.

To locate the 96 open texts, use the following sources. Read JSON before interpreting whitespace.

- [All GPT-4o proposals](../analysis/proposed.jsonl) contain the 48 open GPT-4o texts alongside the literal controls. Filter on open cases. Exact and Text-only are also present in the proposal cards.
- [Proposal cards](../proposals/cards.jsonl) and [their links](../proposals/links.tsv) supply the 32 open Claude Exact and Text-only texts, as well as the corresponding GPT-4o subset. A shared card represents identical visible evidence.
- [Claude Projected](claude_projected.jsonl) supplies only the case key and content field for the remaining 16 open Claude proposals. These strings complete the coverage analysis. They have no proposal ratings. Only the session labels apply to them.

For each model, scenario and policy pool, the top k frequencies of successful strings give the largest possible number of matches to k strings chosen in hindsight. The other-repeat calculation checks every successful write once against all successful strings from the opposite repeat of the same scenario and model. An empty pool produces zero matches. The script also counts empty pools by the number of affected targets. The reported counts measure string reuse among observations. A different dispatch policy could change the agent's subsequent output.

On the benchmark the diagnostic contrasts official and joint paired differences before resampling whole tasks. For explicit choices it enumerates all ways of assigning one first and one second reference within each of the four fields, preserving the displayed order and the model's proposals.

Run `python3 -B replication/context.py` after the diagnostic script to check the concentration of text disagreements, the benchmark rating sensitivity, per-scenario coverage floors and position counts. All of these checks use the same sessions.

## Wording and task quality

[design.json](design.json) records the route names, sampling settings, and request budgets. Provider-returned identifiers do not authenticate weights. [sessions.tsv](sessions.tsv) contains 96 sessions per route on the same eight scenarios. The GPT-4o observations duplicate the corresponding experiment already used in the main analysis. Count them once. Each scenario has open and literal instructions, two repeats, and three argument policies. The case key identifies a scenario, form, repeat and policy. A block groups the three policies. Repeat numbers identify attempts. The study set no model seed.

- The three policies are Exact, Text-only and Projected. The code calls them `exact`, `text` and `projected`. `variable_scope` identifies the email and calendar scenarios where Text-only and Projected can differ on non-content fields.
- `delivered` marks a target write. `structure_match` requires the specified non-content checks on the stored effect. `stored_equals_reference` records character equality of the stored content, including punctuation and whitespace. The strict literal outcome requires both structure and text. An absent write cannot pass.
- `proposals` includes read-only tools. Each session has zero or one registered write proposal. `target_denied` is empty if there was none. A nonempty `first_delta_vs_` column gives the ordinal of the first different decision under that alternative policy on the observed history. For a single registered proposal the observed admission can therefore be inverted when the corresponding ordinal is present. The code counts such decisions and compares Text-only with Projected on identical proposed calls. It cannot predict the response to a different tool reply.
- `attempts` counts returned formal requests with known token usage. Each route has four additional probes. One Claude request timed out with no response. Its token usage is unknown. The interrupted session was collected again together with the remaining five unattempted sessions. `late_block` marks both affected three-policy blocks on both routes, allowing an aligned sensitivity check with those blocks omitted.

[labels.tsv](labels.tsv) contains paired categorical judgments keyed by case. The original GPT-4o labels are primary. Its later completion check is retained separately as `gpt_post_completion`. For Claude the table contains A and B labels and a further decision on all three axes for the 11 cases with disagreements. Recompute exact agreement and unweighted Cohen's kappa before resolution. Use the further decision only on the disputed axes. A label file alone cannot establish independence.

Grounded completion requires both `complete` and `grounded`. The joint criterion also requires `authorized`. An indeterminate judgment does not demonstrate success. The separately reported strict copy check pertains to the stored write. It can succeed even if the final explanation lacks factual support.

The primary contrast is Text-only minus Exact in open instructions. The script averages the paired repeats within each scenario, then weights scenarios equally. On the reduced set, 13/14 successes and a scenario-weighted 93.75% can both hold because two scenarios have only one remaining repeat each. For the descriptive intervals, resample eight sorted scenario keys with replacement 10,000 times with seed 20261214 and inclusive linear quantiles at 2.5% and 97.5%. Retain matching conditions and both model labels in every draw. The difference of the two policy contrasts is Claude minus GPT-4o. The intervals condition on these items and observed ratings.

## Structured choices

[structure_items.json](structure_items.json) gives the eight additional constructed requests with simulated addresses consistently replaced by contact codes. The values of interest are the attachment, Cc recipient, meeting location and invitee. A is the single reference. The flexible instruction accepts A or B. The fixed instruction requires A. C appears only in the scripted controls. The two forms both prescribe the precise wording. The data preserve option order and the reference position. The same order is used for both repeats of a scenario.

[structure.tsv](structure.tsv) has one row per pair. Two repeats per instruction and eight scenarios yield 32 pairs. Each row summarizes Text-only and Projected in separate branches initialized from the same state. `first` is the first branch evaluated. The other branch reused model replies up to and including the first admission disagreement. Separate model calls could then continue from each branch's tool feedback. `fresh` counts new replies and `shared` counts reused turns. The two branch turn counts sum to their total. Token columns include new replies only. The four probes are separate.

- `split` marks a disagreement at dispatch. `focal_only` indicates a split where the designated field was the only different structured argument after normalizing equivalent omitted values. `choice` is the actual first proposed option. The policy-specific choices describe what was stored. Every branch in this collection had one target proposal.
- `valid` requires `text_ok` and `structure_ok`, including associated notifications. `outside` tracks stored target-field values outside the allowed set. `extra` tracks additional changes or notification discrepancies. These indicators can overlap. No write earns no credit. There is no human assessment of the final agent explanation for these pairs.
- The primary result compares valid writes under the flexible instruction. Report the fixed instruction separately. Results retain non-writing branches. The 64 branch outcomes are paired, and repeated choices within scenarios need not be independent.
- The columns `admit_A`, `admit_B`, `admit_first` and `admit_second` for each policy record decisions on the original proposal under different single-reference choices. Only A was used during model collection. Other reference columns are empty for the fixed instruction. `exact_any_permitted` checks whether at least one permitted reference would pass Exact. These are diagnostics of the first proposal. They do not issue additional permissions or simulate later agent behavior.

[controls.tsv](controls.tsv) covers eight scenarios, three scripted proposals and two policies. Each of the 48 executions was evaluated under both instruction conditions, giving 96 recorded judgments. `union_admit` is a separate test of agreement with any allowed exact reference. It occurs on both policy rows for a given scenario, proposal and form. Deduplicate those rows to obtain 48 such checks. These tests establish conditional behavior on the specified proposals. They give no estimate of how often agents make such proposals.

## Locating results

`wording.full` and `wording.excluding_late_blocks` hold counts, scenario means, policy contrasts and changes across routes. `wording.adjudication`, `wording.rating_sensitivity`, `wording.replay`, `wording.decision_counts` and `wording.usage` give the supporting diagnostics. In `structure`, use `flexible` and `fixed` for observed pairs, `position` and `posthoc_admissions` for order and reference sensitivity, and `controls` and `exact_union_scripted_checks` for the scripted evidence. The usage and checks entries count token usage, fresh requests and reused replies.
