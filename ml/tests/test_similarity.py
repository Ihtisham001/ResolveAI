"""Tests of the similar-ticket evaluation (P6-T2) on small synthetic data; no dataset or model
download needed. The committed report, when present, is checked for protocol and wording."""

import ast
import json
from pathlib import Path

import numpy as np
import pytest
from sklearn.metrics import average_precision_score

from resolveai_ml.similarity import corpora, encoders, evaluate, metrics, report

SRC = Path(evaluate.__file__).parent
RESULTS = evaluate.REPORT_DIR / "results.json"


def _sim(seed: int = 0, n: int = 40, labels: int = 5) -> tuple[np.ndarray, list[str], list[str]]:
    rng = np.random.default_rng(seed)
    lab = [f"l{i % labels}" for i in range(n)]
    centres = rng.normal(size=(labels, 16))
    x = np.array([centres[i % labels] + rng.normal(scale=1.5, size=16) for i in range(n)])
    x /= np.linalg.norm(x, axis=1, keepdims=True)
    groups = [f"g{(i % labels) // 2}" for i in range(n)]
    return (x @ x.T).astype(np.float32), lab, groups


def test_average_precision_matches_sklearn_with_ties_and_weights():
    rng = np.random.default_rng(1)
    score = np.round(rng.random(500), 2)  # many ties
    relevant = rng.random(500) < 0.2
    w = rng.integers(0, 4, 500).astype(float)
    order = np.argsort(-score, kind="stable")
    ours = metrics.average_precision(score[order], relevant[order], w[order])
    assert ours == pytest.approx(average_precision_score(relevant, score, sample_weight=w))


def test_pairs_cover_each_unordered_pair_once_sorted():
    sim, lab, groups = _sim()
    pairs = metrics.Pairs.build(sim, lab, groups)
    assert len(pairs.score) == 40 * 39 // 2
    assert np.all(pairs.i < pairs.j)
    assert np.all(np.diff(pairs.score) <= 0)
    assert pairs.relevant.sum() == 5 * (8 * 7 // 2)
    assert np.all(pairs.hard[pairs.relevant])  # a positive pair always shares the group


def test_threshold_is_lowest_score_reaching_target_precision():
    score = np.array([0.9, 0.8, 0.7, 0.6, 0.5])
    relevant = np.array([True, True, False, True, False])
    pairs = metrics.Pairs(np.zeros(5, int), np.ones(5, int), score, relevant, relevant, 2)
    assert metrics.select_threshold(pairs, 0.75) == {
        "threshold": 0.6,
        "rule": "precision >= 0.75",
        "met": True,
    }
    assert metrics.select_threshold(pairs, 1.0)["threshold"] == 0.8
    unreachable = metrics.Pairs(pairs.i, pairs.j, score, ~relevant | (score < 0.9), relevant, 2)
    chosen = metrics.select_threshold(unreachable, 0.99)
    assert chosen["met"] is False and chosen["rule"].startswith("max F1")


def test_at_threshold_and_uniform_bootstrap_weights_agree():
    sim, lab, groups = _sim()
    pairs = metrics.Pairs.build(sim, lab, groups)
    plain = metrics.pair_metrics(pairs, pairs.weights(None), 0.3)
    ones = metrics.pair_metrics(pairs, pairs.weights(np.ones(40, int)), 0.3)
    assert plain == pytest.approx(ones)
    flagged = pairs.score >= 0.3
    assert plain["precision"] == pytest.approx(pairs.relevant[flagged].mean())


def test_retrieval_on_a_hand_made_matrix():
    sim = np.array([[1, 0.9, 0.1], [0.9, 1, 0.2], [0.1, 0.2, 1]])
    per_query = metrics.retrieval(sim, ["a", "a", "b"], threshold=0.5)
    assert per_query["hit1"].tolist() == [1, 1, 0]
    assert per_query["has_relevant"].tolist() == [True, True, False]
    summary = metrics.retrieval_summary(per_query)
    assert summary["hit1"] == 1.0  # the "b" ticket has no partner and is not counted
    assert summary["suggestion_rate"] == pytest.approx(2 / 3)
    assert summary["suggestion_precision"] == 1.0


def test_single_group_has_no_hard_negative_score():
    sim, lab, _ = _sim()
    pairs = metrics.Pairs.build(sim, lab, ["one"] * 40)
    assert np.isnan(metrics.pair_metrics(pairs, pairs.weights(None), 0.5)["pr_auc_hard"])


def test_bootstrap_is_seeded_and_brackets_the_estimate():
    sim, lab, groups = _sim()
    pairs = metrics.Pairs.build(sim, lab, groups)
    per_query = metrics.retrieval(sim, lab, 0.3)
    a = metrics.bootstrap(pairs, per_query, 0.3, 50, 7)
    assert a == metrics.bootstrap(pairs, per_query, 0.3, 50, 7)
    point = metrics.pair_metrics(pairs, pairs.weights(None), 0.3)["pr_auc"]
    assert a["pr_auc"][0] <= point <= a["pr_auc"][1]


def test_banking_corpus_keeps_author_intents_and_drops_repeats(tmp_path):
    path = tmp_path / "test.csv"
    path.write_text(
        "text,category\nMy card was declined,declined_card_payment\n"
        "my card was declined ,declined_card_payment\nWhere is my card?,card_arrival\n",
        encoding="utf-8",
    )
    items, counts = corpora.banking_corpus(path)
    assert [i["label"] for i in items] == ["declined_card_payment", "card_arrival"]
    assert counts == {"rows": 3, "empty": 0, "repeated_text": 1}
    assert items[0]["raw"] == "My card was declined"


def test_d7_corpus_labels_by_subflow_and_flow():
    def convo(cid, flow, subflow, text):
        return {
            "convo_id": cid,
            "scenario": {"flow": flow, "subflow": subflow, "personal": {}, "order": {}},
            "original": [["customer", text], ["action", "lookup"]],
        }

    items, counts = corpora.d7_corpus(
        [convo(2, "order_issue", "status_4", "where is my order"), convo(1, "x", "y", "hi")]
    )
    assert counts["empty"] == 1
    (item,) = items
    assert item["label"] == "order_issue/status" and item["group"] == "order_issue"


def test_protocol_selects_on_dev_only():
    assert evaluate.SELECTION == "d7_dev"
    assert evaluate.SELECTION not in evaluate.TESTS
    tree = ast.parse((SRC / "evaluate.py").read_text(encoding="utf-8"))
    calls = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "select_threshold"
    ]
    assert len(calls) == 1
    assert ast.unparse(calls[0].args[0]) == "pairs[SELECTION]"


def test_recommendation_keeps_shipped_model_within_margin():
    def result(scores):
        return {
            name: {"threshold": {"threshold": 0.5}, "corpora": {"d7_dev": {"pr_auc": s}}}
            for name, s in scores.items()
        }

    keep = evaluate.recommend(result({"tfidf": 0.3, "minilm": 0.44, "bge-small": 0.45}))
    assert keep["method"] == "minilm" and keep["switch"] is False
    switch = evaluate.recommend(result({"tfidf": 0.3, "minilm": 0.40, "bge-small": 0.45}))
    assert switch["method"] == "bge-small" and switch["switch"] is True


def test_pinned_embedders():
    minilm, bge = encoders.specs()
    assert minilm.pooling == "mean" and bge.pooling == "cls"
    assert len(bge.revision) == 40 and set(bge.sha256) == {"model.onnx", "tokenizer.json"}


@pytest.mark.skipif(not RESULTS.exists(), reason="no committed results")
def test_committed_report_matches_results_and_states_its_limits():
    result = json.loads(RESULTS.read_text(encoding="utf-8"))
    assert result["protocol"]["threshold_selected_on"] == "d7_dev"
    assert set(result["results"]) == {"tfidf", "minilm", "bge-small"}
    text = (RESULTS.parent / "SIMILARITY_REPORT.md").read_text(encoding="utf-8")
    assert text == report.render(result)
    assert "Nothing in this report measures duplicate-detection accuracy" in text
