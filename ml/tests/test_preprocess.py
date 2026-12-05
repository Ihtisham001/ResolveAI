"""Offline tests of preprocessing (P5-T4): the shared text function and the build steps."""

import json
from pathlib import Path

import pytest

from resolveai_ml.labels import (
    CATEGORIES,
    D1_INTENTS,
    D7_SUBFLOWS,
    TRAINING_D1,
    TRAINING_D7,
)
from resolveai_ml.preprocess import build
from resolveai_ml.preprocess.text import ENTITY, PREPROCESS_VERSION, has_words, prepare

GOLDEN = Path(__file__).parent / "fixtures" / "preprocess_golden.json"


# --- prepare ------------------------------------------------------------------------------


def test_golden_fixture_pins_every_output() -> None:
    """The online runtime (P5-T7) must pass this same file; a change here needs a new version."""
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert golden["preprocess_version"] == PREPROCESS_VERSION
    assert len(golden["cases"]) >= 40
    for case in golden["cases"]:
        assert prepare(case["input"]) == case["expected"], case["input"]


@pytest.mark.parametrize(
    "text",
    [
        "{{Order Number}}",
        "<PII>",
        "<email>",
        "a@b.io",
        "https://x.example/y",
        "www.example.com",
        "(977) 625-2661",
        "+44 20 7946 0958",
        "1234567",
    ],
)
def test_every_entity_becomes_the_one_neutral_token(text: str) -> None:
    assert prepare(f"see {text} now") == f"see {ENTITY} now"


def test_source_cannot_be_read_from_entity_tokens() -> None:
    d1 = prepare("track {{Order Number}} to {{Delivery City}}")
    d7 = prepare("track <PII> to <PII>")
    assert d1 == d7 == f"track {ENTITY} to {ENTITY}"
    assert prepare("<PII> <PII>, <NUMBER>") == ENTITY


def test_amounts_short_numbers_and_punctuation_are_kept() -> None:
    assert prepare("Charged $40.50 twice on 12/03!") == "charged $40.50 twice on 12/03!"
    assert prepare("card ending 1234") == "card ending 1234"


def test_unicode_case_and_whitespace_are_normalised() -> None:
    assert prepare("  Ｆｕｌｌ　WIDTH\tﬁle\n") == "full width file"


def test_has_words() -> None:
    assert not has_words(prepare("<PII>, {{Order Number}}!"))
    assert not has_words("")
    assert has_words(prepare("<PII> my cart is broken"))


def test_prepare_uses_only_the_standard_library() -> None:
    """So the online runtime can carry an identical copy without ml/ dependencies."""
    source = (Path(build.__file__).parent / "text.py").read_text(encoding="utf-8")
    imports = {line.split()[1] for line in source.splitlines() if line.startswith("import ")}
    assert imports <= {"re", "unicodedata"}
    assert "from " not in "".join(line for line in source.splitlines() if line.startswith("from"))


# --- training map -------------------------------------------------------------------------

FROZEN_OPEN_D7 = {
    "manage_account/status_credit_missing",
    "manage_account/status_service_added",
    "manage_account/status_service_removed",
    "order_issue/status_quantity",
    "order_issue/manage_cancel",
    "order_issue/manage_create",
    "order_issue/manage_downgrade",
    "order_issue/manage_upgrade",
    "purchase_dispute/bad_price_competitor",
    "purchase_dispute/bad_price_yesterday",
}


def test_provisional_map_is_frozen_for_the_gold_strata() -> None:
    """Changing it would change the gold pool, and gold sample would refuse to redraw."""
    assert {k for k, v in D7_SUBFLOWS.items() if v is None} == FROZEN_OPEN_D7
    assert {k for k, v in D1_INTENTS.items() if v is None} == {
        "cancel_order", "change_order", "place_order", "complaint"
    }  # fmt: skip


def test_training_map_applies_the_guide_rules() -> None:
    assert TRAINING_D1.keys() == D1_INTENTS.keys() and TRAINING_D7.keys() == D7_SUBFLOWS.keys()
    assert [k for k, v in TRAINING_D1.items() if v is None] == ["complaint"]
    assert all(v is not None for v in TRAINING_D7.values())
    assert set(TRAINING_D1.values()) - {None} <= set(CATEGORIES)
    assert set(TRAINING_D7.values()) <= set(CATEGORIES)
    for intent in ("cancel_order", "change_order", "place_order"):
        assert TRAINING_D1[intent] == "general_enquiries"  # rule 5
    assert TRAINING_D7["order_issue/status_quantity"] == "general_enquiries"  # rule 5
    assert TRAINING_D7["purchase_dispute/bad_price_yesterday"] == "payment_issues"  # rule 6
    assert TRAINING_D7["manage_account/status_service_added"] == "subscription_issues"  # rule 3
    mapped_before = {k: v for k, v in D7_SUBFLOWS.items() if v is not None}
    assert all(TRAINING_D7[k] == v for k, v in mapped_before.items())


# --- build steps --------------------------------------------------------------------------


def convo(convo_id: int, flow: str, subflow: str, text: str) -> dict[str, object]:
    return {
        "convo_id": convo_id,
        "scenario": {"flow": flow, "subflow": subflow, "personal": {}, "order": {}},
        "original": [["customer", text], ["action", "look up"]],
    }


def test_rows_from_both_sources_use_the_training_map() -> None:
    d1 = build.d1_rows([{"instruction": "Cancel {{Order Number}}", "intent": "cancel_order"}])
    assert d1 == [
        {"id": "d1-00000", "source": "d1", "source_label": "cancel_order",
         "label": "general_enquiries", "text": f"cancel {ENTITY}"}
    ]  # fmt: skip
    d7 = build.d7_rows([convo(12, "order_issue", "manage_cancel_2", "Cancel my order please")])
    assert d7[0]["source_label"] == "order_issue/manage_cancel"
    assert d7[0]["label"] == "general_enquiries" and d7[0]["id"] == "d7-00012"


def row(id_: str, text: str, label: str | None = "payment_issues", source: str = "d1") -> dict:
    return {"id": id_, "source": source, "source_label": "x", "label": label, "text": text}


def test_empty_and_unmapped_rows_are_dropped() -> None:
    rows = [row("a", ENTITY), row("b", "real text"), row("c", "complaint", None)]
    assert [r["id"] for r in build.mapped(build.without_empty(rows))] == ["b"]


def test_deduplicate_keeps_first_copy_and_drops_conflicts_per_source() -> None:
    rows = [
        row("1", "charged twice"),
        row("2", "charged twice"),
        row("3", "where is it", "delivery_issues"),
        row("4", "where is it", "refund_requests"),
        row("5", "charged twice", source="d7"),  # other source: kept
    ]
    kept, removed = build.deduplicate(rows)
    assert [r["id"] for r in kept] == ["1", "5"]
    assert removed == {"duplicate_rows": 1, "conflicting_rows": 2, "conflicting_texts": 1}


def test_gold_neighbours_are_dropped() -> None:
    rows = [
        row("near", "i was charged twice for my jacket order yesterday"),
        row("far", "how do i reset my password on the website"),
        row("other", "my package never arrived at my house"),
    ]
    gold = ["i was charged twice for my jacket order yesterday!", "the search bar is broken"]
    kept, dropped = build.without_gold_neighbours(rows, gold)
    assert [r["id"] for r in kept] == ["far", "other"] and dropped == 1


def test_clusters_link_near_duplicates_transitively() -> None:
    texts = [
        "i want to cancel my order number __ent__ please",
        "i want to cancel my order number __ent__ please!",
        "i want to cancel my order number __ent__ please!!",
        "the website search does not return any results",
        "the website search does not return any results at all today",
        "reset my password",
    ]
    ids = build.clusters(texts, threshold=0.9, chunk=2)
    assert ids[0] == ids[1] == ids[2]
    assert len({ids[0], ids[3], ids[5]}) == 3


def test_held_out_split_never_shares_a_group() -> None:
    rows = []
    for category in ("payment_issues", "delivery_issues"):
        for g in range(10):
            for copy in range(3):
                rows.append(
                    {**row(f"{category}-{g}-{copy}", f"t{g}", category), "group": f"{category}{g}"}
                )
    rows.append({**row("d7", "x", source="d7"), "group": "z"})
    build.assign_splits(rows)
    test_groups = {r["group"] for r in rows if r["split"] == "test"}
    train_groups = {r["group"] for r in rows if r["split"] == "train" and r["source"] == "d1"}
    assert test_groups and not test_groups & train_groups
    assert next(r for r in rows if r["source"] == "d7")["split"] == "train"
    again = [dict(r) for r in rows]
    build.assign_splits(again)
    assert [r["split"] for r in again] == [r["split"] for r in rows]


def test_build_end_to_end_on_a_fixture_is_deterministic() -> None:
    intents = {"payment_issue": "payment_issues", "track_order": "delivery_issues"}
    d1 = [
        {"instruction": f"{verb} {thing} number {i}", "intent": intent}
        for intent, verb in (("payment_issue", "pay for"), ("track_order", "track"))
        for i, thing in enumerate(["order", "parcel", "jacket", "boots", "shirt"] * 2)
    ] + [{"instruction": "complaint about staff", "intent": "complaint"}]
    assert all(TRAINING_D1[r["intent"]] in (*intents.values(), None) for r in d1)
    d7 = {
        "train": [
            convo(1, "troubleshoot_site", "slow_speed_1", "the site is so slow today"),
            convo(2, "order_issue", "manage_cancel_1", "cancel my order"),
            convo(3, "order_issue", "manage_cancel_1", "hello"),  # no content
        ],
        "dev": [],
        "test": [],
    }
    rows, stats = build.build(d1, d7, gold=["the site is so slow today"])
    assert [s["total"] for s in stats["steps"]] == [24, 23, 22, 22, 21]
    assert stats["unmapped_dropped"] == {"complaint": 1}
    assert stats["gold"]["training_rows_dropped"] == 1
    assert stats["remapped_by_training_map"] == {"general_enquiries": 1}
    assert {r["split"] for r in rows if r["source"] == "d1"} == {"train", "test"}
    again, _ = build.build(d1, d7, gold=["the site is so slow today"])
    assert build.jsonl_bytes(rows) == build.jsonl_bytes(again)
    assert set(json.loads(build.jsonl_bytes(rows).splitlines()[0])) == {
        "id", "source", "source_label", "label", "group", "split", "text"
    }  # fmt: skip


def test_committed_report_matches_committed_stats() -> None:
    stats = json.loads((build.REPORT_DIR / "stats.json").read_text(encoding="utf-8"))
    report = (build.REPORT_DIR / "PREPROCESS_REPORT.md").read_text(encoding="utf-8")
    assert report == build.render(stats)
    assert stats["preprocess_version"] == PREPROCESS_VERSION
    final = stats["steps"][-1]["total"]
    assert (
        final
        == stats["output"]["rows"]
        == sum(sum(counts.values()) for counts in stats["labels"].values())
    )
