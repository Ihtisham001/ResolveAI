# Data card: D9 Help Desk Tickets (evaluation only, P6-T4)

Figures below were measured by `resolveai_ml.data.verify` ([../manifest.json](../manifest.json))
and the P6-T4 evaluation ([report](../../reports/priority/PRIORITY_REPORT.md)).

## Source

| | |
|---|---|
| Name | Help Desk Tickets, version 1 |
| Provider | Mohammad Abdellatif, Princess Sumaya University for Technology (Mendeley Data, DOI [10.17632/btm76zndnt.1](https://doi.org/10.17632/btm76zndnt.1), published 2025-04-22) |
| Source | https://data.mendeley.com/datasets/btm76zndnt/1 (related code: https://github.com/mohammadabdellatif/toward-performance-appraisal-automation) |
| Files | `issues.csv` (20,586,538 bytes), `sample_utterances.csv` (3,380,477 bytes); sha256 in the manifest |
| Retrieved | 2026-12-07 |
| Licence | CC BY 4.0: see [../LICENSES.md](../LICENSES.md) |

## Contents (measured)

- `issues.csv`: **66,691 issues** (January 2016 to March 2023) of an international software
  company's help desk, with masked project, reporter and assignee ids, type, **priority**,
  dates, resolution and workflow times. No ticket text. Priority: unknown 33,965, Medium 24,788,
  High 4,554, Highest 2,084, Blocker 656, Low 560, Lowest 84.
- `sample_utterances.csv`: 30,104 utterances (sentences) of the comments on **360 sampled
  issues**, with author role and a private flag. Text is masked with placeholders such as
  `ph_name`.

## How it was made

Extracted by the author from the company's PostgreSQL help-desk database and masked. The
priorities were recorded during operations (by reporters and help-desk staff), not by annotators
for a study. English, B2B enterprise-software support.

## How we use it

- **Evaluation only** of the priority scorer (P6-T4): the reporter's first public message as the
  ticket text, `issue_priority` mapped by `labels.D9_PRIORITY` (fixed before any run) as a **weak
  label**, repeat contacts from `issues.csv`. 356 tickets (dev 162, test 194 by a hash of the id).
- Never used to train, tune or set a threshold or weight.

## Limits

- Not ResolveAI's domain: enterprise software issues from business users, not e-commerce
  customers; priorities follow that company's contracts and habits.
- No subject or description field; masked text; one company.
- Few Low tickets (9 of 356).

## Attribution

"Help Desk Tickets, Mohammad Abdellatif, Mendeley Data, V1, doi:10.17632/btm76zndnt.1, CC BY 4.0".
We do not redistribute the data; it stays in git-ignored `ml/data/raw/D9/`. Reports contain
aggregate figures only.
