"""Evaluation metrics for P5-T5.

Macro-F1 averages over the categories **present in the evaluation set's true labels**. A
category the model cannot predict but the set contains (Technical Problems and Product
Complaints for a D1-only model on D7 or gold tickets) therefore counts as F1 = 0. A category
absent from the true labels is left out of the average (its precision is still affected through
the other classes' recall). ``macro_f1_shared`` averages over the six categories D1 also covers.
"""

from collections.abc import Sequence
from typing import Any

import numpy as np

from ..labels import CATEGORIES

D7_ONLY = ("technical_problems", "product_complaints")
SHARED = tuple(c for c in CATEGORIES if c not in D7_ONLY)
_INDEX = {c: i for i, c in enumerate(CATEGORIES)}


def confusion(y_true: Sequence[str], y_pred: Sequence[str]) -> np.ndarray:
    """Rows: true category, columns: predicted, both in CATEGORIES order."""
    n = len(CATEGORIES)
    t = np.fromiter((_INDEX[y] for y in y_true), dtype=np.int64, count=len(y_true))
    p = np.fromiter((_INDEX[y] for y in y_pred), dtype=np.int64, count=len(y_pred))
    return np.bincount(t * n + p, minlength=n * n).reshape(n, n)


def _per_class(matrix: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    tp = np.diag(matrix).astype(float)
    support = matrix.sum(axis=1).astype(float)
    predicted = matrix.sum(axis=0).astype(float)
    precision = np.divide(tp, predicted, out=np.zeros_like(tp), where=predicted > 0)
    recall = np.divide(tp, support, out=np.zeros_like(tp), where=support > 0)
    denom = precision + recall
    f1 = np.divide(2 * precision * recall, denom, out=np.zeros_like(tp), where=denom > 0)
    return precision, recall, f1, support


def _macro(matrix: np.ndarray, among: Sequence[str] = CATEGORIES) -> float:
    _, _, f1, support = _per_class(matrix)
    keep = [_INDEX[c] for c in among if support[_INDEX[c]] > 0]
    return float(f1[keep].mean()) if keep else 0.0


def macro_f1(y_true: Sequence[str], y_pred: Sequence[str]) -> float:
    return _macro(confusion(y_true, y_pred))


def evaluate(y_true: Sequence[str], y_pred: Sequence[str]) -> dict[str, Any]:
    matrix = confusion(y_true, y_pred)
    precision, recall, f1, support = _per_class(matrix)
    present = support > 0
    return {
        "n": len(y_true),
        "accuracy": float(np.trace(matrix) / max(len(y_true), 1)),
        "macro_f1": _macro(matrix),
        "macro_f1_shared": _macro(matrix, SHARED),
        "weighted_f1": float((f1[present] * support[present]).sum() / support.sum()),
        "per_class": {
            c: {
                "precision": float(precision[i]),
                "recall": float(recall[i]),
                "f1": float(f1[i]),
                "support": int(support[i]),
                "predicted": int(matrix[:, i].sum()),
            }
            for i, c in enumerate(CATEGORIES)
        },
        "confusion": matrix.tolist(),
    }


def bootstrap_macro_f1(
    y_true: Sequence[str], y_pred: Sequence[str], n: int = 1000, seed: int = 42
) -> list[float]:
    """95% percentile interval of macro-F1 over ``n`` resamples of the rows."""
    rng = np.random.default_rng(seed)
    size = len(CATEGORIES)
    t = np.fromiter((_INDEX[y] for y in y_true), dtype=np.int64, count=len(y_true))
    p = np.fromiter((_INDEX[y] for y in y_pred), dtype=np.int64, count=len(y_pred))
    cells = t * size + p
    scores = [
        _macro(
            np.bincount(cells[rng.integers(0, len(cells), len(cells))], minlength=size**2).reshape(
                size, size
            )
        )
        for _ in range(n)
    ]
    return [float(np.percentile(scores, 2.5)), float(np.percentile(scores, 97.5))]


def coverage(
    y_true: Sequence[str],
    y_pred: Sequence[str],
    confidence: np.ndarray,
    thresholds: Sequence[float] = (0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9),
) -> list[dict[str, float]]:
    """Share of tickets at or above each confidence threshold, and accuracy on that share."""
    correct = np.asarray(y_true) == np.asarray(y_pred)
    out = []
    for threshold in thresholds:
        kept = confidence >= threshold
        out.append(
            {
                "threshold": threshold,
                "coverage": float(kept.mean()),
                "accuracy": float(correct[kept].mean()) if kept.any() else 0.0,
            }
        )
    return out


def reliability(
    y_true: Sequence[str], y_pred: Sequence[str], confidence: np.ndarray, bins: int = 10
) -> dict[str, Any]:
    """Expected calibration error of the top-class confidence, with equal-width bins."""
    correct = (np.asarray(y_true) == np.asarray(y_pred)).astype(float)
    edges = np.linspace(0.0, 1.0, bins + 1)
    index = np.clip(np.digitize(confidence, edges[1:-1]), 0, bins - 1)
    table, ece = [], 0.0
    for b in range(bins):
        mask = index == b
        if not mask.any():
            continue
        conf, acc = float(confidence[mask].mean()), float(correct[mask].mean())
        ece += mask.mean() * abs(conf - acc)
        table.append(
            {
                "bin": [float(edges[b]), float(edges[b + 1])],
                "n": int(mask.sum()),
                "confidence": conf,
                "accuracy": acc,
            }
        )
    return {"ece": float(ece), "bins": table}
