# ml/

**Offline** machine-learning work: dataset preparation, exploratory analysis, training,
evaluation and reports. Nothing in this folder is imported by the running application.
Online inference code lives in `backend/ml_runtime/` and only loads versioned artifacts produced here.

> **Status:** P5-T1 and P5-T2 done: dataset licences verified, D1 and D7 acquired reproducibly
> ([data/README.md](data/README.md)), and the [EDA report](reports/eda/EDA_REPORT.md) generated.
> P5-T3 closed without human labels (owner's decision): the guide and labelling tools stay in
> [labelling/](labelling/README.md) for optional use; see [data/GOLD_SET.md](data/GOLD_SET.md). P5-T4 done: preprocessing builds the training data
> ([report](reports/preprocess/PREPROCESS_REPORT.md)). P5-T5 PR 1: classifier trained and
> evaluated ([evaluation report](reports/classifier/EVAL_REPORT.md),
> [model card](reports/classifier/MODEL_CARD.md)); PR 2 (done): held-out evaluation on D7 test + dev
> and a Banking77 subset (`classifier evaluate`; [summary](../docs/MODEL_EVALUATION.md)). P5-T6 done: sentiment
> baseline on GoEmotions ([report](reports/sentiment/SENTIMENT_REPORT.md)); the pretrained
> comparison needs `uv sync --group pretrained` (offline only).
> The embedder parity fixture (P6-T1) needs `uv sync --group embedder`:
> `uv run python -m resolveai_ml.embedder.fixture` writes `backend/tests/fixtures/embedder_parity.json`.
> P6-T2 done: similar-ticket evaluation (TF-IDF vs MiniLM vs bge-small, threshold on D7 dev only):
> `uv run --group embedder python -m resolveai_ml.similarity evaluate`
> ([report](reports/similarity/SIMILARITY_REPORT.md); intent similarity, not duplicate accuracy).
> P6-T4: priority scorer evaluation on D9 operational priorities (weak labels, untuned):
> `uv run python -m resolveai_ml.priority evaluate` ([report](reports/priority/PRIORITY_REPORT.md)).

Run from `ml/` with [uv](https://docs.astral.sh/uv/): `uv sync`, then `uv run ruff check .` and
`uv run pytest` (offline; CI runs both). Dataset commands are in [data/README.md](data/README.md).

Layout (see [AI_ML_STRATEGY.md](../docs/AI_ML_STRATEGY.md)):

```
ml/
  data/          # raw data NOT committed (git-ignored); dataset cards, licences and manifest are
  demo_kb/       # synthetic Northwind Goods knowledge base and retrieval questions (P7-T3)
  labelling/     # gold-set labelling guide and local page (P5-T3); batches with text are git-ignored
  src/           # resolveai_ml: data acquisition (P5-T1), EDA (P5-T2), gold set (P5-T3), preprocessing (P5-T4), classifier (P5-T5)
  reports/       # generated metrics, confusion matrices, model cards (committed)
  artifacts/     # trained models (git-ignored; published as GitHub Release assets)
```

Rules: fixed random seeds, recorded dataset versions/checksums, no metric is reported that a script did not produce.
