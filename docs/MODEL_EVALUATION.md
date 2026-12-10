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

## Similar tickets (P6-T2)

**What is measured:** intent-level similarity, with the datasets' authors' intent labels as
**weak supervision** (two tickets are relevant when they share an ABCD subflow or a BANKING77
intent). **This is not a duplicate-detection accuracy figure**: same-intent tickets are usually
different customers with different problems, and no real duplicates are in these datasets.
No pair was labelled by hand or by a model. [Report](../ml/reports/similarity/SIMILARITY_REPORT.md).

Every unordered pair in each corpus is scored. Thresholds (precision ≥ 0.85) are chosen on D7 dev
only and applied unchanged; the recommendation rule (highest D7 dev PR-AUC, keep the shipped
MiniLM unless beaten by more than 0.02) was fixed before the run. Test intervals: 200 ticket-level
bootstrap resamples.

| Corpus | Method | PR-AUC [95% CI] | Hit@1 | Hit@5 | MRR@10 |
|---|---|---|---|---|---|
| D7 ABCD dev (selection) | TF-IDF / MiniLM / bge-small | 0.332 / 0.447 / 0.451 | 0.649 / 0.790 / 0.772 | 0.882 / 0.914 / 0.923 | 0.751 / 0.845 / 0.837 |
| D7 ABCD test | TF-IDF | 0.292 [0.261–0.331] | 0.654 | 0.886 | 0.750 |
| | **MiniLM (shipped)** | **0.409** [0.375–0.448] | 0.788 | 0.911 | 0.841 |
| | bge-small | 0.383 [0.350–0.423] | 0.778 | 0.921 | 0.839 |
| D6 BANKING77 test (out of domain) | TF-IDF | 0.109 [0.101–0.118] | 0.488 | 0.763 | 0.604 |
| | **MiniLM (shipped)** | **0.444** [0.424–0.462] | 0.888 | 0.959 | 0.918 |
| | bge-small | 0.520 [0.502–0.537] | 0.902 | 0.966 | 0.930 |

- **Outcome by the rule:** MiniLM is kept, threshold **0.957** (cosine). Both embedders beat
  TF-IDF clearly; MiniLM and bge-small are close in-domain, bge-small is ahead out of domain.
- **Operating point:** MiniLM's threshold rests on 22 D7 dev pairs (recall 0.002); on D7 test it
  gives precision 0.944 [0.681–1.000] at recall 0.002 and a suggestion for 2.9% of tickets.
  bge-small meets the same target on dev at recall 0.104 (test: precision 0.803, recall 0.081).
  The threshold is a starting point, configurable per organisation.
- **Limits:** role-played in-domain text (ABCD) and short banking queries (BANKING77); intent
  labels stand in for relevance; ONNX vs PyTorch parity ≤ 3.9e-07 for both embedders.

## Priority recommendation (P6-T4)

**What is measured:** agreement of the shipped rules (`priority-rules-v1`, untuned) with the
**operational priorities** a B2B software help desk recorded (D9, Mendeley "Help Desk Tickets",
CC BY 4.0; mapping fixed before the run). These are **weak, out-of-domain labels**: agreement, not
accuracy. [Report](../ml/reports/priority/PRIORITY_REPORT.md).

| Half | Tickets | Agreement [95% CI] | Quadratic kappa [95% CI] | Within one level | Always Medium agreement |
|---|---:|---|---|---|---|
| dev | 162 | 0.309 [0.241–0.377] | 0.015 [−0.080–0.109] | 0.691 | 0.438 |
| **test** | 194 | **0.273** [0.211–0.340] | **0.079** [0.001–0.154] | 0.737 | 0.423 |

- **The rules agree with this company's priorities less often than leaving every ticket at Medium,
  and their ordinal agreement is close to chance.** Disagreements are mostly lower ratings (134 of
  141 on the test half): security and urgency terms are rare in this B2B text (urgency 6%,
  security 0%), and categories come from an e-commerce classifier.
- Nothing was tuned in response (owner's decision). How the rules suit ResolveAI's own e-commerce
  tickets is not measured; unit tests check each rule as specified (FR-4.2 to FR-4.4).
- The recommendation is advisory: it is shown with every reason and applied only by an agent.

## Knowledge base retrieval (P7-T3)

**What is measured:** whether the shipped search (`hybrid_search`, as the API runs it) finds the
article that answers a question, on a **synthetic, self-authored** demo KB (25 articles for the
fictional Northwind Goods; 66 in-scope + 16 out-of-scope questions written before the first
run). The same author wrote articles and questions, so this is an upper-bound sanity check, not
performance on a real company's KB. [Report](../ml/reports/rag/RETRIEVAL_REPORT.md).

| Test half (33 questions) | Recall@1 | Recall@5 | MRR@10 [95% CI] |
|---|---|---|---|
| **Hybrid (shipped)** | 0.818 | 1.000 | 0.877 [0.786–0.960] |
| Meaning only | 0.879 | 1.000 | 0.929 [0.853–0.985] |
| Keywords only | 0.636 | 0.848 | 0.728 [0.592–0.849] |

- The first run exposed a bug: keyword retrieval AND-ed every word of a question, so it found
  the right article for 3% of questions and hybrid equalled meaning only. Keywords are now OR-ed;
  this change was made after seeing that run on both halves (recorded in the report's History).
- On these paraphrased questions hybrid ranks slightly below meaning only (intervals overlap).
  No mode was chosen on these numbers; hybrid stays as designed for exact terms.
- **Sufficiency threshold** for the reply assistant, chosen on dev only: top passage similarity
  below **0.427** → "not enough information". Test: 85% of in-scope questions answered, 90% of
  out-of-scope questions declined (10 out-of-scope test questions: a coarse estimate).

## Reply assistant (P7-T4): automatic checks only

The shipped assistant (`qwen2.5:7b` via Ollama, prompt `reply-v1`, sufficiency gate 0.427) on the
demo questions asked as tickets. **Automatic checks only** (owner's decision): no faithfulness or
correctness score is claimed; every draft is published for reading.
[Report](../ml/reports/rag/GENERATION_REPORT.md) · [drafts](../ml/reports/rag/generation-drafts.jsonl).

| All 82 questions | Result |
|---|---|
| Out-of-scope questions declined | **16 of 16** (all by the gate) |
| In-scope questions answered | 74% (test 82%); the rest declined by the gate (18%) or the model (8%) |
| Answered drafts citing only existing sources | 100% |
| Answered drafts citing an expected article | 96% |
| Answered drafts with no uncited number, price or time | **55%** |
| Latency (retrieval + generation, M2 Pro) | median 2.1 s, p90 2.8 s |

- The main weakness: the model usually cites once at the end of a paragraph, not after each
  sentence, so sentences with numbers are flagged. The agent sees the flagged sentences; nothing
  was tuned after the run.
- Nothing is ever sent by the assistant (integration and Playwright tests).

## Insight detectors (P10-T2): planted-anomaly evaluation

**Synthetic data only.** No real ticket history exists until the Phase 11 import, so this measures the detectors on seeded synthetic series, not on real support data. Generated by `uv run python -m app.modules.insights.evaluation` (seed 20261210); `tests/test_insight_detectors.py` asserts floors under these figures.

Setup: 63 days per trial with weekday seasonality (weekends at 60 %), base rates 4, 10, 25 and 60 per day, 50 trials per rate (200 per row). Volume: Poisson counts. Sentiment: Poisson analysed tickets, binomial negatives at 20 %. Resolution: lognormal daily medians around 8 hours (σ 0.35). Anomalies multiply the rate, the negative share or the median over the last 7 days; the detector examines the window ending on the last day. Delay: days from the anomaly's first day until the first flag. Thresholds were fixed before this run (D-P10T2-1).

| Detector | False-positive rate (clean) | Strength | Recall | Precision | Median delay |
|---|---|---|---|---|---|
| Volume spike | 0.000 | ×1.5 | 0.440 | 1.000 | 5 days |
| | | ×2.0 | 0.975 | 1.000 | 3 days |
| | | ×3.0 | 1.000 | 1.000 | 1 day |
| Sentiment shift | 0.000 | ×1.5 | 0.285 | 1.000 | 4 days |
| | | ×2.0 | 0.720 | 1.000 | 3 days |
| | | ×2.5 | 0.865 | 1.000 | 2 days |
| Resolution time | 0.000 | ×1.5 | 0.610 | 1.000 | 5 days |
| | | ×2.0 | 0.985 | 1.000 | 4 days |
| | | ×3.0 | 1.000 | 1.000 | 4 days |

Precision assumes as many clean as anomalous series. Reading: the detectors are deliberately conservative (no false alarm in 200 clean series each); subtle changes (×1.5) are often missed, mostly at low volumes where the minimum-sample and absolute-rise guards apply. Resolution needs at least 4 days with resolutions in the window, hence its delay. These figures say nothing about performance on real data, whose seasonality and noise may differ.
