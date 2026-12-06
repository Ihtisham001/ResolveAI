"""Pair and retrieval metrics for similar-ticket evaluation (P6-T2). numpy only.

Pairs are every unordered pair of tickets in a corpus (no sampling, so no seed and the natural
prevalence of relevant pairs). Confidence intervals resample **tickets**, not pairs, because the
pairs of one ticket are not independent: a resample gives each ticket a count c, and pair (i, j)
the weight c_i * c_j.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

TARGET_PRECISION = 0.85  # AI_ML_STRATEGY §3.4, fixed before any run
K = 5
MRR_DEPTH = 10


@dataclass(frozen=True)
class Pairs:
    """Upper-triangle pairs of a similarity matrix, sorted by score, highest first."""

    i: np.ndarray
    j: np.ndarray
    score: np.ndarray
    relevant: np.ndarray
    hard: np.ndarray  # same group, different label: the hard negatives (and all positives)
    n: int

    @classmethod
    def build(cls, sim: np.ndarray, labels: Sequence[str], groups: Sequence[str]) -> "Pairs":
        n = len(labels)
        lab = np.unique(np.asarray(labels), return_inverse=True)[1]
        grp = np.unique(np.asarray(groups), return_inverse=True)[1]
        i, j = np.triu_indices(n, k=1)
        score = sim[i, j].astype(np.float64)
        order = np.argsort(-score, kind="stable")
        i, j, score = i[order], j[order], score[order]
        return cls(i, j, score, lab[i] == lab[j], grp[i] == grp[j], n)

    def weights(self, counts: np.ndarray | None) -> np.ndarray:
        if counts is None:
            return np.ones(len(self.score))
        return (counts[self.i] * counts[self.j]).astype(np.float64)


def _curve(score: np.ndarray, relevant: np.ndarray, w: np.ndarray):
    """Precision and recall at each distinct threshold (score sorted descending)."""
    tp = np.cumsum(w * relevant)
    fp = np.cumsum(w * ~relevant)
    last = np.r_[np.flatnonzero(np.diff(score)), len(score) - 1]
    tp, fp = tp[last], fp[last]
    precision = tp / np.maximum(tp + fp, 1e-300)
    recall = tp / tp[-1] if tp[-1] > 0 else np.zeros_like(tp)
    return precision, recall, score[last]


def average_precision(score: np.ndarray, relevant: np.ndarray, w: np.ndarray) -> float:
    """Step-wise PR-AUC, as sklearn.metrics.average_precision_score (score sorted descending)."""
    precision, recall, _ = _curve(score, relevant, w)
    return float(np.sum(np.diff(np.r_[0.0, recall]) * precision))


def select_threshold(pairs: Pairs, target: float = TARGET_PRECISION) -> dict[str, Any]:
    """Lowest score whose pairs at or above it reach ``target`` precision (most recall).

    The rule is fixed before any run and applied to D7 dev only. When no threshold reaches the
    target, the threshold with the highest F1 is used instead and the result says so.
    """
    w = pairs.weights(None)
    precision, recall, thresholds = _curve(pairs.score, pairs.relevant, w)
    reaches = np.flatnonzero(precision >= target)
    if reaches.size:
        k = reaches[-1]
        return {"threshold": float(thresholds[k]), "rule": f"precision >= {target}", "met": True}
    f1 = 2 * precision * recall / np.maximum(precision + recall, 1e-300)
    k = int(np.argmax(f1))
    return {"threshold": float(thresholds[k]), "rule": "max F1 (target not reached)", "met": False}


def at_threshold(pairs: Pairs, threshold: float, w: np.ndarray) -> dict[str, float]:
    flagged = pairs.score >= threshold
    tp = float(np.sum(w * (flagged & pairs.relevant)))
    fp = float(np.sum(w * (flagged & ~pairs.relevant)))
    pos = float(np.sum(w * pairs.relevant))
    precision = tp / (tp + fp) if tp + fp else float("nan")
    recall = tp / pos if pos else float("nan")
    return {"precision": precision, "recall": recall, "flagged_pairs": tp + fp}


def pair_metrics(pairs: Pairs, w: np.ndarray, threshold: float) -> dict[str, float]:
    """PR-AUC over all pairs; ``pr_auc_hard`` over positives and same-group negatives only
    (NaN when the corpus has a single group, as BANKING77 does)."""
    hard = pairs.hard
    return {
        "pr_auc": average_precision(pairs.score, pairs.relevant, w),
        "pr_auc_hard": float("nan")
        if hard.all()
        else average_precision(pairs.score[hard], pairs.relevant[hard], w[hard]),
        **at_threshold(pairs, threshold, w),
    }


def retrieval(sim: np.ndarray, labels: Sequence[str], threshold: float) -> dict[str, np.ndarray]:
    """Per-query results of ranking every other ticket in the corpus by similarity.

    ``hit1``/``hit5``: a same-intent ticket is ranked 1st / in the top 5. ``p5``: share of the
    top 5 with the same intent. ``rr``: reciprocal rank of the first same-intent ticket within
    the top ``MRR_DEPTH`` (0 beyond). ``suggested``/``suggestion_ok``: the top neighbour scores at
    or above the threshold (what a "possible duplicate" suggestion would show), and has the same
    intent.
    """
    lab = np.unique(np.asarray(labels), return_inverse=True)[1]
    s = sim.astype(np.float64).copy()
    np.fill_diagonal(s, -np.inf)
    top = np.argsort(-s, axis=1, kind="stable")[:, :MRR_DEPTH]
    same = lab[top] == lab[:, None]
    first = np.where(same.any(axis=1), same.argmax(axis=1) + 1, 0)
    top_score = s[np.arange(len(lab)), top[:, 0]]
    suggested = top_score >= threshold
    return {
        "hit1": same[:, 0].astype(np.float64),
        "hit5": same[:, :K].any(axis=1).astype(np.float64),
        "p5": same[:, :K].mean(axis=1),
        "rr": np.where(first > 0, 1.0 / np.maximum(first, 1), 0.0),
        "suggested": suggested.astype(np.float64),
        "suggestion_ok": (suggested & same[:, 0]).astype(np.float64),
        "has_relevant": np.bincount(lab)[lab] > 1,
    }


def retrieval_summary(
    per_query: dict[str, np.ndarray], counts: np.ndarray | None = None
) -> dict[str, float]:
    """Ranking metrics over queries that have at least one same-intent ticket in the corpus;
    suggestion metrics over all queries (a suggestion for a one-off ticket is a wrong one)."""
    w = np.ones(len(per_query["hit1"])) if counts is None else counts.astype(np.float64)
    q = w * per_query["has_relevant"]
    mean = {k: float(np.sum(q * per_query[k]) / np.sum(q)) for k in ("hit1", "hit5", "p5", "rr")}
    suggested = float(np.sum(w * per_query["suggested"]))
    mean["suggestion_rate"] = suggested / float(np.sum(w))
    ok = float(np.sum(w * per_query["suggestion_ok"]))
    mean["suggestion_precision"] = ok / suggested if suggested else float("nan")
    return mean


def bootstrap(
    pairs: Pairs,
    per_query: dict[str, np.ndarray],
    threshold: float,
    n: int,
    seed: int,
) -> dict[str, list[float]]:
    """95% percentile intervals over ``n`` resamples of the tickets."""
    rng = np.random.default_rng(seed)
    draws: dict[str, list[float]] = {}
    for _ in range(n):
        counts = rng.multinomial(pairs.n, np.full(pairs.n, 1.0 / pairs.n))
        values = {
            **pair_metrics(pairs, pairs.weights(counts), threshold),
            **retrieval_summary(per_query, counts),
        }
        for key, value in values.items():
            draws.setdefault(key, []).append(value)
    return {
        key: [float(np.nanpercentile(v, 2.5)), float(np.nanpercentile(v, 97.5))]
        for key, v in draws.items()
        if key != "flagged_pairs" and not np.all(np.isnan(v))
    }
