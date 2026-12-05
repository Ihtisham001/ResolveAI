# ResolveAI — Model evaluation

Summary of every model's evaluation, one section per component. The numbers come from the
generated reports linked in each section; a test checks that the classifier's headline figures
here match `ml/reports/classifier/heldout.json`. Rules: AI_ML_STRATEGY §1 and §2.5.

## Ticket classifier (P5-T5)

**Model:** TF-IDF word 1–2-grams + character 3–5-grams, logistic regression (`C3`), trained on
D1 Bitext train + D7 ABCD train, chosen by a rule frozen before any experiment.
[Evaluation report](../ml/reports/classifier/EVAL_REPORT.md) ·
[model card](../ml/reports/classifier/MODEL_CARD.md).

| Evaluation | Rows | Labels | Macro-F1 [95% CI] | Accuracy |
|---|---:|---|---|---|
| Grouped 5-fold CV, out-of-fold (selection set) | 26,340 | source labels | 0.980 (slightly optimistic: also used to select) | 0.985 |
| D1 held-out (grouped) | 4,603 | source labels | 0.999 [0.998–1.000] (optimistic: templated text) | 0.999 |
| **ABCD dev + test** (headline held-out) | 2,005 | dataset scenario, mapped | **0.940** [0.928–0.952] | 0.947 |
| **BANKING77 mapped subset** (independent, other domain) | 1,000 | human intent annotations, mapped | **0.661** [0.623–0.692] | 0.638 |

- **What the two held-out results mean.** ABCD dev + test was never used for training, tuning
  or selection, but it shares the training source and mapping, and its labels are role-play
  scenarios, not readings of the text: it measures generalisation to unseen conversations of a
  familiar source. BANKING77 has human labels from its authors but is banking text in five of
  our eight categories: it shows how much the model loses on unfamiliar wording (0.940 → 0.661),
  and 13.3% of its rows were predicted as a category it has no rows for.
- **A D1-only model** scores 0.282 on ABCD dev + test and 0.441 on BANKING77: D7's training
  data is what makes the model usable on human-written tickets.
- **Review threshold 0.60** (unchanged): on ABCD dev + test it keeps 95.6% of tickets at 0.969
  accuracy; on BANKING77 it keeps 65.4% at 0.743 and sends the rest to an agent, so the
  threshold does part of its job on unfamiliar text.
- **Not available:** a hand-labelled gold set and any human agreement score (κ). Labelling was
  deferred (ml/data/GOLD_SET.md). No model output, rule output or AI-generated label was used as
  ground truth anywhere.
- **Not claimed:** accuracy on real customer tickets.

## Sentiment (P5-T6)

**Model:** TF-IDF word 1–2-grams + character 3–5-grams, logistic regression (`S3`), trained on
GoEmotions train (Reddit comments; Apache 2.0), chosen by a rule frozen before any run; it ships
whatever the pretrained comparison shows. [Report](../ml/reports/sentiment/SENTIMENT_REPORT.md) ·
[model card](../ml/reports/sentiment/MODEL_CARD.md).

| Evaluation | Rows | Macro-F1 [95% CI] | Accuracy |
|---|---:|---|---|
| Grouped 5-fold CV on train (selection) | 36,148 | 0.712 | 0.724 |
| **GoEmotions test, trained model** | 4,537 | **0.726** [0.713–0.739] | 0.735 |
| GoEmotions test, pretrained RoBERTa (comparison only, not tuned) | 4,537 | **0.631** [0.617–0.644] | 0.637 |
| GoEmotions test, class-prior dummy | 4,537 | 0.194 | 0.411 |

- **Out of domain.** No licensed, human-labelled customer-support sentiment set exists, so the
  only measured text is Reddit comments with the dataset raters' emotions, grouped into three
  sentiments by the dataset's authors. Support-ticket sentiment is not measured.
- The pretrained tweet model, run once without tuning, scores lower on these rows: it predicts
  *negative* far more often (recall 0.893, precision
  0.497) and finds GoEmotions' *neutral* hard (F1
  0.526). That reflects different label definitions as much as
  model quality, so it is no general ranking of the two.
- Calibration (ECE): trained 0.032, pretrained 0.130.
- Behaviour checks: 28 of 30 handwritten support sentences (authored
  test cases, not a benchmark).
- Deployment: 6.3 MB; p50 0.54 ms per text on one CPU thread.

