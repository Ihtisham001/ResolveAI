"""Offline tests of the EDA (P5-T2): fixtures with exact expected values; no dataset needed."""

import json
import re

import numpy as np

from resolveai_ml.data.sources import MANIFEST_PATH, ML_ROOT
from resolveai_ml.eda import leakage, stats
from resolveai_ml.eda.report import render
from resolveai_ml.eda.text import abcd_ticket, has_content, scrub, strip_placeholders
from resolveai_ml.labels import (
    BANKING77_EVAL,
    CATEGORIES,
    D1_INTENTS,
    D7_SUBFLOWS,
    GOEMOTIONS_EMOTIONS,
    GOEMOTIONS_SENTIMENT,
    SENTIMENTS,
    d7_subflow_key,
    goemotions_sentiment,
)

SCENARIO = {
    "personal": {
        "customer_name": "crystal minh",
        "email": "cminh730@email.com",
        "phone": "(977) 625-2661",
        "username": "cminh730",
    },
    "order": {"order_id": "4870952797"},
}


def test_scrub_replaces_identity_details_and_generic_pii() -> None:
    text = (
        "I'm Crystal Minh, cminh730, order 4870952797, call (977) 625-2661 or x@y.org, ref 1234567"
    )
    assert scrub(text, SCENARIO) == (
        "I'm <PII>, <PII>, order <PII>, call <PII> or <EMAIL>, ref <NUMBER>"
    )


def test_has_content_ignores_greetings_and_identity() -> None:
    for empty in ("HEY HO!", "hello, my name is <PII>", "<PII>", "Username: <PII>", "yes", ""):
        assert not has_content(empty), empty
    assert has_content("my cart is broken")
    assert has_content("Hi! I need to return an item")


def test_abcd_ticket_keeps_the_request_before_the_first_action() -> None:
    conversation = {
        "scenario": SCENARIO,
        "original": [
            ["agent", "Hi! How can I help you?"],
            ["customer", "HEY HO!"],
            ["customer", "I got the wrong size, Crystal Minh here"],
            ["customer", "Username: cminh730"],
            ["customer", "can I swap it?"],
            ["action", "Account has been pulled up for Crystal Minh."],
            ["customer", "thanks"],
        ],
    }
    assert abcd_ticket(conversation) == "I got the wrong size, <PII> here can I swap it?"
    assert abcd_ticket(conversation, max_turns=1) == "I got the wrong size, <PII> here"


def test_summary_duplicates_and_lengths() -> None:
    assert stats.summary([5, 1, 3, 2, 4]) == {
        "n": 5,
        "min": 1,
        "p25": 1,
        "median": 2,
        "p75": 4,
        "p95": 5,
        "max": 5,
        "mean": 3.0,
    }
    records = [("Refund please", "a"), ("refund  PLEASE", "a"), ("refund please", "b"), ("x", "c")]
    assert stats.duplicates(records) == {
        "rows": 4,
        "exact_duplicate_rows": 0,
        "normalised_duplicate_rows": 2,
        "distinct_normalised_texts": 2,
        "conflicting_texts": 1,
        "conflicting_rows": 3,
    }
    lengths = stats.lengths_by_label([("one two", "a"), ("one two three four", "a")])
    assert lengths["a"]["words"]["median"] == 2
    assert lengths["_all"]["chars"]["max"] == 18


def test_placeholders_flag_label_revealing_ones() -> None:
    records = [("ship to {{Delivery City}}", "delivery")] * 20 + [
        ("order {{Order Number}}", "track"),
        ("cancel {{Order Number}}", "cancel"),
    ] * 15
    result = stats.placeholders(records)
    assert result["label_revealing"] == {
        "{{Delivery City}}": {"label": "delivery", "rows": 20, "share": 1.0}
    }
    assert result["share_with_placeholder"] == {"cancel": 1.0, "delivery": 1.0, "track": 1.0}
    assert strip_placeholders("Order {{Order Number}}  NOW") == "order now"


def test_grouped_split_never_puts_a_group_on_both_sides() -> None:
    labels = ["a", "b"] * 40
    groups = [f"g{i // 4}" for i in range(80)]
    train, test = leakage.grouped_split(labels, groups, folds=5, seed=42)
    assert set(train).isdisjoint(test) and len(train) + len(test) == 80
    assert {groups[i] for i in train}.isdisjoint({groups[i] for i in test})


def test_max_similarity_finds_copies_and_unrelated_texts() -> None:
    train = ["where is my parcel", "reset my password please", "cancel my subscription"]
    best = leakage.max_similarity(train, ["where is my parcel", "zzzz qqqq"])
    assert np.isclose(best[0], 1.0) and best[1] < 0.2
    summary = leakage.similarity_summary(np.array([1.0, 0.85, 0.1, 0.92]))
    assert summary["share_at_least_0.9"] == 0.5 and summary["share_at_least_0.8"] == 0.75


def test_label_maps_cover_every_label_in_the_acquired_files() -> None:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))["datasets"]
    d1 = next(iter(manifest["D1"]["stats"].values()))
    assert set(D1_INTENTS) == set(d1["label_counts"]["intent"])
    d7 = next(iter(manifest["D7"]["stats"].values()))
    keys = {
        d7_subflow_key(*key.split("/", 1))
        for split in d7["splits"].values()
        for key in split["subflows"]
    }
    assert keys == set(D7_SUBFLOWS)
    mapped = set(D1_INTENTS.values()) | set(D7_SUBFLOWS.values())
    assert mapped - {None} == set(CATEGORIES)
    d6 = manifest["D6"]["stats"]["test.csv"]["label_counts"]["category"]
    assert set(BANKING77_EVAL) == set(d6)  # every intent decided: mapped or excluded
    assert set(BANKING77_EVAL.values()) - {None} <= set(CATEGORIES)
    d8 = manifest["D8"]["stats"]
    assert d8["emotions.txt"]["emotions"] == list(GOEMOTIONS_EMOTIONS)  # ids index this order
    assert set(GOEMOTIONS_SENTIMENT) == set(GOEMOTIONS_EMOTIONS)
    assert set(GOEMOTIONS_SENTIMENT.values()) == {*SENTIMENTS, None}
    for split in ("train.tsv", "test.tsv"):
        assert max(int(i) for i in d8[split]["label_id_counts"]) < len(GOEMOTIONS_EMOTIONS)


def test_goemotions_sentiment_needs_one_agreeing_group() -> None:
    assert goemotions_sentiment(["joy", "gratitude"]) == "positive"
    assert goemotions_sentiment(["neutral"]) == "neutral"
    assert goemotions_sentiment(["anger", "joy"]) is None  # mixed
    assert goemotions_sentiment(["confusion"]) is None  # the authors' ambiguous group
    assert goemotions_sentiment(["neutral", "annoyance"]) is None


def test_d6_is_evaluation_only() -> None:
    # Preprocessing builds the training data: it must never read D6 or the evaluation map.
    for path in (ML_ROOT / "src" / "resolveai_ml" / "preprocess").glob("*.py"):
        code = path.read_text(encoding="utf-8")
        assert '"D6"' not in code and "BANKING77" not in code, path.name
        assert '"D8"' not in code and "GOEMOTIONS" not in code, path.name  # sentiment only


def test_the_committed_report_matches_the_committed_stats() -> None:
    out = ML_ROOT / "reports" / "eda"
    result = json.loads((out / "stats.json").read_text(encoding="utf-8"))
    report = (out / "EDA_REPORT.md").read_text(encoding="utf-8")
    assert render(result) == report
    for figure in re.findall(r"\]\((figures/[^)]+)\)", report):
        assert (out / figure).is_file(), figure
