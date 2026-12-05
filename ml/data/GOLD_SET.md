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

Decided 2026-12-05. Tools: `python -m resolveai_ml.gold` (sample, import, report); page and
instructions: [ml/labelling/](../labelling/README.md); guide: [GUIDE.md](../labelling/GUIDE.md),
written before labelling started.

- **Labels:** one of the 8 categories or *unclear*, plus sentiment (negative / neutral / positive)
  in the same pass, for P5-T6. Boundary rules 1–7 and the sentiment definitions are in the guide,
  with the points the rules do not settle listed under *Recorded ambiguities*.
- **Blind:** the page shows only the ticket text, at a position in a shuffled order (seed 4201);
  not the flow, subflow, split, conversation id or provisional category.
- **Second pass:** 90 tickets (15%) labelled again at least three days after their first label,
  in a new order (seed 4203) and without the first labels. Chosen with seed 4202: 11 per
  category (each category's 75 shuffled, the first 11 taken), plus the 12th of two categories
  drawn from the eight (in the committed sample: Delivery Issues and Technical Problems).
  Agreement is reported as Cohen's κ for category and sentiment. The import enforces the gap.
- **Gold label:** the first-pass label. The second pass measures consistency only; its
  disagreements are listed in the report, not silently merged.
- **Agreement with the provisional mapping** is reported per stratum with a confusion matrix, and
  every disagreement is listed by conversation id.
- **Committed** (`ml/data/gold/`): `sample.csv` (convo_id, split, stratum, pass1_key, pass2_key)
  and `labels-pass1.csv` / `labels-pass2.csv` (convo_id, category, sentiment, note, labelled_on).
  **Never** ticket text: the labelling batches are generated locally and git-ignored, and the
  import rejects a note that quotes its ticket (six or more consecutive words).
- **Fixed once committed:** re-running `sample` reproduces `sample.csv` byte for byte, and it
  refuses to overwrite a committed sample that a fresh draw does not reproduce.
