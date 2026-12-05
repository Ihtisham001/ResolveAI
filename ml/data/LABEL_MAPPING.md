# Label mapping: D1 intents → ResolveAI categories (provisional)

All 27 intents are taken from the acquired file ([cards/D1_bitext.md](cards/D1_bitext.md)), not
from the upstream card. ResolveAI's categories are the defaults every organisation gets
(`backend/app/modules/tickets/defaults.py`). The mapping is **provisional**: P5-T2 (EDA) and the
P5-T3 labelling guide settle the open rows before any model is trained.

| ResolveAI category (key) | D1 intents | Rows |
|---|---|---:|
| Payment Issues (`payment_issues`) | check_payment_methods, payment_issue, check_invoice, get_invoice | 3,997 |
| Delivery Issues (`delivery_issues`) | delivery_options, delivery_period, change_shipping_address, set_up_shipping_address, track_order | 4,959 |
| Refund Requests (`refund_requests`) | check_refund_policy, get_refund, track_refund, check_cancellation_fee | 3,942 |
| Account Access (`account_access`) | create_account, delete_account, edit_account, recover_password, registration_problems, switch_account | 5,986 |
| Subscription Issues (`subscription_issues`) | newsletter_subscription *(weak fit: newsletters, not paid plans)* | 999 |
| General Enquiries (`general_enquiries`) | contact_customer_service, contact_human_agent, review | 2,996 |
| Technical Problems (`technical_problems`) | **none in D1** | 0 |
| Product Complaints (`product_complaints`) | **none in D1** | 0 |
| *Open: decide in P5-T2/P5-T3* | cancel_order, change_order, place_order (order changes have no category of their own), complaint (about service, not necessarily a product) | 3,993 |

Total: 26,872 rows (every row is in exactly one line above).

## Gaps and what fills them

- **Technical Problems and Product Complaints** have no D1 data. D2 (Twitter), the planned source,
  is not used (licence, see [LICENSES.md](LICENSES.md)). The source for these classes is an open
  decision for P5-T2/P5-T3; until it is made, the classifier cannot be trained on all 8
  categories.
- **The gold set's role is unchanged:** about 600 realistic tickets, labelled by hand into all 8
  categories, never trained or tuned on, and the headline metric (AI_ML_STRATEGY §2.2). Only its
  text source is open, since it was to come from D2. Options to decide before P5-T3 are listed in
  AI_ML_STRATEGY §2.4.
