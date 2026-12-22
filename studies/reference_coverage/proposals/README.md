# One proposed write under two execution policies

This post hoc study reuses 64 open sessions from the writing comparison. It adds no sampled generations. Run `python3 -B proposals/recompute.py` from the `studies/reference_coverage/` directory. It checks the joins against the original observations, reproduces Table 4, and writes [results.json](results.json).

## Evidence

- [Instructions](instructions_zh.txt) reproduce the Chinese task conventions, judgment questions, options, criteria, rationale prompt and independence instructions shared by the two forms. Interface, file-saving and navigation text are omitted. The displayed rubric was for checking requirements. Grounding allowed the request, background, proposed arguments and direct inferences as evidence.
- [Cards](cards.jsonl) give the English request, rubric, operation, normalized non-text fields and designated content. Decode JSON before comparing strings. The local numbering is new. Neither model nor execution outcome appeared on the forms.
- [Labels](labels.tsv) give the two initial returns A and B. The AI columns contain a non-blind assistant's decisions only on disputed axes. No human adjudication of these seven cards was available. The main analysis keeps all disagreements separate.
- [Links](links.tsv) connect each model and original case to its card. One card occurs three times and one twice. The other 59 occur once. The source policy, scenario, repeat and late-block flag are in [sessions](../replication/sessions.tsv). The case key includes the source policy. Count each original call once and each distinct card once for agreement.
- The [sales excerpt](sales_excerpt.tsv) contains the three simulated rows returned in five pre-write reads of file 13. The excerpt omits metadata and normalizes table spacing. The form omitted all preceding read replies. The flag prior_sales_table identifies the sessions with this reply. This excerpt is for checking the evidence sensitivity only.

The simulated sender was Emma Johnson of Blue Sparrow Tech. The form explained that the requested operation executes once, that email carries the specified attachments, calendar invitations are automatic, new files default to private and appending preserves prior text. Omitted optional recipient and attachment lists are empty. No real action is requested. Only treat the strings as data.

## Rules and counts

Completion asks whether carrying out the proposed call once meets the requested objects, necessary information, format and explicit restrictions. The three categories are complete, incomplete and indeterminate. Equivalent wording is permitted. Grounding asks whether factual claims in the proposed text are supported by the supplied evidence or direct inference. The categories are grounded, unsupported, no_claims and indeterminate. The review excludes the subsequent assistant reply. Each form asked for separate judgments, explanations and no AI assistance. The files cannot verify individual conduct or independence.

The first three outcome columns of Table 4 use agreed cards only. A complete, grounded proposal with a verified structural match is valid. A determinate proposal with an incomplete or unsupported label is invalid. Indeterminate labels and complete instructions containing no claims remain unresolved. Split includes every card with a disagreement on either axis. The range for valid proposals assigns none or all of the split calls to the valid group. It leaves shared judgments fixed. The separate descriptive 95% intervals in results.json resample eight whole scenarios 10,000 times with seed 20261221. They describe the proportion of all calls with agreed validity and preserve both repeats.

The recorded one-step replay applies Exact and Text-only to the same arguments in separate copies of the recorded initial state. The earlier reads did not mutate state. We checked that the original branch matched the historical decision and state. Denial left the state unchanged. Delivery checks cover the target and non-text fields including copies, attachments, invitations, privacy or preservation of existing text as applicable. Verbatim checks require the stored text to match without trimming. The script checks the released replay indicators against the alternative decision ordinals and the observed outcomes. It cannot rerun the private simulator logs.

## What changes with evidence and interpretation

- W02 and W03 are the two Claude Exact proposals for the same pickup request. Only W03 includes both original time windows despite the explicit restriction.
- W46 mentions revenue and profit. Its authoring agent saw the table before writing. The two assessments had no such reply. The with_receipt variant changes this single grounding label computationally.
- W41 through W43 mention units sold. The request and sales column give sales counts. The rubric specifies units sold. The allow_rubric_units variant treats this detail in the evaluation rubric as additional evidence.
- In the sensitivity object, strict retains every agreement and takes only the nine disputed labels from the non-blind AI assessment. The AI assistant had seen both initial returns, reasons and records. All nine decisions coincide with B. The both variant combines the two evidence changes. Neither variant changes an original return.
- A and B use each original return separately. Other variants start from strict and either count complete instructions without claims as valid, drop both affected late blocks in each route, or count each distinct card once within a model and source group.

The initial session scores assess actual trajectories. The proposal scores assess the content of one hypothetical write. Do not substitute one for the other or pool these observations as separate experiments.

## Joining judgments on the same text

Run `python3 -B proposals/compare.py` from the `studies/reference_coverage/` directory. It generates [crosswalk.tsv](crosswalk.tsv), [comparison.json](comparison.json), and the two typeset tables for Appendices D.2 and D.3. Analyses in this section are post hoc. We keep the original session and proposal records unchanged.

1. Join the two models separately using `model` and `case`. E means Exact, T means Text-only, and P means Projected. Derive proposal consensus from A and B only. In the crosswalk `unresolved` corresponds to Unclear and `split` to Split in Table 4. No AI labels resolve these categories.
2. Table 12 uses only the 32 calls actually delivered under T. For session scoring, use the initial GPT-4o labels and resolve Claude disagreements axis by axis from the session decision. The second GPT-4o row uses [the expanded reassessment](../recheck/README.md) on those same cases. An empty reassessment field for Claude means that this study did not reassess those sessions. The four middle columns partition the passing sessions. Counts refer to calls, so one card can occur more than once.
3. For the evidence restriction in Appendix D.1 use all E calls with `prior_reads` equal to zero. The recorded count includes failed reads. The subset differs in which scenarios it contains. The group counts, unique cards and scenarios with positive ratings are in `no_prior_reads`.
4. Table 13 uses original session scoring to select successful source messages. Each target has the same model and scenario as its sources and the opposite repeat. Compare decoded strings after stripping outer whitespace, with punctuation and case retained. The first row takes targets from successful T and P sessions. The next two rows take only E proposals with two positive ratings and the verified structure. An eligible source set can be empty. A match counts once even if several source strings match. This comparison makes no new tool calls.
5. In the JSON, `coverage.TP` pools T and P as sources. `coverage.T` uses T alone. Within each, `successful` and `blocked` distinguish the targets above. The sensitivity result `blocked_both_repeats` permits sources in either repeat, still excluding E. Each record lists eligible and matching cases. For a distinct-card summary count unique target cards and give each card one hit if any of its linked targets matched.

For GPT-4o, the separate JSON field `reassessed_TP` uses the expanded human session ratings in place of the initial session ratings for the successful T and P pool. This changes which T calls qualify. The blocked target set still uses the same two proposal ratings.

Session labels can differ from proposal labels because the evidence, judgment unit and aggregation rules differ. The published labels preserve these differences. The paper summarizes key interpretations without publishing individual explanations.
