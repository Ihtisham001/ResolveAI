# Label mapping: source labels → ResolveAI categories

The mapping lives in code (`ml/src/resolveai_ml/labels.py`); this page explains it. Labels come
from the acquired files, not from upstream cards, and a test fails if either map misses a label
that occurs in the data. ResolveAI's categories are the defaults every organisation gets
(`backend/app/modules/tickets/defaults.py`). **Open** labels have no category yet and stay out of
training until the P5-T3 labelling guide decides them. Row counts are from the
[EDA report](../reports/eda/EDA_REPORT.md) §1.

## Coverage

| ResolveAI category (key) | D1 rows | D7 train | D7 dev + test |
|---|---:|---:|---:|
| Payment Issues (`payment_issues`) | 3,997 | 675 | 146 |
| Delivery Issues (`delivery_issues`) | 4,959 | 1,066 | 278 |
| Refund Requests (`refund_requests`) | 3,942 | 430 | 102 |
| Account Access (`account_access`) | 5,986 | 923 | 224 |
| Subscription Issues (`subscription_issues`) | 999 | 718 | 192 |
| General Enquiries (`general_enquiries`) | 2,996 | 1,918 | 488 |
| Technical Problems (`technical_problems`) | 0 | 819 | 207 |
| Product Complaints (`product_complaints`) | 0 | 433 | 105 |
| *open* | 3,993 | 1,052 | 266 |

With D7, **every category has training data**; Technical Problems and Product Complaints come
from D7 only.

## D1 (Bitext): intent → category

| Category | Intents |
|---|---|
| Payment Issues | check_payment_methods, payment_issue, check_invoice, get_invoice |
| Delivery Issues | delivery_options, delivery_period, change_shipping_address, set_up_shipping_address, track_order |
| Refund Requests | check_refund_policy, get_refund, track_refund, check_cancellation_fee |
| Account Access | create_account, delete_account, edit_account, recover_password, registration_problems, switch_account |
| Subscription Issues | newsletter_subscription *(weak fit: newsletters, not paid plans)* |
| General Enquiries | contact_customer_service, contact_human_agent, review |
| *open* | cancel_order, change_order, place_order, complaint |

## D7 (ABCD): flow/subflow → category

| Category | Subflows |
|---|---|
| Payment Issues | manage_account/manage_payment_method; order_issue/status_mystery_fee, status_payment_method; purchase_dispute/mistimed_billing_*, promo_code_* |
| Delivery Issues | shipping_issue/*; order_issue/status_delivery_time, status_delivery_date; manage_account/manage_change_address, status_shipping_question |
| Refund Requests | product_defect/refund_initiate, refund_status, refund_update |
| Account Access | account_access/*; manage_account/manage_change_name, manage_change_phone |
| Subscription Issues | subscription_inquiry/* (paid subscriptions) |
| General Enquiries | storewide_query/*; single_item_query/*; purchase_dispute/out_of_stock_* |
| Technical Problems | troubleshoot_site/* (credit card form, shopping cart, search results, slow site) |
| Product Complaints | product_defect/return_stain, return_color, return_size |
| *open* | order_issue/manage_cancel, manage_create, manage_upgrade, manage_downgrade, status_quantity; manage_account/status_credit_missing, status_service_added, status_service_removed; purchase_dispute/bad_price_competitor, bad_price_yesterday |

## Training map (P5-T4)

Training uses `TRAINING_D1` / `TRAINING_D7` in `labels.py`: the provisional map above with the
open labels decided by the labelling guide's boundary rules ([GUIDE.md](../labelling/GUIDE.md),
approved 2026-12-05). The provisional map itself stays **frozen**: it defines the gold-set strata,
and changing it would change the gold pool.

| Open label | Training category | Rule |
|---|---|---|
| D1 cancel_order, change_order, place_order | General Enquiries | 5: order changes |
| D7 order_issue/manage_cancel, manage_create, manage_upgrade, manage_downgrade, status_quantity | General Enquiries | 5: order changes |
| D7 purchase_dispute/bad_price_competitor, bad_price_yesterday | Payment Issues | 6: price disputes |
| D7 manage_account/status_service_added, status_service_removed, status_credit_missing | Subscription Issues | 3: recurring plans |
| D1 complaint | *out of training* | about service in general, not a product |

This adds 3,325 training rows (after deduplication; [preprocessing report](../reports/preprocess/PREPROCESS_REPORT.md)).

## Open labels: evidence and original recommendation (P5-T2; superseded by the training map)

Most open labels are **order changes** (place, cancel, change an order), for which ResolveAI has
no category. EDA §6 finds no clear home for D1's: the closest mapped category by TF-IDF centroid
similarity is weak (cancel_order → delivery 0.248, change_order → delivery 0.348, place_order →
general 0.300, complaint → general 0.229).

Recommendation for the labelling guide: **place_order → General Enquiries**; keep
**cancel/change order, quantity, service add/remove, credit missing and price disputes out of
training** for now (they would add noise to whichever category took them) and give the guide an
explicit rule for how a human labels such a ticket; D1's **complaint** stays out (it is about
service in general, not a product). Revisit if the gold set shows many real tickets of this kind.

## Rules the EDA adds for preprocessing (implemented in P5-T4: `resolveai_ml.preprocess`)

- **Placeholders:** `{{Delivery City}}` and `{{Delivery Country}}` occur only in delivery_options,
  and 97% of track/cancel/change-order rows carry a placeholder (EDA §4). D1 placeholders and D7's
  scrubbing tokens are replaced by **one shared neutral token**, so neither the label nor the
  source dataset can be read from them.
- **Duplicates:** drop normalised duplicates (D1 2,598 rows; D7 102); D1 has no conflicting labels,
  D7's 2 conflicting texts are the empty ticket (42 conversations, excluded) and "i would like to
  check the status of my order" (one open, one delivery conversation).
- **Leakage:** grouping D1 by exact template barely helps (≥ 0.9 similarity: 56.6% random split,
  53.2% grouped). P5-T4 groups D1 by **near-duplicate clusters** (TF-IDF similarity ≥ 0.9), and its
  held-out score stays labelled optimistic. D7's official splits are clean enough (3.7%).
- **Domain shift:** D1 texts are short (median 9 words) and D7 tickets longer (21); a D7 test
  ticket's nearest D1 text has similarity ≥ 0.8 in only 0.2% of cases. This is why both models
  (D1 only; D1 + D7 train) are reported on the gold set.

## D6 (BANKING77): intent → category (evaluation only)

`BANKING77_EVAL` in `labels.py`, committed 2026-12-06 before any model was run on D6. It maps an
intent only when the labelling guide's definition and rules place all of it in one category,
and is never used for training. Row counts are D6's test split (40 per intent).

| Category | Intents | Rows |
|---|---|---:|
| Payment Issues | card_payment_fee_charged, card_payment_not_recognised, card_payment_wrong_exchange_rate, cash_withdrawal_charge, direct_debit_payment_not_recognised, extra_charge_on_statement, pending_card_payment, reverted_card_payment?, transaction_charged_twice, transfer_fee_charged | 400 |
| Refund Requests | Refund_not_showing_up, request_refund | 80 |
| Account Access | edit_personal_details, passcode_forgotten, terminate_account (as D1's delete_account) | 120 |
| Delivery Issues | card_arrival, card_delivery_estimate (the ordered card is the delivery) | 80 |
| General Enquiries | age_limit, atm_support, card_acceptance, country_support, fiat_currency_support, supported_cards_and_currencies, top_up_limits, visa_or_mastercard | 320 |
| *excluded* | 52 intents: those straddling two categories (fee-policy questions, declined card payment under rule 2, mixed limit questions); physical card, PIN or app faults (Technical Problems is the website only); banking operations with no e-commerce counterpart (top-ups, transfers, cash, exchange, card management, identity checks) | 2,080 |

To decide borderline intents, examples from D6's **train** split (not acquired, not the
evaluation rows) were read; the evaluation rows were used only to list the intents and count them.

## D8 (GoEmotions): emotion → sentiment (P5-T6)

`GOEMOTIONS_SENTIMENT` in `labels.py`, committed 2026-12-06 before the data was acquired or any
model run. It is the dataset authors' own grouping (`sentiment_mapping.json` at the pinned
commit), not ours. A row gets a sentiment only when all its emotions agree.

| Sentiment | Emotions |
|---|---|
| Positive | admiration, amusement, approval, caring, desire, excitement, gratitude, joy, love, optimism, pride, relief |
| Negative | anger, annoyance, disappointment, disapproval, disgust, embarrassment, fear, grief, nervousness, remorse, sadness |
| Neutral | neutral |
| *left out* | realization, surprise, curiosity, confusion (the authors' "ambiguous"), and any row mixing groups |

Usable rows: train 36,172, test 4,539.

## D9 Help Desk Tickets: operational priority → level (evaluation only)

Fixed in `labels.D9_PRIORITY` before any run (P6-T4). The company's five-step scale is collapsed
onto ResolveAI's four levels by order: Lowest, Low → Low; Medium → Medium; High → High; Highest,
Blocker → Critical; `unknown` is left out. Weak labels for the priority scorer's evaluation; never
used to tune it.

