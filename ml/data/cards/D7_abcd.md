# Data card: D7 ABCD (Action-Based Conversations Dataset)

Figures below were measured by `resolveai_ml.data.verify` ([../manifest.json](../manifest.json))
and the EDA ([EDA report](../../reports/eda/EDA_REPORT.md)).

## Source

| | |
|---|---|
| Name | Action-Based Conversations Dataset (ABCD) v1.1 |
| Provider | ASAPP Research (Chen et al., NAACL 2021, https://aclanthology.org/2021.naacl-main.239) |
| Source | https://github.com/asappresearch/abcd |
| Revision | `6b8700ce67c6b37b062dd7a60abc76d7ef832a97` (2022-01-26) |
| File | `data/abcd_v1.1.json.gz` |
| Size | 36,985,084 bytes |
| sha256 | `2bdf53ac359543dcdc38d55bc6513e78df120363f8f44870716e909f4606de15` (the file's git blob id equals GitHub's at this revision) |
| Retrieved | 2026-12-05 |
| Licence | MIT, Copyright (c) 2021 ASAPP Research: see [../LICENSES.md](../LICENSES.md) |

## Contents (measured)

- **10,042 conversations** in the official splits: **train 8,034, dev 1,004, test 1,004**; no
  conversation id repeats.
- Customer turns: 71,259 (train), 9,096 (dev), 9,017 (test).
- Each conversation has a scenario with the ground-truth **flow** (10) and **subflow** (60 after
  removing ABCD's numeric suffixes such as `timing_4`), fictional customer details, the original
  turns (speaker, text) and a delexicalised copy.

## How it was made

Human-to-human role-play ("Expert Live Chat"): crowd workers acting as customers received a
scenario prompt; trained workers acted as agents following written guidelines for a fictional
online clothing store. **The text is human-written but not from real customers**, and customer
names, emails, phone numbers and order ids are fictional.

## How we use it

- **Ticket text:** the customer's turns before the agent's first action (looking up the
  account), at most 3, without turns that only greet or identify, with identity details
  replaced by tokens (`resolveai_ml.eda.text.abcd_ticket`). Median 21 words (p95 41); 42
  conversations yield an empty ticket and are excluded.
- **Gold set:** sampled from the **test and dev** splits only ([../GOLD_SET.md](../GOLD_SET.md)).
- **Training:** the **train** split only, mapped to ResolveAI categories
  ([../LABEL_MAPPING.md](../LABEL_MAPPING.md)). Train and test overlap little: 3.7% of test
  tickets have a training ticket with similarity ≥ 0.9 (EDA §5).

## Known limitations and risks

- Role-played, not real: customers act out prompts, so phrasing within a subflow can be
  formulaic; no real complaint urgency or anger distribution.
- One domain: English, a fictional US-style online clothing store.
- `product_defect` mixes refunds and returns; the labelling guide must separate Product
  Complaints from Refund Requests.
- Scrubbing replaces the scenario's identity values and email, phone and long-number patterns;
  other personal details a worker typed freely could remain (they are fictional).
