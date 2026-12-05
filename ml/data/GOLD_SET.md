# Gold evaluation set: sampling specification (P5-T2)

Approved 2026-12-05. The sampling script and the labelling are **P5-T3**; this page fixes the
rules beforehand so they cannot be tuned to the results.

## Role (unchanged from the Phase 0 plan)

About **600 tickets, labelled by hand** into ResolveAI's 8 categories, **never used for training
or tuning**, and the **headline metric** for the classifier (AI_ML_STRATEGY §2.2). It is always
reported separately from the optimistic held-out scores on the training data.

## Source

**D7 ABCD, test and dev splits only** ([data card](cards/D7_abcd.md)). The text is
**human-written role-play** by crowd workers for a fictional store, **not real customer tickets**;
every report says so. Training uses only ABCD's train split, so no conversation is in both.
Model tuning uses cross-validation on the training data, never ABCD's dev split.

## Sampling

| Rule | Value |
|---|---|
| Pool | D7 test + dev conversations with a non-empty ticket and a mapped (not open) provisional category |
| Ticket text | `resolveai_ml.eda.text.abcd_ticket` (customer turns before the first action, ≤ 3, identity scrubbed) |
| Strata | the provisional category ([LABEL_MAPPING.md](LABEL_MAPPING.md)) |
| Size | **75 per category × 8 = 600** (the smallest pool, Refund Requests, has 102: EDA §7) |
| Order within a stratum | shuffled with seed **42**; take the first 75 whose normalised ticket is not already chosen |
| Recorded | conversation ids, split, provisional category (committed as ids only; no text) |

Stratifying by the provisional category only balances the sample: the **gold label is what the
labeller reads in the text**, not the flow. Tickets the labeller cannot place get "unclear" and
are reported, not forced into a category.

## Labelling (P5-T3)

- A written guide with definitions, boundary rules (for example Refund Requests vs Product
  Complaints, and order changes) and examples per category, finished before labelling starts.
- The labeller sees only the ticket text: not the flow, subflow or provisional category.
- A second pass on 15% (90 tickets) a few days later; agreement reported as Cohen's κ.
- Agreement between the gold labels and the provisional mapping is reported as a check on the
  mapping, and disagreements are listed.
- Sentiment labels (negative / neutral / positive) may be added in the same pass for P5-T6; a
  decision for P5-T3.
