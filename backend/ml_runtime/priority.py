"""Priority recommendation (P6-T4, FR-4.2 to FR-4.4, AI_ML_STRATEGY §3.3): a transparent score.

Standard library only, so the offline evaluation (``ml/``) loads this exact file and scores what
ships. The rules are **fixed defaults written before any evaluation** and versioned
(``RULES_VERSION``); they were not tuned on any data (owner's decision, 2026-12-07).

    score = base[category]
          + 40 if a security term appears (hacked, unauthorised, fraud, stolen, breach, phishing…)
          + 15 if an urgency term appears (urgent, asap, immediately, deadline, cannot access…)
          + min(10, 10 * negativity) for negative sentiment (negativity = -polarity)
          + 8 per other ticket from the same customer in the 7 days before (cap 24)
          + 5 per ticket from another customer within 24 hours that is a possible duplicate (cap 20)
    Low < 25 ≤ Medium < 50 ≤ High < 75 ≤ Critical

Every contributing term is returned as a reason. **Sentiment alone never raises the priority above
Medium (FR-4.4):** if the score without the sentiment term is at most Medium, the level is capped
at Medium. A signal that could not be computed (no category, ticket not embedded yet) adds nothing
and is reported as a note, never guessed. Term matching is plain word matching on the ticket text
(no negation handling: "not urgent" still matches "urgent"), which the reasons make visible.
"""

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field

RULES_VERSION = "priority-rules-v1"
LEVELS = ("low", "medium", "high", "critical")


@dataclass(frozen=True)
class Rules:
    version: str
    base: dict[str, int]
    security_terms: tuple[str, ...]
    security_points: int
    urgency_terms: tuple[str, ...]
    urgency_points: int
    sentiment_cap: int
    repeat_points: int
    repeat_cap: int
    duplicate_points: int
    duplicate_cap: int
    # Lowest score of medium, high and critical.
    cut_offs: tuple[int, int, int]


DEFAULT_RULES = Rules(
    version=RULES_VERSION,
    base={
        "account_access": 30,
        "payment_issues": 30,
        "technical_problems": 20,
        "refund_requests": 15,
        "delivery_issues": 15,
        "subscription_issues": 15,
        "product_complaints": 10,
        "general_enquiries": 5,
    },
    security_terms=(
        "hacked",
        "unauthorised",
        "unauthorized",
        "fraud",
        "fraudulent",
        "stolen",
        "breach",
        "phishing",
        "compromised",
        "identity theft",
    ),
    security_points=40,
    urgency_terms=(
        "urgent",
        "urgently",
        "asap",
        "as soon as possible",
        "immediately",
        "emergency",
        "deadline",
        "cannot access",
        "can't access",
        "can not access",
        "outage",
    ),
    urgency_points=15,
    sentiment_cap=10,
    repeat_points=8,
    repeat_cap=24,
    duplicate_points=5,
    duplicate_cap=20,
    cut_offs=(25, 50, 75),
)


@dataclass(frozen=True)
class Signals:
    """What the score is computed from. ``None`` means the signal could not be computed."""

    text: str
    category: str | None = None
    sentiment: str | None = None  # negative | neutral | positive
    polarity: float | None = None  # P(positive) - P(negative), in [-1, 1]
    repeat_contacts_7d: int | None = None
    duplicate_cluster_24h: int | None = None


@dataclass(frozen=True)
class Reason:
    code: str  # category | security | urgency | sentiment | repeat_contacts | duplicate_cluster
    points: int
    detail: str  # the category label, the matched terms, or the count


@dataclass(frozen=True)
class Recommendation:
    level: str
    score: int
    reasons: tuple[Reason, ...]
    notes: tuple[str, ...] = field(default=())
    capped_by_sentiment_rule: bool = False
    rules_version: str = RULES_VERSION


def level_for(score: int, rules: Rules = DEFAULT_RULES) -> str:
    medium, high, critical = rules.cut_offs
    if score >= critical:
        return "critical"
    if score >= high:
        return "high"
    if score >= medium:
        return "medium"
    return "low"


def _normalise(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    return text.replace("\u2019", "'").replace("\u2018", "'")


def _pattern(term: str) -> re.Pattern[str]:
    words = (re.escape(word) for word in term.split())
    return re.compile(r"(?<![\w'])" + r"\s+".join(words) + r"(?![\w'])")


def matched_terms(text: str, terms: Iterable[str]) -> list[str]:
    """The terms that appear in ``text`` as whole words, in the order of ``terms``."""
    normalised = _normalise(text)
    return [term for term in terms if _pattern(term).search(normalised)]


def recommend(signals: Signals, rules: Rules = DEFAULT_RULES) -> Recommendation:
    reasons: list[Reason] = []
    notes: list[str] = []

    if signals.category is None:
        notes.append("no category suggestion, so no category points")
    elif rules.base.get(signals.category, 0) > 0:
        reasons.append(Reason("category", rules.base[signals.category], signals.category))

    security = matched_terms(signals.text, rules.security_terms)
    if security:
        reasons.append(Reason("security", rules.security_points, ", ".join(security[:3])))
    urgency = matched_terms(signals.text, rules.urgency_terms)
    if urgency:
        reasons.append(Reason("urgency", rules.urgency_points, ", ".join(urgency[:3])))

    sentiment_points = 0
    if signals.sentiment is None or signals.polarity is None:
        notes.append("no sentiment, so no sentiment points")
    elif signals.sentiment == "negative":
        sentiment_points = min(
            rules.sentiment_cap, round(rules.sentiment_cap * max(0.0, -signals.polarity))
        )
        if sentiment_points > 0:
            reasons.append(Reason("sentiment", sentiment_points, f"{signals.polarity:+.2f}"))

    if signals.repeat_contacts_7d is None:
        notes.append("repeat contacts unknown")
    elif signals.repeat_contacts_7d > 0:
        points = min(rules.repeat_cap, rules.repeat_points * signals.repeat_contacts_7d)
        reasons.append(Reason("repeat_contacts", points, str(signals.repeat_contacts_7d)))

    if signals.duplicate_cluster_24h is None:
        notes.append("similar-ticket signal unavailable (ticket not embedded yet)")
    elif signals.duplicate_cluster_24h > 0:
        points = min(rules.duplicate_cap, rules.duplicate_points * signals.duplicate_cluster_24h)
        reasons.append(Reason("duplicate_cluster", points, str(signals.duplicate_cluster_24h)))

    score = sum(reason.points for reason in reasons)
    level = level_for(score, rules)
    capped = False
    # FR-4.4: sentiment alone never lifts a ticket above Medium.
    if LEVELS.index(level) > LEVELS.index("medium") and LEVELS.index(
        level_for(score - sentiment_points, rules)
    ) <= LEVELS.index("medium"):
        level, capped = "medium", True
    return Recommendation(level, score, tuple(reasons), tuple(notes), capped, rules.version)
