"""Sentiment metrics: macro-F1 over the three sentiments, per class, bootstrap interval, ECE."""

from collections.abc import Sequence
from typing import Any

import numpy as np

from ..classifier.metrics import reliability
from ..labels import SENTIMENTS

_INDEX = {s: i for i, s in enumerate(SENTIMENTS)}


def _confusion(y_true: Sequence[str], y_pred: Sequence[str]) -> np.ndarray:
    n = len(SENTIMENTS)
    t = np.fromiter((_INDEX[y] for y in y_true), dtype=np.int64, count=len(y_true))
    p = np.fromiter((_INDEX[y] for y in y_pred), dtype=np.int64, count=len(y_pred))
    return np.bincount(t * n + p, minlength=n * n).reshape(n, n)


def _f1(matrix: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    tp = np.diag(matrix).astype(float)
    predicted, support = matrix.sum(axis=0), matrix.sum(axis=1)
    precision = np.divide(tp, predicted, out=np.zeros_like(tp), where=predicted > 0)
    recall = np.divide(tp, support, out=np.zeros_like(tp), where=support > 0)
    denom = precision + recall
    f1 = np.divide(2 * precision * recall, denom, out=np.zeros_like(tp), where=denom > 0)
    return precision, recall, f1


def macro_f1(y_true: Sequence[str], y_pred: Sequence[str]) -> float:
    return float(_f1(_confusion(y_true, y_pred))[2].mean())


def bootstrap(y_true: Sequence[str], y_pred: Sequence[str], n: int = 1000, seed: int = 42) -> list:
    """95% percentile interval of macro-F1 over ``n`` resamples of the rows."""
    rng = np.random.default_rng(seed)
    size = len(SENTIMENTS)
    cells = np.fromiter(
        (_INDEX[t] * size + _INDEX[p] for t, p in zip(y_true, y_pred, strict=True)),
        dtype=np.int64,
        count=len(y_true),
    )
    scores = [
        float(
            _f1(np.bincount(cells[rng.integers(0, len(cells), len(cells))], minlength=size**2)
                .reshape(size, size))[2].mean()
        )
        for _ in range(n)
    ]  # fmt: skip
    return [float(np.percentile(scores, 2.5)), float(np.percentile(scores, 97.5))]


def evaluate(
    y_true: Sequence[str], y_pred: Sequence[str], proba: np.ndarray | None = None
) -> dict[str, Any]:
    matrix = _confusion(y_true, y_pred)
    precision, recall, f1 = _f1(matrix)
    result: dict[str, Any] = {
        "n": len(y_true),
        "accuracy": float(np.trace(matrix) / max(len(y_true), 1)),
        "macro_f1": float(f1.mean()),
        "per_class": {
            s: {
                "precision": float(precision[i]),
                "recall": float(recall[i]),
                "f1": float(f1[i]),
                "support": int(matrix[i].sum()),
                "predicted": int(matrix[:, i].sum()),
            }
            for i, s in enumerate(SENTIMENTS)
        },
        "confusion": matrix.tolist(),
    }
    if proba is not None:
        result["reliability"] = reliability(y_true, y_pred, proba.max(axis=1))
    return result
