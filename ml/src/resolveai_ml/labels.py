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

_SUFFIX = re.compile(r"_\d+$")


def d7_subflow_key(flow: str, subflow: str) -> str:
    return f"{flow}/{_SUFFIX.sub('', subflow)}"
