# Data card: D6 BANKING77 (test split, evaluation only)

Figures below were measured by `resolveai_ml.data.verify` ([../manifest.json](../manifest.json)).

## Source

| | |
|---|---|
| Name | BANKING77 |
| Provider | PolyAI (Casanueva et al., "Efficient Intent Detection with Dual Sentence Encoders", NLP4ConvAI 2020, https://arxiv.org/abs/2003.04807) |
| Source | https://github.com/PolyAI-LDN/task-specific-datasets (the authors' repository) |
| Revision | `57ec275d8078af65b7731c2a98be812d844a6d6b` (2022-04-29) |
| File | `banking_data/test.csv` only (the train split is not acquired) |
| Size | 239,961 bytes |
| sha256 | `d12d6e3bc4c3103966ae786dc435913c0c563dfa328f5a3646d0e62cfeeb474d` |
| Retrieved | 2026-12-05 (UTC) |
| Licence | CC BY 4.0: see [../LICENSES.md](../LICENSES.md) |

## Contents (measured)

- **3,080 rows** (`text`, `category`), **77 intents**, 40 rows each; no empty cells; one
  repeated text.
- Short online-banking queries, each labelled with one intent by the dataset's authors.

## How we use it

- **Evaluation only** (P5-T5 PR 2): an independent, human-labelled, out-of-domain check of the
  classifier. Never used for training, tuning, model selection or thresholds; a test fails if
  preprocessing refers to it.
- Intents are mapped to ResolveAI categories by `BANKING77_EVAL` in `labels.py`
  ([LABEL_MAPPING.md](../LABEL_MAPPING.md#d6-banking77-intent--category-evaluation-only)),
  committed before any model was run on D6. **25 intents (1,000 rows) are mapped** into five
  categories: Payment Issues 400, General Enquiries 320, Account Access 120, Refund Requests 80,
  Delivery Issues 80. The other 52 intents (2,080 rows) are excluded.

## Limits

- Banking, not e-commerce: the vocabulary differs from the training data, which is the point of
  the check, and also why its scores are not the in-domain result.
- Five of eight categories only: no Technical Problems, Subscription Issues or Product
  Complaints rows.
- The mapping is ours (a rule from intent to category). The intent labels are the authors'.

## Attribution

"BANKING77, PolyAI, CC BY 4.0" with the citation above. We do not redistribute the data; it stays
in git-ignored `ml/data/raw/D6/`.
