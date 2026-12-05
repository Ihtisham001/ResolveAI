# Data card: D1 Bitext customer support

Every figure below was measured by `resolveai_ml.data.verify` and is recorded in
[../manifest.json](../manifest.json). Where the upstream dataset card says otherwise, both are
shown.

## Source

| | |
|---|---|
| Name | Bitext – Customer Service Tagged Training Dataset for LLM-based Virtual Assistants |
| Provider | Bitext |
| Source | https://huggingface.co/datasets/bitext/Bitext-customer-support-llm-chatbot-training-dataset |
| Revision | `430d1a89bd93bd1fa23c16f29dd53e73f0087443` (last modified 2024-07-18) |
| File | `Bitext_Sample_Customer_Support_Training_Dataset_27K_responses-v11.csv` |
| Size | 19,202,474 bytes |
| sha256 | `6f81102b0100b97b8468eb04368033a23206bf1fde9d53500d5806ec1001a434` (equals the Hugging Face LFS id at this revision) |
| Retrieved | 2026-12-05 |
| Licence | CDLA-Sharing-1.0: obligations and attribution in [../LICENSES.md](../LICENSES.md) |

## Contents (measured)

- **26,872 rows**, UTF-8 CSV, columns `flags`, `instruction`, `category`, `intent`, `response`.
- **No empty cells** in any column.
- **11 categories, 27 intents** (the upstream card says "27 intents assigned to 10 categories" and
  names categories `CANCELLATION_FEE`, `SHIPPING_ADDRESS` and `NEWSLETTER`; the file uses
  `CANCEL`, `SHIPPING` and `SUBSCRIPTION`, and also has `CONTACT`).
- **Duplicates:** 2,598 rows repeat an earlier `instruction` after Unicode normalisation,
  case-folding and whitespace collapsing (24,274 distinct texts). Whether duplicates carry
  conflicting labels is measured in P5-T2.

| Category | Rows | Intents (rows) |
|---|---:|---|
| ACCOUNT | 5,986 | create_account (997), delete_account (995), edit_account (1,000), recover_password (995), registration_problems (999), switch_account (1,000) |
| CANCEL | 950 | check_cancellation_fee (950) |
| CONTACT | 1,999 | contact_customer_service (1,000), contact_human_agent (999) |
| DELIVERY | 1,994 | delivery_options (995), delivery_period (999) |
| FEEDBACK | 1,997 | complaint (1,000), review (997) |
| INVOICE | 1,999 | check_invoice (1,000), get_invoice (999) |
| ORDER | 3,988 | cancel_order (998), change_order (997), place_order (998), track_order (995) |
| PAYMENT | 1,998 | check_payment_methods (999), payment_issue (999) |
| REFUND | 2,992 | check_refund_policy (997), get_refund (997), track_refund (998) |
| SHIPPING | 1,970 | change_shipping_address (973), set_up_shipping_address (997) |
| SUBSCRIPTION | 999 | newsletter_subscription (999) |

## How it was made (upstream card)

"Hybrid synthetic": natural seed texts expanded with Bitext's NLP/NLG technology and curated by
computational linguists. `flags` holds Bitext's language-generation tags (for example
colloquial, offensive, typo). Texts contain placeholders such as `{{Order Number}}`.

## Intended use here

Training data for the ticket classifier (P5-T5), after mapping onto ResolveAI's categories
([../LABEL_MAPPING.md](../LABEL_MAPPING.md)). Its held-out split is reported as an **optimistic**
score; the headline metric is the hand-labelled gold set (AI_ML_STRATEGY §2.2).

## Known limitations and risks

- **Synthetic and templated:** about 1,000 rows per intent, near-identical variants. Scores on
  its own test split will be unrealistically high (risk R-02). Template variants must be grouped
  so they never span splits.
- **Coverage gaps:** nothing for ResolveAI's *Technical Problems* or *Product Complaints*; only
  newsletter subscriptions for *Subscription Issues*.
- **Balanced by construction**, unlike real ticket streams.
- **Short single requests**, English only, generic retail; no real customer data. The
  `response` column (assistant replies) is not used for classification.
- **Privacy:** no real personal data observed; names and contact details are placeholders.
