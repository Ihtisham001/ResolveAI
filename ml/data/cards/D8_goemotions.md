# Data card: D8 GoEmotions (sentiment, P5-T6)

Figures below were measured by `resolveai_ml.data.verify` ([../manifest.json](../manifest.json))
and the frozen sentiment map in `labels.py`.

## Source

| | |
|---|---|
| Name | GoEmotions |
| Provider | Google Research (Demszky et al., "GoEmotions: A Dataset of Fine-Grained Emotions", ACL 2020, https://aclanthology.org/2020.acl-main.372) |
| Source | https://github.com/google-research/google-research/tree/master/goemotions |
| Revision | `7951440944924ac61b6e2f9a2a3c715834005c40` (2026-04-14; the latest commit touching `goemotions/data`) |
| Files | `goemotions/data/emotions.txt`, `train.tsv`, `test.tsv` (the dev split is not acquired) |
| sha256 | in [../manifest.json](../manifest.json) |
| Retrieved | 2026-12-05 (UTC) |
| Licence | Apache 2.0: see [../LICENSES.md](../LICENSES.md) |

## Contents (measured)

- **train 43,410 and test 5,427 Reddit comments**, each with one or more of 27 emotions or
  *neutral*, kept by the authors only where at least two raters agreed. Multi-label rows: 7,102
  (train), 837 (test). Names are masked as `[NAME]` by the authors.
- Sentiment via the authors' own grouping (`GOEMOTIONS_SENTIMENT`; a row counts only when all its
  emotions agree):

| Split | Negative | Neutral | Positive | **Usable** | Mixed (left out) | Ambiguous (left out) |
|---|---:|---:|---:|---:|---:|---:|
| train | 8,133 | 12,823 | 15,216 | **36,172** | 3,380 | 3,858 |
| test | 1,070 | 1,606 | 1,863 | **4,539** | 400 | 488 |

## How we use it

- **train:** training and cross-validated tuning of the trained sentiment baseline (P5-T6 PR 2).
- **test:** evaluated once, after selection, for both the trained baseline and the pretrained
  comparison model. Never trained or tuned on.
- Never used by the ticket classifier; a test fails if preprocessing refers to it.

## Limits

- Reddit comments, not support tickets: the sentiment results are out of domain, and every report
  says so. There is no human-labelled customer-support sentiment set we may use (P5-T6 research,
  AI_ML_STRATEGY §3.2).
- "Neutral" means no emotion was expressed, close to our guide's definition (a problem stated
  factually is neutral).
- The authors note biases: Reddit's user base, annotators were native English speakers in India.

## Attribution

"GoEmotions, Google Research, Apache License 2.0" with the citation above. We do not redistribute
the data; it stays in git-ignored `ml/data/raw/D8/`.
