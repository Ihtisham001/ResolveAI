# ml/data/

Raw datasets are **never committed**: they are downloaded into `ml/data/raw/` (git-ignored) by a
script that verifies each file against the checksum committed in [manifest.json](manifest.json).
Only the records about the data live in git.

| File | What it is |
|---|---|
| [manifest.json](manifest.json) | Per dataset: source, pinned revision, licence, retrieval date, file sizes and sha256, and the measured statistics |
| [LICENSES.md](LICENSES.md) | Licence and attribution record for every candidate dataset, with the decision taken |
| [cards/](cards/) | One data card per acquired dataset |
| [LABEL_MAPPING.md](LABEL_MAPPING.md) | Source labels → ResolveAI categories (provisional until P5-T3) |

## Acquired datasets

| ID | Dataset | Licence | Rows | Revision |
|---|---|---|---:|---|
| D1 | [Bitext customer support](cards/D1_bitext.md) | CDLA-Sharing-1.0 | 26,872 | `430d1a8` |

D2–D6 were evaluated and are **not** acquired; see [LICENSES.md](LICENSES.md).

## Acquire and verify (reproducible)

Needs [uv](https://docs.astral.sh/uv/) and network access to huggingface.co. From `ml/`:

```bash
uv sync                                          # dev tools only; the scripts need no packages
uv run python -m resolveai_ml.data.acquire D1    # download into data/raw/D1/, verify sha256
uv run python -m resolveai_ml.data.verify        # offline: re-hash and re-measure every file
```

- A download is moved into `data/raw/` only if its sha256 matches `manifest.json`; otherwise it
  is deleted and the command fails. Files already present and matching are not downloaded again.
- URLs are pinned to an upstream commit, so the same bytes come back.
- **Adding a dataset:** first record its licence in LICENSES.md and get it approved; then add it to
  `src/resolveai_ml/data/sources.py`, run `acquire <ID> --pin` once, review the new
  `manifest.json` entry and commit it with a data card.
