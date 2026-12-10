# ResolveAI — AI/ML Implementation Strategy & Dataset Plan

> Status: **Phase 0 — approved 2026-12-01**  ·  Phase 0 deliverables 7 and 8
> This document is the precursor of `MODEL_EVALUATION.md`. **No metrics appear here because no models have been trained yet.**

---

## 1. Guiding rules

1. Every model is **trained or evaluated by us on documented data** and reports metrics on a held-out test set we never tune on.
2. A rule-based component is called a rule-based component. (The priority scorer is a transparent
   rules + signals model and is labelled that way.)
3. Every prediction stored in the database carries the `ml_models.id` that produced it.
4. Synthetic datasets inflate accuracy. **We report performance on an independently labelled evaluation set separately from the synthetic test split.** *(Revised 2026-12-06: no hand-labelled set; see §2.5.)*
5. Offline code (`ml/`) and online code (`ml_runtime/`) are separate. Online code only loads
   versioned artifacts.

## 2. Dataset strategy

### 2.1 Candidate datasets

Licences listed are **my current understanding and must be verified and recorded in Phase 5, Task 1**
before any data is used. Datasets whose licence turns out to be incompatible are dropped.

> **Verified in P5-T1 (2026-12-05):** see [ml/data/LICENSES.md](../ml/data/LICENSES.md) and §2.4.
> Only **D1** is acquired. **D2** (CC BY-NC-SA 4.0) and **D4** (licence unverified) are not used;
> D3, D5 and D6 are recorded but not acquired.

| # | Dataset | Source | What it gives us | Licence (to verify) | Caveats |
|---|---|---|---|---|---|
| D1 | **Bitext Customer Support LLM Chatbot Training Dataset** (~27k utterances, 27 intents in 11 categories such as ORDER, REFUND, PAYMENT, DELIVERY, ACCOUNT, SHIPPING_ADDRESS, INVOICE, CANCELLATION_FEE, NEWSLETTER, CONTACT, FEEDBACK) | Hugging Face: `bitext/Bitext-customer-support-llm-chatbot-training-dataset` | Labelled customer-support text that maps to most of our categories | CDLA-Sharing-1.0 | **Synthetic and templated**, so it will score unrealistically high. No *Technical Problems* or *Product Complaints* classes. Short, single-sentence texts. |
| D2 | **Customer Support on Twitter** (~3M tweets, brands ↔ customers) | Kaggle: `thoughtvector/customer-support-on-twitter` | Real, messy customer complaints; realistic eval text; sentiment and duplicate realism; demo ticket seed | CC BY-NC-SA 4.0 | Unlabelled; non-commercial (fine for a portfolio, must be stated); contains user handles, which we strip. |
| D3 | **CFPB Consumer Complaint Database** | consumerfinance.gov (public API/CSV) | Millions of real complaints with *product*/*issue* labels and long narratives; dates allow time-series/BI demos | US Government public data | Financial-services domain; narratives are partly redacted (`XXXX`). |
| D4 | **TweetEval: sentiment** (3-class) | Hugging Face: `cardiffnlp/tweet_eval` (subset `sentiment`) | Labelled positive/neutral/negative, for training the sentiment baseline | Per-subset licence (to verify) | Twitter domain, which matches D2 well. |
| D5 | Kaggle *Customer Support Ticket Dataset* (suraj520) | Kaggle | Has `Ticket Type` (technical issue, billing, refund, cancellation, product inquiry), dates, CSAT, resolution time | To verify | Widely reported as synthetic with templated descriptions. **Inspect before deciding; likely excluded for training.** |
| D6 | Banking77 | Hugging Face: `PolyAI/banking77` | Real-ish fine-grained intents (card, transfer, top-up) | CC BY 4.0 | Banking only; possible auxiliary set for payment/account sub-intents. |

### 2.2 Recommended combination

| Purpose | Data |
|---|---|
| **Classifier training** | D1 relabelled into our 8 categories + **~1,500 hand-/LLM-assisted-labelled D2 tweets** (with human verification) to supply *Technical Problems*, *Product Complaints* and realistic language. |
| **Classifier evaluation** | (a) D1 held-out split (reported, flagged as optimistic); (b) **Gold set: ~600 D2 tweets hand-labelled, never trained on**. This is the headline metric. |
| **Sentiment** | Pretrained `cardiffnlp/twitter-roberta-base-sentiment-latest` (3-class) evaluated on D4 test + gold set; plus a trained TF-IDF+LR baseline on D4 for low-memory hosting. |
| **Duplicate detection eval** | ~500 hand-labelled ticket pairs drawn from D2/D1 (same issue / different issue), using hard negatives from the same category. |
| **RAG eval** | Self-authored demo KB (~25 articles for a fictional company) + ~60 question → expected-article pairs. |
| **Demo data & BI** | Tickets built from D2 conversations (customer text) and/or D3 complaints (real timestamps → genuine time series), imported through the M10 pipeline. Injected anomalies are documented as injected. |

**Category mapping draft (D1 → ResolveAI)**

| ResolveAI category | D1 categories/intents |
|---|---|
| Payment Issues | PAYMENT (check_payment_methods, payment_issue), INVOICE |
| Delivery Issues | DELIVERY, SHIPPING_ADDRESS, ORDER (track_order) |
| Refund Requests | REFUND, CANCELLATION_FEE, ORDER (cancel_order)? *(decide during EDA)* |
| Account Access | ACCOUNT (recover_password, registration_problems, edit/delete/switch account) |
| Subscription Issues | NEWSLETTER (newsletter_subscription); supplement from D2 |
| General Enquiries | CONTACT, FEEDBACK |
| Technical Problems | **none in D1**: from labelled D2 |
| Product Complaints | **none in D1**: from labelled D2 |

Labelling protocol: written label guide with examples per class → label in a spreadsheet/CSV →
second pass on 15% to measure agreement (Cohen's κ, reported). LLM-assisted pre-labels are
allowed **only** with human verification, and this is disclosed.

### 2.3 Data handling

- Raw data is never committed. `ml/data/README.md` lists source URLs, versions/download dates, licences, and checksums. A `make data` script downloads it.
- PII scrubbing: replace `@handles`, emails, phone numbers, URLs and order-number patterns with tokens (`<USER>`, `<EMAIL>`, …).
- Stratified splits with fixed seed; deduplicate near-identical texts *across* splits (templated data leaks otherwise).

### 2.4 Revised dataset scope (P5-T1 and P5-T2, approved 2026-12-05)

Licence decisions (P5-T1) changed *where data comes from*, not the evaluation design in §1 and
§2.2. P5-T2 added **D7 ABCD** (MIT, 10,042 human-to-human customer-service conversations for a
fictional clothing store; [data card](../ml/data/cards/D7_abcd.md)).

| §2.2 purpose | Now |
|---|---|
| Classifier training | **D1** (26,872 rows) **+ D7 train split** (8,034 conversations), mapped in [LABEL_MAPPING.md](../ml/data/LABEL_MAPPING.md). D7 supplies *Technical Problems* and *Product Complaints*, which D1 lacks. |
| Classifier evaluation | (a) D1 held-out split, reported as optimistic (EDA: 53–57% of test texts have a near-duplicate in training). (b) **Gold set: role unchanged**: about 600 tickets hand-labelled into all 8 categories, never trained or tuned on, the headline metric. **Source: D7 test and dev splits**, which are **human-written role-play, not real customer tickets**, and every report says so ([GOLD_SET.md](../ml/data/GOLD_SET.md)). Gold-set scores are reported for two models, D1 only and D1 + D7 train, so the effect of sharing a source is visible. |
| Sentiment | D4 is excluded, so the D4-trained baseline and D4 test evaluation are dropped unless a licensed labelled sentiment set is found (P5-T6). Gold-set sentiment labels may be added in P5-T3. |
| Duplicate-detection pairs | **Decided in P6-T2:** no hand-labelled pairs (owner: no manual labelling, ₹0). D7 subflow and D6 intent labels from the datasets' authors serve as **weak supervision for intent similarity**; every pair within D7 dev, D7 test and D6 test is scored. This measures intent-level similar-ticket retrieval, **not duplicate-detection accuracy** (§3.4). |
| Demo data | Were to draw on D2; to be revisited in P8-T0 (D7 is a candidate). |

EDA findings that shape preprocessing (P5-T4) are in the [EDA report](../ml/reports/eda/EDA_REPORT.md)
and summarised at the end of LABEL_MAPPING.md.

**Preprocessing (P5-T4, approved 2026-12-05).** One standard-library text function,
`resolveai_ml.preprocess.text.prepare` (versioned; pinned by a committed golden fixture that the
online runtime must also pass in P5-T7), turns every entity, placeholder and scrubbing token into
one neutral token. It is applied before the vectoriser and is **not** pickled into model
artifacts, so `ml_runtime` never imports `ml/` code. Training labels use the guide-based training
map (LABEL_MAPPING.md); per-source deduplication; training rows near-identical (≥ 0.9) to a
gold-set ticket are dropped; rows carry near-duplicate group ids, and the D1 held-out split is
grouped (≥ 0.9 leakage 47.9% random → 3.4% grouped). No resampling: class weights in P5-T5.
[Report](../ml/reports/preprocess/PREPROCESS_REPORT.md).

### 2.5 Evaluation without a hand-labelled set (revised 2026-12-06)

The owner decided not to hand-label the gold set (P5-T3), so §2.2's and §2.4's "gold set" row is
replaced; the details and limits are in [GOLD_SET.md](../ml/data/GOLD_SET.md#status-human-labelling-deferred-decided-2026-12-06).

| Data | Role | Labels |
|---|---|---|
| D1 train + D7 train | Training, grouped-CV tuning and model selection (P5-T5 PR 1) | Source labels via the training map |
| D1 held-out (grouped) | Optimistic in-source check | Source labels |
| **D7 test + dev** | **Headline in-domain evaluation**: never trained, tuned or selected on | Dataset scenario (flow, subflow) via the frozen map: made by the dataset's authors, not by us or a model |
| **D6 Banking77 (mapped subset)** | **Independent out-of-domain check** | Human intent annotations via a map frozen before evaluation |

- No human agreement score (κ) exists, and none is reported.
- No model output, rule or AI-generated label is used as ground truth. Any weak labels added
  later are named as weak or AI-generated and kept out of these rows.
- An LLM labeller was considered and not built: it needs a local LLM (Ollama, most of the 8 GB
  RAM) and its labels could not support an accuracy claim.
- Sentiment (P5-T6) lost its planned gold labels; it uses D8 GoEmotions instead (§3.2).
- §4's "must beat the old one on the gold set" means the D7 test + dev evaluation above.

## 3. Component designs

### 3.1 Ticket classification (M3)

**Pipeline:** normalise → `TfidfVectorizer` (word 1–2-grams + char 3–5-grams via `FeatureUnion`, sublinear tf, min_df tuned) → classifier.

**Candidates:** Logistic Regression (multinomial), Multinomial NB, LinearSVC (with
`CalibratedClassifierCV` so it produces probabilities). *Stretch:* sentence-embedding + LR (reuses the
M5 embedder), which is often stronger on short noisy text. It is compared, not assumed.

**Protocol**
- `GridSearchCV` / `RandomizedSearchCV`, 5-fold stratified CV on train, scoring = **macro-F1** (classes are imbalanced, so accuracy alone misleads).
- Final model chosen on CV, evaluated once on test and once on the gold set.
- Report: accuracy, macro and per-class precision/recall/F1, confusion matrix (PNG + JSON), calibration curve, and coverage-vs-accuracy at various confidence thresholds (this justifies the 0.60 review threshold rather than guessing it).
- Artifact: `joblib` pipeline + `metadata.json` (version, data hashes, params, metrics, sklearn version). Version scheme `clf-tfidf-lr-YYYYMMDD-<shortsha>`.

**Serving:** worker loads the active artifact at startup (verifying its sha256); predict cost is a few ms on CPU; memory is a few tens of MB. **This runs comfortably on free hosting.**

**Tests:** artifact loads; deterministic output for fixed inputs; minimum-performance regression test on a small frozen fixture (fails CI if macro-F1 drops below a recorded floor); behavioural tests (e.g. "my card was charged twice" → Payment in top-2).

**As built (P5-T5 PR 1, approved 2026-12-06):** [evaluation report](../ml/reports/classifier/EVAL_REPORT.md),
[model card](../ml/reports/classifier/MODEL_CARD.md).
- Matrix: C0 dummy, C1 ComplementNB (word), C2 LR (word), C3 LR (word + char), C4 LinearSVC
  (word + char), each on R1 (D1 train) and R2 (D1 train + D7 train). The sentence-embedding
  stretch was not run.
- Protocol: 5-fold StratifiedGroupKFold on the P5-T4 near-duplicate groups (not plain stratified
  CV), small grids tuned on R2 only, `class_weight="balanced"`, no resampling. Rule frozen before
  the first run: best LR unless LinearSVC is more than 1.0 macro-F1 point better (a selected
  LinearSVC would be calibrated with group-aware folds). Result: **C3 on R2**, native LR
  probabilities.
- The shipped artifact is fitted without the D1 held-out rows, so the reported numbers describe it
  exactly. The 0.60 review threshold is unchanged; the report gives the coverage evidence.
- Findings to carry into P5-T7/P5-T8: D1 scores are near 1.0 and say little; a D1-only model
  reaches macro-F1 0.29 on D7 rows; the shipped model gets 30 of 40 handwritten sentences right
  (38 in the top two). The top features show source artefacts (e.g. Subscription Issues weighted
  on "newsletter" and "charged twice"; "premium membership" pulling towards General Enquiries,
  the provisional-mapping ambiguity recorded in the labelling guide).
- **Held-out evaluation (P5-T5 PR 2, 2026-12-06)**, report §6 and
  [MODEL_EVALUATION.md](MODEL_EVALUATION.md): the shipped artifact, scored once with no
  refitting, gets macro-F1 **0.940** [0.928–0.952] on ABCD dev + test (2,005 tickets; dataset
  scenario labels; same source as training) and **0.661** [0.623–0.692] on the BANKING77 mapped
  subset (1,000 rows; independent human labels; banking, five categories). The D1-only model
  gets 0.282 and 0.441. At the 0.60 threshold the model keeps 95.6% of ABCD tickets (accuracy
  0.969) and 65.4% of BANKING77 rows (0.743). No hand-labelled score exists (§2.5).

### 3.2 Sentiment (M4)

| Option | Pros | Cons |
|---|---|---|
| **A. Pretrained `cardiffnlp/twitter-roberta-base-sentiment-latest`** | Strong, 3-class, matches tweet-like text | ~500 MB model, ~1 GB RAM with torch: too heavy for free hosting |
| **B. TF-IDF + LR trained on TweetEval** | Tiny, fast, genuinely trained by us | Weaker on negation/sarcasm |
| C. VADER lexicon | No training | Rule-based; only as a reference baseline |

**Plan:** evaluate A, B (and C as reference) on the same test sets and report all of them. Serve A locally
and B on the hosted demo (profile setting). The model version shown in the UI makes the difference visible.

**Revised (P5-T6, approved 2026-12-06).** No human-labelled customer-support sentiment set has a
licence we may use (research in [LICENSES.md](../ml/data/LICENSES.md#d8-goemotions-acquired-2026-12-06-sentiment)).
- Data: **D8 GoEmotions** (Apache 2.0; Reddit comments, human emotion labels grouped into three
  sentiments by the dataset's authors). B is trained on its train split instead of TweetEval;
  A and B are evaluated once on its test split ({b[3]:,} rows). Results are out of domain and
  reported as such.
- A runs only offline in `ml/`, through an optional dependency group (torch, transformers), as a
  comparison. **B ships** whatever the comparison shows: it runs on free hosting like the
  classifier, and there is no per-profile switch. C is not run.
- Behaviour checks: about 30 handwritten support sentences, written by us and labelled as
  authored test cases, never as a benchmark.

**As built (P5-T6 PR 2, 2026-12-06):** [report](../ml/reports/sentiment/SENTIMENT_REPORT.md),
[model card](../ml/reports/sentiment/MODEL_CARD.md), [summary](MODEL_EVALUATION.md#sentiment-p5-t6).
B = `S3` (LR, word + char n-grams) ships: GoEmotions test macro-F1 **0.726**
[0.713–0.739]; A (pretrained, not tuned, offline only)
**0.631** on the same 4,537 rows; dummy 0.194.
Behaviour checks 28/30. Artifact 6.3 MB, p50
0.54 ms. All out of domain (Reddit).

### 3.3 Priority recommendation (M4): transparent scoring model

```
score = base[category]                                  # e.g. Account Access 30, Payment 30, General 5
      + security_signal * 40                            # lexicon: hacked, unauthorised, fraud, stolen, breach, phishing
      + urgency_signal * 15                             # urgent, asap, immediately, deadline, cannot access, outage
      + negative_sentiment ? min(10, 10*score) : 0      # capped: sentiment cannot push past Medium alone
      + repeat_contacts_7d * 8 (cap 24)                 # same customer, open tickets in 7 days
      + duplicate_cluster_size_24h * 5 (cap 20)         # many customers reporting the same thing → incident
      + low_classifier_confidence ? 0 : 0               # no effect; flagged for review instead
→ Low < 25 ≤ Medium < 50 ≤ High < 75 ≤ Critical
```

- Output includes every contributing term (`priority_reasons`).
- Weights live in `priority_rules` (org-configurable in ENH) and are versioned.
- **Evaluation:** a hand-labelled set of ~300 tickets with expected priority; report agreement and confusion. Weights are tuned on a dev half and reported on the other half.
- *Future:* a learned urgency classifier as one more signal, but only if we have labelled data for it.
- **P6-T4 (implemented, `backend/ml_runtime/priority.py`, `priority-rules-v1`):** the formula above
  with the weights as written, **fixed before any evaluation and not tuned** (owner's decision,
  2026-12-07). Category bases: Account Access 30, Payment 30, Technical 20, Refund/Delivery/
  Subscription 15, Product Complaints 10, General 5. Sentiment points = min(10, round(10 ×
  −polarity)) for negative sentiment; FR-4.4 enforced explicitly (if the score without sentiment is
  at most Medium, the level is capped at Medium). Repeat contacts: the customer's other tickets in
  the 7 days before. Duplicate cluster: other customers' tickets within ±24 h at or above the
  organisation's `duplicate_threshold`. Computed when read, so counts stay current; a signal that
  cannot be computed is a note, never a guess. Never applied without an agent.
- **Evaluation (decided 2026-12-07):** no hand-labelled set (no manual labelling). Instead the
  Mendeley "Help Desk Tickets" dataset (CC BY 4.0): 360 real B2B software help-desk tickets with the
  company's own operational priority as **weak labels**, a frozen level mapping, dev and test halves
  reported, nothing tuned; plus unit tests per rule. Out of domain; agreement with operational
  priority is not accuracy. **Result (P6-T4 PR B):** test agreement 0.273 vs 0.423 for always
  Medium, quadratic kappa 0.079 [0.001–0.154]; the rules mostly rate these tickets lower than the
  help desk did. Not tuned in response; the recommendation stays advisory, shown with its reasons
  ([report](../ml/reports/priority/PRIORITY_REPORT.md)).

### 3.4 Duplicate / similar detection (M5)

- **Embedder:** `sentence-transformers/all-MiniLM-L6-v2` (384-d, Apache-2.0, ~90 MB). Alternative to compare: `BAAI/bge-small-en-v1.5` (384-d, MIT).
- **Baseline:** TF-IDF cosine on the same pairs.
- **Retrieval:** pgvector cosine distance, `WHERE organization_id = :org AND created_at > now() - interval ':window days' AND id <> :self`, top-K.
- **Thresholds:** chosen from the labelled pair set's precision-recall curve (target precision ≥ 0.85 for "possible duplicate"). The numbers come from data, not a guess. Configurable per org.
- **Metrics:** PR-AUC, precision/recall at the chosen threshold, recall@5 for "similar tickets" retrieval.
- **Hosting note:** torch + sentence-transformers needs ~400–600 MB RAM. For the hosted profile, export
  the model to ONNX and run with `onnxruntime`, or precompute demo embeddings locally. **D-06 decided
  (P6-T1): ONNX everywhere.** The backend runs the model repository's own ONNX export
  (`onnx/model.onnx`) and `tokenizer.json` at a pinned revision, fetched by `ml_runtime.fetch` and
  sha256-checked against `models.lock.json`, with mean pooling + L2 norm as sentence-transformers
  does (`ml_runtime/embed.py`). Parity with the PyTorch weights: max |Δ| 4.1e-07 on the fixture
  texts (`python -m resolveai_ml.embedder.fixture`). onnxruntime telemetry is switched off
  (`ORT_DISABLE_TELEMETRY`).
- **P6-T2 evaluation (done; [report](../ml/reports/similarity/SIMILARITY_REPORT.md)).** No
  hand-labelled pair set: relevance is "same author intent label" (D7 subflow; D6 intent), weak
  supervision for **intent similarity**. Two customers asking for the same kind of refund are
  relevant by this label but are not duplicates; genuine duplicates (same customer, order or
  incident) are not in these datasets, so **duplicate-detection accuracy is not measured**.
  Threshold rule (precision ≥ 0.85, lowest such score) and model rule (highest D7 dev PR-AUC; keep
  the shipped MiniLM unless beaten by > 0.02) were fixed before the run and applied on **D7 dev
  only**; D7 test and D6 are reported, never tuned on. Outcome: MiniLM kept (dev PR-AUC 0.447 vs
  bge-small 0.451, TF-IDF 0.332), threshold 0.957. That threshold rests on 22 dev pairs and
  suggests a neighbour for about 3% of tickets, while bge-small meets the same precision target at
  recall 0.10; P6-T3 should treat the threshold as a per-org setting and show "similar tickets"
  (top-K) rather than rely on the duplicate hint.
- **P6-T3 (in progress):** the agent sees the top-5 similar tickets whatever the threshold; the
  possible-duplicate hint uses the organisation's `duplicate_threshold` (default 0.95, adjustable
  0.70–0.99, can be switched off) and is computed on read, so a changed threshold applies at once.
  Linking is always an agent's confirmed decision.

### 3.5 RAG response assistant (M6)

| Stage | Choice | Why |
|---|---|---|
| Chunking | Markdown-heading-aware splitter, ~400 tokens, 60-token overlap, heading path prefixed to chunk | Policies are sectioned; headings add context |
| Embedding | Same embedder as M5 (one model to host) | Simplicity |
| Retrieval | Hybrid: pgvector top-20 + Postgres FTS top-20 → Reciprocal Rank Fusion → top-5 | Keyword matches (e.g. "30-day refund") matter; FTS is free inside Postgres |
| Re-ranking (ENH) | Cross-encoder `ms-marco-MiniLM-L-6-v2` locally | Better precision; optional |
| Sufficiency gate | If top cosine < τ (tuned on eval set) → "insufficient information" | Requirement: no invented policy |
| Generation | Local **Ollama** model, temperature 0.2, strict grounded prompt with numbered sources, mandatory `[n]` citations, "If the sources don't contain the answer, say so" | ₹0, private |
| Post-validation | Reject/flag drafts whose citations reference non-existent sources, or that contain sentences with policy-like content (numbers, durations, money) without a citation | Cheap hallucination guard |
| Human approval | Draft → composer → explicit Send | Requirement |

**P7-T2 as built:** chunks are at most **200 tokens** of the embedder's own tokenizer with 40 tokens of
overlap (not ~400/60): the shipped MiniLM reads only 256 tokens and cuts the rest, and the text
embedded is "article title > heading path" plus the chunk. Retrieval: pgvector top 20 (HNSW,
iterative scan) + `websearch_to_tsquery` full text top 20 → RRF (k = 60); only published
articles at their current version; keyword-only when no embedder is available. Indexing runs in
the worker (`index_article`, sweeper every minute); the API embeds queries itself (models mounted
read-only). **P7-T3:** on the synthetic demo KB, test recall@5 1.000, MRR 0.877 hybrid vs 0.929
meaning only; keyword retrieval OR-s the query's words (an AND of every word matched 3% of
questions in the first run). Sufficiency threshold τ = **0.427** (top passage cosine), chosen on
dev ([report](../ml/reports/rag/RETRIEVAL_REPORT.md)).

**Local LLM decided (2026-12-07):** `qwen2.5:7b` via Ollama (Apache-2.0; M2 Pro, 16 GB). Generation
is judged by automatic checks only (citation validity, uncited policy claims, abstention on
out-of-scope questions); no faithfulness score is claimed.

**P7-T4/T5 as built:** providers `none` (default: passages only), `ollama`, `openai_compatible`
(`RESOLVEAI_LLM_*`; standard-library HTTP, no new dependency). Prompt `ml_runtime/prompts/reply-v1.md`
(version stored on every suggestion); temperature 0.2, seed 42; at most 5 passages, 2 per article.
Gate τ = 0.427 (top passage similarity, P7-T3 dev). Validator: citations of missing sources and
sentences with numbers, money, durations or percentages without a citation are flagged; the
model's `INSUFFICIENT` counts as a decline. Evaluation (automatic checks only): out-of-scope
declined 16/16; answered drafts cite only existing sources (100%) and an expected article (96%),
but only 55% cite every policy-like sentence (the model cites per paragraph)
([report](../ml/reports/rag/GENERATION_REPORT.md)).

**Candidate local LLMs (decide by hardware, D-05):** `llama3.2:3b` (Llama 3.2 Community licence),
`qwen2.5:3b`/`qwen2.5:7b` (verify licence per size), `phi3.5` (MIT), `mistral:7b` (Apache-2.0).
3–4B models need ~4 GB RAM (4-bit); 7B needs ~8 GB.

**Prompt versioning:** prompts live in `ml_runtime/prompts/*.md` with a version ID stored on every suggestion.

**RAG evaluation (offline script):**
- Retrieval: recall@5 and MRR on the question → expected-article set.
- Generation: citation validity rate; "insufficient" correctness on out-of-scope questions (abstention precision/recall); manual faithfulness review of ~30 answers using a written rubric. No unvalidated "LLM-as-judge" scores are presented as fact.

### 3.6 Business intelligence & anomaly detection (M9)

1. **Aggregation:** nightly SQL → `daily_ticket_metrics` per org × (all, each category).
2. **Univariate detector:** for each series, a 28-day rolling mean/std excluding the current window; flag when
   z ≥ 3 (volume) or the change exceeds both an absolute and a relative minimum (avoids "100% increase from 1 to 2"). Day-of-week seasonality is handled by comparing to the same weekday or using a 7-day sum.
3. **Trend detector:** compare the last 7 days vs the previous 28 days for resolution time and negative share, using a Mann-Whitney U test for significance.
4. **Multivariate (ENH):** `IsolationForest` on daily vectors (volume, negative share, FRT, resolution time, escalations). Contamination is tuned on history with injected anomalies; reported as "unusual day" with feature contributions.
5. **Evaluation:** inject synthetic anomalies into real historical series (documented) and measure detection precision/recall and detection delay.
6. **Narrative:** deterministic template first (*"Payment Issues tickets rose to 84 in the last 7 days, 2.9× the previous 28-day weekly average of 29 (z = 4.1)."*). Optional LLM rephrase **must** pass a validator that extracts all numbers from the output and checks each against `evidence`; otherwise the template text is used.

**As built (P10 PR A, `app/modules/insights/`).** Current window: the 7 local days ending yesterday; baseline: the 28 days before. Decisions: **D-P10T2-1** thresholds are fixed from this section (z ≥ 3, rise ≥ 10 tickets and ≥ 50 %; sentiment rise ≥ 10 points with ≥ 20/40 analysed; resolution p < 0.01 and ≥ 25 % with ≥ 4/14 days) and were not tuned on the evaluation. **D-P10T2-2** negative share uses a two-proportion z-test (binary outcome) instead of Mann-Whitney; resolution time uses Mann-Whitney on daily medians. The volume noise is max(weekly SD, √mean, 1) so flat or tiny baselines cannot produce huge z-scores. **D-P10T2-3** a finding whose window overlaps an insight already stored for the same type, metric and scope is the same episode and is not stored again; a re-run of the same window updates its row and keeps its status. No detector runs without a full baseline of history. Isolation Forest (FR-9.3) and LLM rephrasing (FR-9.5 ENH) remain deferred.

## 4. ML operations (lightweight, ₹0)

- **Registry:** `ml_models` table + artifacts in `models/` (git-ignored). Published as GitHub Release assets for reproducibility; `backend/ml_runtime/models.lock.json` names the release and the sha256 of every file, `python -m ml_runtime.fetch` downloads and checks them, and the loader refuses a file whose hash, `prepare()` version or scikit-learn version differs (P5-T7). CI checks that the runtime reproduces the offline pipeline's probabilities on 600 committed rows and that macro-F1 there stays above recorded floors. Large artifacts (roberta) are referenced by Hugging Face model ID + revision hash instead.
- **Monitoring in-app:** override rate per category, share below the confidence threshold, prediction distribution drift vs training (population stability index), weekly.
- **Retraining:** manual script that includes agent-corrected labels; a new version must beat the old one on the D7 test + dev evaluation (§2.5) before it can be activated.

## 5. What can genuinely be claimed

Allowed to claim: "trained and compared three classical models", "evaluated pretrained vs trained sentiment",
"embedding-based duplicate detection with data-chosen thresholds", "RAG with abstention and citations",
"statistical anomaly detection with an evaluated detector". Each claim is backed by a report in
`MODEL_EVALUATION.md`, generated by scripts.

Not to claim: production-grade accuracy on real customer data; accuracy on a hand-labelled set or human agreement (none exists, §2.5); that the LLM never hallucinates; fine-tuned LLMs.
