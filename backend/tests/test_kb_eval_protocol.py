"""The retrieval evaluation's fixed rules (P7-T3), checked without a database."""

import json
from pathlib import Path
from typing import Any

import pytest

from tests.evaluation import kb_report
from tests.evaluation import kb_retrieval as ev


def test_demo_kb_loads_and_every_expected_article_exists() -> None:
    articles, questions = ev.load_articles(), ev.load_questions()
    slugs = {a["slug"] for a in articles}
    assert len(articles) == 25 and all(a["title"] and a["body"].strip() for a in articles)
    assert len({q["id"] for q in questions}) == len(questions)
    for q in questions:
        assert set(q["expected"]) <= slugs, q["id"]
        assert bool(q["expected"]) == q["in_scope"], q["id"]
    assert {q["split"] for q in questions} == {"dev", "test"}


def test_ranks_and_metrics() -> None:
    assert ev.first_hit_rank(["a", "b", "c"], ["c", "x"]) == 3
    assert ev.first_hit_rank(["a"] * 20, ["b"]) is None
    m = ev.retrieval_metrics([1, 3, None, 6])
    assert (m["recall@1"], m["recall@3"], m["recall@5"]) == (0.25, 0.5, 0.5)
    assert m["mrr@10"] == pytest.approx((1 + 1 / 3 + 1 / 6) / 4)


def test_threshold_rule_prefers_balanced_accuracy_then_the_lower_value() -> None:
    chosen = ev.choose_threshold([0.8, 0.7, 0.6], [0.3, 0.4, 0.65])
    assert chosen == {"threshold": 0.6, "balanced_accuracy": pytest.approx((1 + 2 / 3) / 2)}
    a = ev.abstention([0.8, 0.5], [0.3, 0.9], 0.6)
    assert (a["in_scope_answered"], a["out_of_scope_declined"], a["decline_precision"]) == (
        0.5, 0.5, 0.5,
    )  # fmt: skip


RESULTS = ev.OUT / "retrieval.json"


@pytest.mark.skipif(not RESULTS.exists(), reason="no committed results")
def test_committed_report_matches_results() -> None:
    result = json.loads(Path(RESULTS).read_text(encoding="utf-8"))
    text = (RESULTS.parent / "RETRIEVAL_REPORT.md").read_text(encoding="utf-8")
    assert text == kb_report.render(result)
    assert "synthetic, self-authored" in text.replace("**", "")
    assert result["sufficiency"]["chosen_on"] == "dev"


GENERATION = ev.OUT / "generation.json"


def test_generation_summary_counts_declines_and_checks() -> None:
    from tests.evaluation.rag_generation import summarise

    def row(in_scope: bool, outcome: str, ok: bool = True, by: str | None = None) -> dict[str, Any]:
        validation = {"ok": ok, "cited": [1], "invalid_citations": [],
                      "uncited_claims": [] if ok else ["5 days."]}  # fmt: skip
        return {"in_scope": in_scope, "outcome": outcome, "declined_by": by,
                "validation": validation if outcome == "answered" else None,
                "cites_expected": True, "latency_ms": 1000}  # fmt: skip

    s = summarise([row(True, "answered"), row(True, "answered", ok=False),
                   row(True, "insufficient_context", by="gate"),
                   row(False, "insufficient_context", by="model")])  # fmt: skip
    assert s["in_scope"]["answered"] == pytest.approx(2 / 3)
    assert s["in_scope"]["declined_by_gate"] == pytest.approx(1 / 3)
    assert s["out_of_scope"]["declined"] == 1.0 and s["out_of_scope"]["answered"] == 0
    assert s["all_answered"]["all_checks_passed"] == 0.5
    assert s["all_answered"]["flagged_but_cites_elsewhere"] == 1.0


@pytest.mark.skipif(not GENERATION.exists(), reason="no committed results")
def test_committed_generation_report_matches_results() -> None:
    from tests.evaluation import rag_report

    result = json.loads(Path(GENERATION).read_text(encoding="utf-8"))
    text = (GENERATION.parent / "GENERATION_REPORT.md").read_text(encoding="utf-8")
    assert text == rag_report.render(result)
    assert "No faithfulness or correctness score is claimed" in text.replace("**", "")
