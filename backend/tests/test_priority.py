"""Priority scorer (P6-T4): one test per rule, the level cut-offs and the FR-4.4 sentiment cap."""

import ast
from pathlib import Path

import pytest

from ml_runtime import priority
from ml_runtime.priority import DEFAULT_RULES, Reason, Signals, level_for, matched_terms, recommend

QUIET = "Please tell me your opening hours."


def signals(text: str = QUIET, **overrides: object) -> Signals:
    values: dict[str, object] = {
        "category": "general_enquiries",
        "sentiment": "neutral",
        "polarity": 0.0,
        "repeat_contacts_7d": 0,
        "duplicate_cluster_24h": 0,
    }
    values.update(overrides)
    return Signals(text=text, **values)  # type: ignore[arg-type]


def codes(text: str = QUIET, **overrides: object) -> dict[str, Reason]:
    return {r.code: r for r in recommend(signals(text, **overrides)).reasons}


@pytest.mark.parametrize(
    ("category", "points"),
    [("account_access", 30), ("payment_issues", 30), ("technical_problems", 20),
     ("refund_requests", 15), ("delivery_issues", 15), ("subscription_issues", 15),
     ("product_complaints", 10), ("general_enquiries", 5)],
)  # fmt: skip
def test_category_base(category: str, points: int) -> None:
    reason = codes(category=category)["category"]
    assert (reason.points, reason.detail) == (points, category)


def test_every_classifier_category_has_a_base() -> None:
    assert set(DEFAULT_RULES.base) == {
        "payment_issues", "delivery_issues", "refund_requests", "account_access",
        "subscription_issues", "general_enquiries", "technical_problems", "product_complaints",
    }  # fmt: skip


def test_unknown_or_missing_category_adds_nothing_and_says_so() -> None:
    assert "category" not in codes(category="something_new")
    result = recommend(signals(category=None))
    assert "category" not in {r.code for r in result.reasons}
    assert any("no category" in note for note in result.notes)


def test_security_terms_add_40_once_and_name_the_terms() -> None:
    reason = codes("My account was HACKED and there is an unauthorised charge, fraud!")["security"]
    assert reason.points == 40
    assert reason.detail == "hacked, unauthorised, fraud"


def test_urgency_terms_add_15_including_phrases_and_curly_apostrophes() -> None:
    assert codes("I can\u2019t access my account")["urgency"].points == 15
    assert codes("Please fix this as soon as possible")["urgency"].detail == "as soon as possible"


def test_terms_match_whole_words_only() -> None:
    assert (
        matched_terms("The breaches were urgentness and stolenware", DEFAULT_RULES.security_terms)
        == []
    )
    assert "urgency" not in codes("urgentness")


def test_negative_sentiment_adds_up_to_10() -> None:
    assert codes(sentiment="negative", polarity=-0.42)["sentiment"].points == 4
    assert codes(sentiment="negative", polarity=-1.0)["sentiment"].points == 10
    assert "sentiment" not in codes(sentiment="positive", polarity=0.9)
    assert "sentiment" not in codes(sentiment="neutral", polarity=-0.2)


def test_repeat_contacts_add_8_each_capped_at_24() -> None:
    assert codes(repeat_contacts_7d=1)["repeat_contacts"].points == 8
    assert codes(repeat_contacts_7d=5)["repeat_contacts"].points == 24
    assert "repeat_contacts" not in codes(repeat_contacts_7d=0)


def test_duplicate_cluster_adds_5_each_capped_at_20() -> None:
    assert codes(duplicate_cluster_24h=2)["duplicate_cluster"].points == 10
    assert codes(duplicate_cluster_24h=9)["duplicate_cluster"].points == 20


def test_unavailable_signals_add_nothing_and_are_noted() -> None:
    result = recommend(Signals(text=QUIET))
    assert result.reasons == () and result.score == 0 and result.level == "low"
    assert len(result.notes) == 4


@pytest.mark.parametrize(
    ("score", "level"),
    [(0, "low"), (24, "low"), (25, "medium"), (49, "medium"), (50, "high"), (74, "high"),
     (75, "critical"), (200, "critical")],
)  # fmt: skip
def test_level_cut_offs(score: int, level: str) -> None:
    assert level_for(score) == level


def test_score_is_the_sum_of_the_reasons() -> None:
    result = recommend(
        signals(
            "Hacked account, urgent!",
            category="account_access",
            sentiment="negative",
            polarity=-0.8,
            repeat_contacts_7d=1,
            duplicate_cluster_24h=1,
        )
    )
    assert result.score == 30 + 40 + 15 + 8 + 8 + 5 == sum(r.points for r in result.reasons)
    assert result.level == "critical" and result.rules_version == "priority-rules-v1"


def test_sentiment_alone_never_raises_above_medium() -> None:
    # 30 (payment) + 15 (urgent) = 45, Medium; negative sentiment would add 10 to reach High.
    result = recommend(
        signals(
            "Urgent: the payment page fails",
            category="payment_issues",
            sentiment="negative",
            polarity=-1.0,
        )
    )
    assert result.score == 55
    assert (result.level, result.capped_by_sentiment_rule) == ("medium", True)
    # Without sentiment the same ticket is Medium too; with other signals it may rise.
    lifted = recommend(
        signals(
            "Urgent: the payment page fails",
            category="payment_issues",
            sentiment="negative",
            polarity=-1.0,
            repeat_contacts_7d=1,
        )
    )
    assert (lifted.level, lifted.capped_by_sentiment_rule) == ("high", False)


def test_module_uses_only_the_standard_library() -> None:
    """The offline evaluation loads this file on its own (ml/ never imports the backend)."""
    tree = ast.parse(Path(priority.__file__).read_text(encoding="utf-8"))
    imported = {
        name.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for name in (
            [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
        )
    }
    assert imported <= {"re", "unicodedata", "collections", "dataclasses"}
