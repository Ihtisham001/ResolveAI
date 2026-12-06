# ml/data/

Raw datasets, and the prepared training data in `ml/data/processed/`, are **never committed**: they are downloaded into `ml/data/raw/` (git-ignored) by a
script that verifies each file against the checksum committed in [manifest.json](manifest.json).
Only the records about the data live in git.

| File | What it is |
|---|---|
| [manifest.json](manifest.json) | Per dataset: source, pinned revision, licence, retrieval date, file sizes and sha256, and the measured statistics |
| [LICENSES.md](LICENSES.md) | Licence and attribution record for every candidate dataset, with the decision taken |
| [cards/](cards/) | One data card per acquired dataset |
| [LABEL_MAPPING.md](LABEL_MAPPING.md) | Source labels → ResolveAI categories (D1, D7 for training; D6 for evaluation only) |
| [GOLD_SET.md](GOLD_SET.md) | Gold-set sampling and labelling spec (P5-T2, P5-T3); human labelling deferred, and what evaluates the classifier instead |
| [gold/](gold/) | Gold-set sample (ids, split, stratum, page positions); no labels (human labelling deferred); never ticket text |

## Acquired datasets

| ID | Dataset | Licence | Rows | Revision |
|---|---|---|---:|---|
| D1 | [Bitext customer support](cards/D1_bitext.md) | CDLA-Sharing-1.0 | 26,872 rows | `430d1a8` |
| D7 | [ABCD](cards/D7_abcd.md) | MIT | 10,042 conversations | `6b8700c` |
| D6 | [BANKING77 test split](cards/D6_banking77.md) (evaluation only) | CC BY 4.0 | 3,080 rows | `57ec275` |
| D8 | [GoEmotions train + test](cards/D8_goemotions.md) (sentiment only) | Apache 2.0 | 48,837 rows | `7951440` |
| D9 | [Help Desk Tickets](cards/D9_helpdesk.md) (priority evaluation only) | CC BY 4.0 | 66,691 issues, 360 with text | `btm76zndnt.1` |

D2–D5 were evaluated and are **not** acquired; see [LICENSES.md](LICENSES.md).

## How the data is used

| Data | Used for | Never used for |
|---|---|---|
| D1 train, D7 train | training; grouped-CV tuning and model selection | evaluation claims beyond CV |
| D1 held-out (grouped) | optimistic in-source check | training, tuning, selection |
| D7 test + dev | headline evaluation (labels: the dataset's scenarios, mapped) | training, tuning, selection |
| D6 Banking77 test, mapped subset (1,000 of 3,080 rows) | independent out-of-domain evaluation (human intent labels, mapped by `BANKING77_EVAL`) | training, tuning, selection |
| D9 Help Desk Tickets, 356 sampled tickets with text | priority scorer evaluation against operational priorities (weak labels, mapped by `D9_PRIORITY`) | training, tuning, weights, thresholds |

Sentiment (P5-T6) uses only D8 GoEmotions: train for training and cross-validated tuning, test
(4,539 usable rows) evaluated once. It never enters the ticket classifier.

There are no human-labelled gold labels and no weak or AI-generated labels in any of these
([GOLD_SET.md](GOLD_SET.md)).

## Acquire and verify (reproducible)

Needs [uv](https://docs.astral.sh/uv/) and network access to huggingface.co and github.com. From `ml/`:

```bash
uv sync                                             # locked dependencies
uv run python -m resolveai_ml.data.acquire D1 D7 D6 D8 D9 # download into data/raw/<ID>/, verify sha256
uv run python -m resolveai_ml.data.verify           # offline: re-hash and re-measure every file
uv run python -m resolveai_ml.eda                   # regenerate reports/eda/ (P5-T2)
uv run python -m resolveai_ml.gold sample           # gold sample + local labelling batches (P5-T3)
uv run python -m resolveai_ml.preprocess            # data/processed/train.jsonl + reports/preprocess/ (P5-T4)
uv run python -m resolveai_ml.classifier train      # artifacts/<version>/ + reports/classifier/ (P5-T5)
uv run python -m resolveai_ml.classifier evaluate   # held-out: ABCD dev + test, BANKING77 (P5-T5 PR 2)
uv run python -m resolveai_ml.sentiment train       # sentiment on D8 + reports/sentiment/ (P5-T6)
uv sync --group pretrained && uv run python -m resolveai_ml.sentiment compare  # offline pretrained comparison
```

- A download is moved into `data/raw/` only if its sha256 matches `manifest.json`; otherwise it
  is deleted and the command fails. Files already present and matching are not downloaded again.
- URLs are pinned to an upstream commit, so the same bytes come back.
- **Adding a dataset:** first record its licence in LICENSES.md and get it approved; then add it to
  `src/resolveai_ml/data/sources.py`, run `acquire <ID> --pin` once, review the new
  `manifest.json` entry and commit it with a data card.
