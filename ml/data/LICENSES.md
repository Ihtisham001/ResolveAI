# Dataset licence and attribution record (P5-T1)

Checked on **2026-12-05** against the sources linked in each row. This record says what each
licence allows; it is **not** legal advice and claims no clearance beyond the licence text.
Raw data is never committed to this repository (see [README.md](README.md)); the one exception is
the 400-row runtime parity fixture described under D6 and D8 below.

## Decisions

| ID | Dataset | Licence (verified) | Decision (2026-12-05) |
|---|---|---|---|
| **D1** | Bitext customer support | **CDLA-Sharing-1.0** | **Acquired** (pinned revision, checksum in [manifest.json](manifest.json)) |
| D2 | Customer Support on Twitter | CC BY-NC-SA 4.0 | **Not acquired, not used.** Reconsidered only with written permission covering our intended use |
| D3 | CFPB Consumer Complaint Database | No formal licence; "freely available for anyone to use" | Recorded only; not acquired |
| D4 | TweetEval (`sentiment`) | **Unverified** (`unknown`) | **Excluded**: not acquired, not redistributed, not in the training pipeline |
| D5 | Customer Support Ticket Dataset (suraj520) | CC0 1.0 (as stated on Kaggle) | Recorded only; not acquired |
| **D6** | Banking77 | **CC BY 4.0** | **Acquired** 2026-12-06, test split only, **evaluation only** (P5-T5 PR 2) |
| **D8** | GoEmotions | **Apache 2.0** | **Acquired** 2026-12-06 (train + test): sentiment training and evaluation (P5-T6) |
| **D9** | Help Desk Tickets (Mendeley Data) | **CC BY 4.0** | **Acquired** 2026-12-07, **evaluation only** of the priority scorer (P6-T4) |
| **D7** | ABCD (Action-Based Conversations Dataset) | **MIT** | **Acquired** in P5-T2 (approved 2026-12-05): gold-set source (test and dev splits) and training data (train split) |

## D1: Bitext customer support (acquired)

- **Source:** https://huggingface.co/datasets/bitext/Bitext-customer-support-llm-chatbot-training-dataset,
  revision `430d1a89bd93bd1fa23c16f29dd53e73f0087443`.
- **Licence:** Community Data License Agreement – Sharing 1.0 (SPDX `CDLA-Sharing-1.0`): the
  dataset's Hugging Face licence tag and card front matter. Licence text: https://cdla.dev/sharing-1-0/
- **What it allows:** use of the data, including commercial use; the licence places conditions
  only on *publishing* the data.
- **Obligations if we publish the data or a changed copy** (§3.1): publish it under
  CDLA-Sharing-1.0; mark changed files prominently; keep all credit or attribution to the data
  provider (legal notices, metadata, identification of Bitext, links). We do **not** publish D1
  or any part of it; it stays in git-ignored `ml/data/raw/`.
- **Results:** the licence defines "Results" as outputs of computational use that do not contain
  more than a de minimis portion of the data (§1.11), such as trained models and metrics. Reports
  quote at most a few illustrative example rows, credited to Bitext.
- **Attribution we give:** "Bitext – Customer Service Tagged Training Dataset for LLM-based Virtual
  Assistants, © Bitext, CDLA-Sharing-1.0", with the link above, in the data card, the model cards
  and the README.
- **Provenance note:** the card describes the data as "hybrid synthetic", generated with Bitext's
  NLP/NLG tools from natural seed texts and curated by linguists.

## D7: ABCD (acquired in P5-T2)

- **Source:** https://github.com/asappresearch/abcd, revision
  `6b8700ce67c6b37b062dd7a60abc76d7ef832a97`, file `data/abcd_v1.1.json.gz`.
- **Licence:** MIT ("Copyright (c) 2021 ASAPP Research"): the repository's LICENSE file and
  GitHub's licence detection. The README states the repository "contains the code and data".
  Checked 2026-12-05.
- **What it allows:** use, copy, modify, publish, distribute and sell, including commercially.
- **Obligation:** the copyright notice and permission notice must be included in all copies or
  substantial portions. We do not redistribute the data; reports and model cards that quote it
  carry the notice.
- **Attribution we give:** "Action-Based Conversations Dataset (ABCD), Copyright (c) 2021 ASAPP
  Research, MIT licence", with Chen et al., NAACL 2021.
- **Nature:** human-to-human role-play by crowd workers for a fictional store; customer details
  are fictional.

## D2: Customer Support on Twitter (not used)

- **Source:** https://www.kaggle.com/datasets/thoughtvector/customer-support-on-twitter (version 10,
  last updated 2017-12-03). Licence read from Kaggle's dataset API
  (`/api/v1/datasets/view/thoughtvector/customer-support-on-twitter`): `CC BY-NC-SA 4.0`.
- **Restrictions:** non-commercial use only; adaptations must carry the same licence; attribution
  required. The description adds: "For commercial applications and use of full dataset, please
  contact" the author.
- **Facts recorded (from Kaggle, not measured):** about 516.5 MB; "over 3 million tweets and
  replies"; columns `tweet_id`, `author_id`, `inbound`, `created_at`, `text`, `response_tweet_id`,
  `in_response_to_tweet_id`; emails and phone numbers masked, handles and URLs not.
- **Decision:** not downloaded or used. Reconsider only with written permission covering our use.

## D3: CFPB Consumer Complaint Database (recorded)

- **Source:** https://www.consumerfinance.gov/data-research/consumer-complaints/ (bulk CSV:
  https://files.consumerfinance.gov/ccdb/complaints.csv.zip); field reference
  https://cfpb.github.io/api/ccdb/fields.html.
- **Terms:** "All complaint data we publish is freely available for anyone to use, analyze, and
  build on." No formal licence was found; the public-domain statement on cfpb.github.io concerns
  CFPB's source code, not the data. "This database is not a statistical sample of consumers'
  experiences."
- **Not verified:** whether the bulk download includes complaint narratives and how they are
  redacted; the pages read did not describe it.
- **Fit:** financial services only (Product, Issue, Sub-issue labels); a possible source for the
  Phase 8/10 analytics demo, not for the 8-category classifier.

## D4: TweetEval sentiment (excluded)

- **Source:** https://huggingface.co/datasets/cardiffnlp/tweet_eval (subset `sentiment`, revision
  `b3a375baf0f409c77e6bc7aa35102b7b3534f8be`); licence tag `unknown`.
- **Licence statement** (https://github.com/cardiffnlp/tweeteval, "License"): TweetEval "is
  released without any restrictions but restrictions may apply to individual tasks (which are
  derived from existing datasets) or Twitter". The sentiment task comes from SemEval-2017 Task 4.
- **Decision:** excluded until a licence for the tweet text is verified.

## D5: Customer Support Ticket Dataset, suraj520 (recorded)

- **Source:** https://www.kaggle.com/datasets/suraj520/customer-support-ticket-dataset; licence read
  from Kaggle's dataset API: `CC0: Public Domain`. About 3.9 MB; fields include Ticket Type,
  Ticket Subject, Ticket Description, Ticket Priority and customer details (emails use
  `@example.com`).
- **Not verified:** whether the text is synthetic or matches its labels. Not acquired.

## D6: Banking77 (acquired 2026-12-06, evaluation only)

- **Source:** the authors' repository https://github.com/PolyAI-LDN/task-specific-datasets,
  revision `57ec275d8078af65b7731c2a98be812d844a6d6b`, file `banking_data/test.csv`. The
  Hugging Face mirror recorded earlier (https://huggingface.co/datasets/PolyAI/banking77,
  revision `1846984`, tag `cc-by-4.0`) now serves Parquet, which would need a new dependency, so
  the authors' CSV is used.
- **Licence:** Creative Commons Attribution 4.0 International (SPDX `CC-BY-4.0`): the
  repository's LICENSE file and GitHub's licence detection; its README says the datasets are
  licensed under that file. Checked 2026-12-06.
- **What it allows:** sharing and adapting for any purpose, including commercial, with
  attribution, an indication of changes and no added restrictions.
- **Obligations:** credit the creator, link the licence, say if changes were made. We do not
  redistribute the data, with one exception: 200 test rows (text unchanged, with their mapped
  category) are committed in `backend/tests/fixtures/ml_runtime_parity.json` so CI can check the
  online model runtime (P5-T7), with the attribution and licence link in that file and in
  `backend/tests/fixtures/README.md`. Reports that quote it give the attribution below.
- **Attribution we give:** "BANKING77, PolyAI, CC BY 4.0", citing Casanueva et al. 2020
  (https://arxiv.org/abs/2003.04807), in the data card and the evaluation report.
- **Use:** the test split only, as an independent evaluation set; never trained or tuned on.
  [Data card](cards/D6_banking77.md).

## D8: GoEmotions (acquired 2026-12-06, sentiment)

- **Source:** https://github.com/google-research/google-research, revision
  `7951440944924ac61b6e2f9a2a3c715834005c40`, files `goemotions/data/emotions.txt`, `train.tsv`,
  `test.tsv`.
- **Licence:** Apache License 2.0: the repository's LICENSE file; the dataset's Hugging Face card
  (`google-research-datasets/go_emotions`) states the same. Checked 2026-12-06.
- **What it allows:** use, modification and distribution, including commercial, with the licence
  and notices kept.
- **Obligations:** keep the licence and attribution with any copy; we do not redistribute the
  data, with one exception: 200 test rows (the authors' `[NAME]` mask written as `<PII>`, with
  their sentiment) are committed in `backend/tests/fixtures/ml_runtime_parity.json` for the CI
  runtime check (P5-T7), with the licence and attribution in `backend/tests/fixtures/README.md`.
  Reports that quote it carry the attribution.
- **Attribution we give:** "GoEmotions, Google Research, Apache License 2.0", citing Demszky et
  al., ACL 2020. [Data card](cards/D8_goemotions.md).
- **Provenance note:** the text is Reddit comments selected by the authors; names are masked.

### Sentiment candidates not used (P5-T6 research, 2026-12-06)

| Dataset | Licence found | Why not used |
|---|---|---|
| EmoWOZ (task-oriented dialogue emotions) | **CC BY-NC 4.0** in the authors' repository (the Hugging Face mirror's `apache-2.0` tag is not the dataset's licence) | non-commercial |
| D4 TweetEval, SST-2/5, IMDB, Rotten Tomatoes, dair-ai/emotion | unknown or "other" | licence not verifiable |
| Financial PhraseBank | CC BY-NC-SA 3.0 | non-commercial |
| Yelp reviews, Amazon reviews | provider terms restrict use | terms |

## D9: Help Desk Tickets (acquired 2026-12-07, evaluation only)

- **Source:** Mendeley Data, https://data.mendeley.com/datasets/btm76zndnt/1 (DOI
  10.17632/btm76zndnt.1, version 1), files `issues.csv` and `sample_utterances.csv` (sha256 in
  [manifest.json](manifest.json)).
- **Licence:** Creative Commons Attribution 4.0 International (SPDX `CC-BY-4.0`), as stated on
  the dataset page. Checked 2026-12-07. The page footer reserves text and data mining rights for
  Elsevier's site content but says "For all open access content, the Creative Commons licensing
  terms apply"; this dataset is published under CC BY 4.0.
- **What it allows / obligations:** as D6: any use with attribution, a licence link and an
  indication of changes. We do not redistribute the data; reports hold aggregates only.
- **Attribution we give:** "Help Desk Tickets, Mohammad Abdellatif, Mendeley Data, V1,
  doi:10.17632/btm76zndnt.1, CC BY 4.0", in the data card and the priority report.
- **Use:** weak-label evaluation of the priority scorer only (owner's decision, 2026-12-07).
  [Data card](cards/D9_helpdesk.md).

## Pretrained model used for comparison (P5-T6)

- `cardiffnlp/twitter-roberta-base-sentiment-latest` (revision
  `3216a57f2a0d9c45a2e6c20157c20c49fb4bf9c7`): model licence **CC BY 4.0** (its Hugging Face
  card; checked 2026-12-06). Weights `pytorch_model.bin`, sha256
  `4d24a3e32a88ed1c4e5b789fc6644e2e767500554e954b27dccf52a8e762cbae`, checked before loading.
- **Use:** an offline comparison in `ml/` only (`uv sync --group pretrained`), scored once on the
  GoEmotions test rows. It is not shipped, not in the backend, and not redistributed.
- **Training data:** it was fine-tuned on TweetEval sentiment, the dataset excluded above (D4)
  for its unverified licence. We use only the published model under its own licence and say so
  in the report.
- **Attribution we give:** "cardiffnlp/twitter-roberta-base-sentiment-latest, CC BY 4.0",
  citing Loureiro et al., "TimeLMs", ACL 2022 demos.

## Pretrained embedders compared in P6-T2

Checked 2026-12-07 on the Hugging Face model cards at the pinned revisions. Used as published
(ONNX exports from the model repositories), not fine-tuned, not redistributed.

- `sentence-transformers/all-MiniLM-L6-v2` @ `1110a243fdf4706b3f48f1d95db1a4f5529b4d41`:
  **Apache-2.0**. The shipped embedder (P6-T1); files and sha256 in
  `backend/ml_runtime/models.lock.json`.
- `BAAI/bge-small-en-v1.5` @ `5c38ec7c405ec4b44b94cc5a9bb96e735b38267a`: **MIT**. Offline
  comparison only (`ml/src/resolveai_ml/similarity/encoders.py` pins the sha256 of
  `onnx/model.onnx` and `tokenizer.json`).
- **Evaluation data:** D7 ABCD dev + test (MIT) and D6 BANKING77 test (CC BY 4.0, evaluation
  only), under the terms above. Reports contain aggregate metrics only, no dataset text.

