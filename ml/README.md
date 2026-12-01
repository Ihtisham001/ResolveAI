# ml/

**Offline** machine-learning work: dataset preparation, exploratory analysis, training,
evaluation and reports. Nothing in this folder is imported by the running application.
Online inference code lives in `backend/ml_runtime/` and only loads versioned artifacts produced here.

> **Status:** empty placeholder. ML work starts in Phase 5 (task **P5-T1**: dataset acquisition and licence verification).

Planned layout (see [AI_ML_STRATEGY.md](../docs/AI_ML_STRATEGY.md)):

```
ml/
  data/          # NOT committed (git-ignored) except data/README.md: download scripts fetch raw data
  notebooks/     # EDA (outputs cleared before commit)
  src/           # preprocessing, training, evaluation scripts
  reports/       # generated metrics, confusion matrices, model cards (committed)
  artifacts/     # trained models (git-ignored; published as GitHub Release assets)
```

Rules: fixed random seeds, recorded dataset versions/checksums, no metric is reported that a script did not produce.
