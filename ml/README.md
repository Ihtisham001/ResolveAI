# ml/

**Offline** machine-learning work: dataset preparation, exploratory analysis, training,
evaluation and reports. Nothing in this folder is imported by the running application.
Online inference code lives in `backend/ml_runtime/` and only loads versioned artifacts produced here.

> **Status:** P5-T1 done: dataset licences verified and D1 acquired reproducibly (see
> [data/README.md](data/README.md)). EDA, labelling and training follow (P5-T2 onwards).

Run from `ml/` with [uv](https://docs.astral.sh/uv/): `uv sync`, then `uv run ruff check .` and
`uv run pytest` (offline; CI runs both). Dataset commands are in [data/README.md](data/README.md).

Planned layout (see [AI_ML_STRATEGY.md](../docs/AI_ML_STRATEGY.md)):

```
ml/
  data/          # NOT committed (git-ignored) except data/README.md: download scripts fetch raw data
  notebooks/     # EDA (outputs cleared before commit)
  src/           # resolveai_ml: data acquisition (P5-T1), later preprocessing, training, evaluation
  reports/       # generated metrics, confusion matrices, model cards (committed)
  artifacts/     # trained models (git-ignored; published as GitHub Release assets)
```

Rules: fixed random seeds, recorded dataset versions/checksums, no metric is reported that a script did not produce.
