"""Source labels → ResolveAI ticket categories (see ml/data/LABEL_MAPPING.md).

Two maps per source:

- ``D1_INTENTS`` / ``D7_SUBFLOWS``: the **provisional** P5-T2 mapping. ``None`` marks a label
  that was open. Frozen: it defines the gold-set strata, and ``gold sample`` must keep
  reproducing the committed ml/data/gold/sample.csv.
- ``TRAINING_D1`` / ``TRAINING_D7`` (P5-T4): what the training data uses. The provisional map
  with the open labels decided by the labelling guide's boundary rules (ml/labelling/GUIDE.md):
  order changes → General Enquiries (rule 5), price disputes → Payment Issues (rule 6),
  subscription services and credit → Subscription Issues (rule 3). D1's ``complaint`` (about
  service in general, not a product) stays out (``None``).

- ``BANKING77_EVAL``: D6 BANKING77 intents → categories, **for evaluation only** (P5-T5 PR 2).
  Committed before any model saw D6. An intent is mapped only when the labelling guide's
  definition and rules place all of it in one category; ``None`` excludes it (banking operations
  with no e-commerce counterpart, card or app faults that are not the website, and intents that
  straddle two categories). Technical Problems, Subscription Issues and Product Complaints get
  no intent.

- ``GOEMOTIONS_SENTIMENT`` (P5-T6): D8 GoEmotions emotion → sentiment, the dataset authors' own
  grouping (``data/sentiment_mapping.json`` at the pinned commit), with *neutral* as neutral and
  their *ambiguous* emotions as ``None``. ``goemotions_sentiment`` gives a row one sentiment only
  when all its emotions agree; mixed and ambiguous rows are left out.

Category keys are the defaults every organisation gets (backend/app/modules/tickets/defaults.py).
"""

import re

CATEGORIES: tuple[str, ...] = (
    "payment_issues",
    "delivery_issues",
    "refund_requests",
    "account_access",
    "subscription_issues",
    "general_enquiries",
    "technical_problems",
    "product_complaints",
)

# D1 (Bitext): intent → category.
D1_INTENTS: dict[str, str | None] = {
    "check_payment_methods": "payment_issues",
    "payment_issue": "payment_issues",
    "check_invoice": "payment_issues",
    "get_invoice": "payment_issues",
    "delivery_options": "delivery_issues",
    "delivery_period": "delivery_issues",
    "change_shipping_address": "delivery_issues",
    "set_up_shipping_address": "delivery_issues",
    "track_order": "delivery_issues",
    "check_refund_policy": "refund_requests",
    "get_refund": "refund_requests",
    "track_refund": "refund_requests",
    "check_cancellation_fee": "refund_requests",
    "create_account": "account_access",
    "delete_account": "account_access",
    "edit_account": "account_access",
    "recover_password": "account_access",
    "registration_problems": "account_access",
    "switch_account": "account_access",
    "newsletter_subscription": "subscription_issues",
    "contact_customer_service": "general_enquiries",
    "contact_human_agent": "general_enquiries",
    "review": "general_enquiries",
    "cancel_order": None,
    "change_order": None,
    "place_order": None,
    "complaint": None,
}

# D7 (ABCD): "flow/subflow" (subflow without ABCD's numeric suffix, e.g. timing_4 → timing).
D7_SUBFLOWS: dict[str, str | None] = {
    "account_access/recover_password": "account_access",
    "account_access/recover_username": "account_access",
    "account_access/reset_2fa": "account_access",
    "manage_account/manage_change_name": "account_access",
    "manage_account/manage_change_phone": "account_access",
    "manage_account/manage_change_address": "delivery_issues",
    "manage_account/status_shipping_question": "delivery_issues",
    "manage_account/manage_payment_method": "payment_issues",
    "manage_account/status_credit_missing": None,
    "manage_account/status_service_added": None,
    "manage_account/status_service_removed": None,
    "order_issue/status_delivery_date": "delivery_issues",
    "order_issue/status_delivery_time": "delivery_issues",
    "order_issue/status_mystery_fee": "payment_issues",
    "order_issue/status_payment_method": "payment_issues",
    "order_issue/status_quantity": None,
    "order_issue/manage_cancel": None,
    "order_issue/manage_create": None,
    "order_issue/manage_downgrade": None,
    "order_issue/manage_upgrade": None,
    "product_defect/refund_initiate": "refund_requests",
    "product_defect/refund_status": "refund_requests",
    "product_defect/refund_update": "refund_requests",
    "product_defect/return_color": "product_complaints",
    "product_defect/return_size": "product_complaints",
    "product_defect/return_stain": "product_complaints",
    "purchase_dispute/bad_price_competitor": None,
    "purchase_dispute/bad_price_yesterday": None,
    "purchase_dispute/mistimed_billing_already_returned": "payment_issues",
    "purchase_dispute/mistimed_billing_never_bought": "payment_issues",
    "purchase_dispute/out_of_stock_general": "general_enquiries",
    "purchase_dispute/out_of_stock_one_item": "general_enquiries",
    "purchase_dispute/promo_code_invalid": "payment_issues",
    "purchase_dispute/promo_code_out_of_date": "payment_issues",
    "shipping_issue/cost": "delivery_issues",
    "shipping_issue/manage": "delivery_issues",
    "shipping_issue/missing": "delivery_issues",
    "shipping_issue/status": "delivery_issues",
    **{
        f"single_item_query/{item}_{kind}": "general_enquiries"
        for item in ("boots", "jacket", "jeans", "shirt")
        for kind in ("how", "other")
    },
    "storewide_query/membership": "general_enquiries",
    "storewide_query/policy": "general_enquiries",
    "storewide_query/pricing": "general_enquiries",
    "storewide_query/timing": "general_enquiries",
    "subscription_inquiry/manage_dispute_bill": "subscription_issues",
    "subscription_inquiry/manage_extension": "subscription_issues",
    "subscription_inquiry/manage_pay_bill": "subscription_issues",
    "subscription_inquiry/status_due_amount": "subscription_issues",
    "subscription_inquiry/status_due_date": "subscription_issues",
    "subscription_inquiry/status_questions": "subscription_issues",
    "troubleshoot_site/credit_card": "technical_problems",
    "troubleshoot_site/search_results": "technical_problems",
    "troubleshoot_site/shopping_cart": "technical_problems",
    "troubleshoot_site/slow_speed": "technical_problems",
}

TRAINING_D1: dict[str, str | None] = {
    **D1_INTENTS,
    "cancel_order": "general_enquiries",  # rule 5
    "change_order": "general_enquiries",  # rule 5
    "place_order": "general_enquiries",  # rule 5
    "complaint": None,  # not a product complaint; kept out
}

TRAINING_D7: dict[str, str | None] = {
    **D7_SUBFLOWS,
    "order_issue/manage_cancel": "general_enquiries",  # rule 5
    "order_issue/manage_create": "general_enquiries",  # rule 5
    "order_issue/manage_downgrade": "general_enquiries",  # rule 5
    "order_issue/manage_upgrade": "general_enquiries",  # rule 5
    "order_issue/status_quantity": "general_enquiries",  # rule 5
    "purchase_dispute/bad_price_competitor": "payment_issues",  # rule 6
    "purchase_dispute/bad_price_yesterday": "payment_issues",  # rule 6
    "manage_account/status_credit_missing": "subscription_issues",  # rule 3
    "manage_account/status_service_added": "subscription_issues",  # rule 3
    "manage_account/status_service_removed": "subscription_issues",  # rule 3
}

BANKING77_EVAL: dict[str, str | None] = {
    # Payment Issues: a charge or fee the customer is querying (guide: "a charge, a fee").
    "card_payment_fee_charged": "payment_issues",
    "card_payment_not_recognised": "payment_issues",
    "card_payment_wrong_exchange_rate": "payment_issues",
    "cash_withdrawal_charge": "payment_issues",
    "direct_debit_payment_not_recognised": "payment_issues",
    "extra_charge_on_statement": "payment_issues",
    "pending_card_payment": "payment_issues",
    "reverted_card_payment?": "payment_issues",
    "transaction_charged_twice": "payment_issues",
    "transfer_fee_charged": "payment_issues",
    # Refund Requests: money back, or news of a refund.
    "Refund_not_showing_up": "refund_requests",
    "request_refund": "refund_requests",
    # Account Access: login and account details (D1's delete_account is Account Access too).
    "edit_personal_details": "account_access",
    "passcode_forgotten": "account_access",
    "terminate_account": "account_access",
    # Delivery Issues: where the ordered item (a card) is, and when it arrives.
    "card_arrival": "delivery_issues",
    "card_delivery_estimate": "delivery_issues",
    # General Enquiries: information about products and policies.
    "age_limit": "general_enquiries",
    "atm_support": "general_enquiries",
    "card_acceptance": "general_enquiries",
    "country_support": "general_enquiries",
    "fiat_currency_support": "general_enquiries",
    "supported_cards_and_currencies": "general_enquiries",
    "top_up_limits": "general_enquiries",
    "visa_or_mastercard": "general_enquiries",
    # Excluded: straddle two categories (fee policy question vs charge; declined payment is
    # Technical or Payment under rule 2; mixed limit and how-to questions).
    "declined_card_payment": None,
    "disposable_card_limits": None,
    "exchange_charge": None,
    "top_up_by_bank_transfer_charge": None,
    "top_up_by_card_charge": None,
    # Excluded: physical card, PIN or app faults, not the website (Technical Problems is only
    # the website in the guide).
    "apple_pay_or_google_pay": None,
    "card_not_working": None,
    "card_swallowed": None,
    "contactless_not_working": None,
    "virtual_card_not_working": None,
    # Excluded: banking operations with no e-commerce counterpart.
    "activate_my_card": None,
    "automatic_top_up": None,
    "balance_not_updated_after_bank_transfer": None,
    "balance_not_updated_after_cheque_or_cash_deposit": None,
    "beneficiary_not_allowed": None,
    "cancel_transfer": None,
    "card_about_to_expire": None,
    "card_linking": None,
    "cash_withdrawal_not_recognised": None,
    "change_pin": None,
    "compromised_card": None,
    "declined_cash_withdrawal": None,
    "declined_transfer": None,
    "exchange_rate": None,
    "exchange_via_app": None,
    "failed_transfer": None,
    "get_disposable_virtual_card": None,
    "get_physical_card": None,
    "getting_spare_card": None,
    "getting_virtual_card": None,
    "lost_or_stolen_card": None,
    "lost_or_stolen_phone": None,
    "order_physical_card": None,
    "pending_cash_withdrawal": None,
    "pending_top_up": None,
    "pending_transfer": None,
    "pin_blocked": None,
    "receiving_money": None,
    "top_up_by_cash_or_cheque": None,
    "top_up_failed": None,
    "top_up_reverted": None,
    "topping_up_by_card": None,
    "transfer_into_account": None,
    "transfer_not_received_by_recipient": None,
    "transfer_timing": None,
    "unable_to_verify_identity": None,
    "verify_my_identity": None,
    "verify_source_of_funds": None,
    "verify_top_up": None,
    "why_verify_identity": None,
    "wrong_amount_of_cash_received": None,
    "wrong_exchange_rate_for_cash_withdrawal": None,
}

SENTIMENTS: tuple[str, ...] = ("negative", "neutral", "positive")

# emotions.txt order: a row's label ids index this tuple.
GOEMOTIONS_EMOTIONS: tuple[str, ...] = (
    "admiration", "amusement", "anger", "annoyance", "approval", "caring", "confusion",
    "curiosity", "desire", "disappointment", "disapproval", "disgust", "embarrassment",
    "excitement", "fear", "gratitude", "grief", "joy", "love", "nervousness", "optimism",
    "pride", "realization", "relief", "remorse", "sadness", "surprise", "neutral",
)  # fmt: skip

_GOEMOTIONS_GROUPS = {
    "positive": (
        "amusement", "excitement", "joy", "love", "desire", "optimism", "caring", "pride",
        "admiration", "gratitude", "relief", "approval",
    ),
    "negative": (
        "fear", "nervousness", "remorse", "embarrassment", "disappointment", "sadness", "grief",
        "disgust", "anger", "annoyance", "disapproval",
    ),
    "neutral": ("neutral",),
    None: ("realization", "surprise", "curiosity", "confusion"),  # the authors' "ambiguous"
}  # fmt: skip
GOEMOTIONS_SENTIMENT: dict[str, str | None] = {
    emotion: group for group, emotions in _GOEMOTIONS_GROUPS.items() for emotion in emotions
}


def goemotions_sentiment(emotions: list[str]) -> str | None:
    """One sentiment when every emotion of the row maps to it; ``None`` if mixed or ambiguous."""
    groups = {GOEMOTIONS_SENTIMENT[e] for e in emotions}
    return groups.pop() if len(groups) == 1 else None


# D9 Help Desk Tickets: the company's operational priority -> ResolveAI level, for evaluating the
# priority scorer only (P6-T4). Fixed before any run. The five-step Jira-style scale is collapsed
# onto four levels by order: both ends of the scale share a level. "unknown" is not a label.
D9_PRIORITY: dict[str, str | None] = {
    "Lowest": "low",
    "Low": "low",
    "Medium": "medium",
    "High": "high",
    "Highest": "critical",
    "Blocker": "critical",
    "unknown": None,
}

_SUFFIX = re.compile(r"_\d+$")


def d7_subflow_key(flow: str, subflow: str) -> str:
    return f"{flow}/{_SUFFIX.sub('', subflow)}"
