"""Grouped cross-validation, tuning and out-of-fold predictions.

Folds: StratifiedGroupKFold over the regime's training rows, stratified on ``source:label`` (so
every fold has D1 and D7 rows of each class) with the P5-T4 near-duplicate groups, so no group
is on both sides of a fold. In a grid, each fold's vectoriser is fitted once per ``min_df`` and
shared by the classifier settings that use it: identical to refitting it per point, but faster.
"""

import warnings
from collections.abc import Sequence
from typing import Any

import numpy as np
from joblib import Parallel, delayed
from sklearn.exceptions import ConvergenceWarning
from sklearn.model_selection import StratifiedGroupKFold

from ..labels import CATEGORIES
from .configs import FOLDS, SEED, Config
from .data import Row
from .metrics import macro_f1
from .models import classifier, fit, fit_kwargs, min_df, vectorizer

Fold = tuple[np.ndarray, np.ndarray]
CLASSES = sorted(CATEGORIES)  # sklearn's classes_ order; probability columns use it


def folds(rows: Sequence[Row], n: int = FOLDS, seed: int = SEED) -> list[Fold]:
    keys = [f"{r['source']}:{r['label']}" for r in rows]
    groups = [r["group"] for r in rows]
    splitter = StratifiedGroupKFold(n_splits=n, shuffle=True, random_state=seed)
    result = list(splitter.split(np.zeros(len(rows)), keys, groups))
    for train, val in result:
        if {groups[i] for i in train} & {groups[i] for i in val}:
            raise AssertionError("a near-duplicate group is on both sides of a fold")
    return result


def _fold(
    config: Config,
    points: list[dict[str, Any]],
    texts: np.ndarray,
    labels: np.ndarray,
    split: Fold,
) -> tuple[list[np.ndarray], list[np.ndarray | None], int]:
    train, val = split
    preds: list[np.ndarray] = [np.empty(0)] * len(points)
    probas: list[np.ndarray | None] = [None] * len(points)
    not_converged = 0
    for value in sorted({min_df(p) for p in points}):
        vec = vectorizer(config.features, value)
        x_train = vec.fit_transform(texts[train])
        x_val = vec.transform(texts[val])
        for i, params in enumerate(points):
            if min_df(params) != value:
                continue
            clf = classifier(config.classifier, params)
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always", ConvergenceWarning)
                clf.fit(x_train, labels[train], **fit_kwargs(config, labels[train], prefix=""))
            not_converged += sum(issubclass(w.category, ConvergenceWarning) for w in caught)
            preds[i] = clf.predict(x_val)
            if hasattr(clf, "predict_proba") and config.classifier != "dummy":
                proba = np.zeros((len(val), len(CLASSES)), dtype=np.float64)
                cols = [CLASSES.index(c) for c in clf.classes_]
                proba[:, cols] = clf.predict_proba(x_val)
                probas[i] = proba
    return preds, probas, not_converged


def grid_oof(
    config: Config,
    rows: Sequence[Row],
    splits: list[Fold],
    points: list[dict[str, Any]] | None = None,
    n_jobs: int = FOLDS,
) -> dict[str, Any]:
    """Out-of-fold predictions for each grid point (default: the config's whole grid)."""
    points = list(config.points()) if points is None else points
    points = points or [{}]
    texts = np.asarray([r["text"] for r in rows], dtype=object)
    labels = np.asarray([r["label"] for r in rows])
    results = Parallel(n_jobs=n_jobs)(
        delayed(_fold)(config, points, texts, labels, split) for split in splits
    )
    oof_pred = [np.empty(len(rows), dtype=object) for _ in points]
    oof_proba: list[np.ndarray | None] = [None] * len(points)
    for (_, val), (preds, probas, _) in zip(splits, results, strict=True):
        for i in range(len(points)):
            oof_pred[i][val] = preds[i]
            if probas[i] is not None:
                if oof_proba[i] is None:
                    oof_proba[i] = np.zeros((len(rows), len(CLASSES)))
                oof_proba[i][val] = probas[i]
    scores = [macro_f1(labels, pred) for pred in oof_pred]
    best = max(range(len(points)), key=lambda i: (scores[i], -i))  # ties: earlier point
    return {
        "points": [{"params": p, "macro_f1": s} for p, s in zip(points, scores, strict=True)],
        "best_index": best,
        "params": points[best],
        "pred": oof_pred[best],
        "proba": oof_proba[best],
        "not_converged": sum(r[2] for r in results),
    }


def _calibrated_fold(
    config: Config, params: dict[str, Any], rows: Sequence[Row], split: Fold
) -> np.ndarray:
    train, val = split
    inner = [rows[i] for i in train]
    texts, labels = [r["text"] for r in inner], [r["label"] for r in inner]
    model = fit(config, params, texts, labels, folds(inner))
    proba = np.zeros((len(val), len(CLASSES)))
    cols = [CLASSES.index(c) for c in model.classes_]
    proba[:, cols] = model.predict_proba(np.asarray([rows[i]["text"] for i in val], dtype=object))
    return proba


def calibrated_oof(
    config: Config, params: dict[str, Any], rows: Sequence[Row], splits: list[Fold]
) -> np.ndarray:
    """Out-of-fold probabilities of a calibrated model: calibration folds are grouped splits of
    each outer fold's training part only, so the outer validation rows stay unseen."""
    parts = Parallel(n_jobs=len(splits))(
        delayed(_calibrated_fold)(config, params, rows, split) for split in splits
    )
    proba = np.zeros((len(rows), len(CLASSES)))
    for (_, val), part in zip(splits, parts, strict=True):
        proba[val] = part
    return proba
