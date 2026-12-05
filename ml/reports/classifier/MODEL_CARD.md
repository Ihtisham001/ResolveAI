# Model card: clf-tfidf-lr-20261205-3bb8b66

Generated from `stats.json` by `python -m resolveai_ml.classifier train` (P5-T5); see [EVAL_REPORT.md](EVAL_REPORT.md) for every figure.

## Model

- LogReg, word 1–2 + char 3–5 (C3), parameters C=10.0, min_df=2, `class_weight="balanced"`.
- Input: ticket text passed through `prepare()` version 1 (`resolveai_ml.preprocess.text`). Output: one of 8 categories with a probability for each.
- Artifact: `ml/artifacts/clf-tfidf-lr-20261205-3bb8b66/model.joblib` (git-ignored), 1.2 MB, sha256 `98449f9342d3694e1e1c6409a451a32e3e818d3cc9d8bedf9012db0b622da7df`; `metadata.json` beside it records parameters, data hash, versions and metrics. Load only after checking the hash (joblib files execute code when loaded).
- Selected by a rule frozen before the experiments (R2 grouped-CV macro-F1; LR kept within 1.0 point of LinearSVC), before any held-out evaluation.

## Intended use

Suggesting a category for an incoming support ticket in ResolveAI, with a human agent reviewing low-confidence suggestions and able to override any of them. Not for decisions without human review, other domains or languages, or messages that are not support requests. English only.

## Training data

- D1 Bitext train split (18,411 rows; synthetic, templated) and D7 ABCD train split (7,929 rows; human-written role-play), mapped by the approved training map ([LABEL_MAPPING.md](../../data/LABEL_MAPPING.md)).
- Technical Problems and Product Complaints come only from D7.
- Excluded: the D1 held-out split, ABCD dev/test (held-out evaluation) and any training row near-duplicating one of 600 ABCD dev/test sample tickets (P5-T4); BANKING77 is evaluation only.

## Evaluation

| Set | Macro-F1 | Accuracy | Note |
|---|---|---|---|
| R2 grouped-CV out-of-fold | 0.980 | 0.985 | selection set; slightly optimistic |
| … D7 rows only | 0.952 | 0.953 | CV estimate for all 8 categories |
| D1 held-out | 0.999 [0.998–1.000] | 0.999 | optimistic: templated text |
| ABCD dev + test | 0.940 [0.928–0.952] | 0.947 | headline held-out: dataset scenario labels, same source as training |
| BANKING77 (mapped subset) | 0.661 [0.623–0.692] | 0.638 | independent human labels; banking, 5 categories |

- D1-only counterpart on D7 rows: macro-F1 0.294 (it cannot predict two categories), showing the cost of the D1 domain alone.
- Weakest category in CV: product_complaints (F1 0.949).
- Handwritten behavioural sentences: top-1 30/40, top-2 38/40, well below the CV accuracy: phrasing unlike the training sources is the main risk.

## Limitations and risks

- No real customer tickets in training or evaluation, and no human-labelled gold set (labelling deferred): there is no hand-labelled accuracy or agreement figure. Real tickets will differ in length, spelling, topics and mixtures of requests.
- Category boundaries follow ResolveAI's labelling guide; organisations that rename or add categories need retraining.
- Confidence is better calibrated on the training sources than it will be on new text; monitor override rates and the share below the review threshold (AI_ML_STRATEGY §4).

## Reproduce

`cd ml && uv run python -m resolveai_ml.data.acquire D1 D7 D6 && uv run python -m resolveai_ml.preprocess && uv run python -m resolveai_ml.classifier train && uv run python -m resolveai_ml.classifier evaluate` (seed 42; scikit-learn 1.9.1).

## Attribution

D1: Bitext – Customer Service Tagged Training Dataset for LLM-based Virtual Assistants, © Bitext, CDLA-Sharing-1.0. D7: Action-Based Conversations Dataset (ABCD), Copyright (c) 2021 ASAPP Research, MIT. D6: BANKING77, PolyAI, CC BY 4.0 (Casanueva et al. 2020). Reports contain aggregate figures and model n-gram features only.
