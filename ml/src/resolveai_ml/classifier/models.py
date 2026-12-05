"""Pipelines for the configs in ``configs.py``: TF-IDF features → linear classifier.

Input is text already passed through ``prepare`` (the runtime must call it first). Every
learned step, the vectoriser included, sits inside the pipeline, so cross-validation refits it
on each fold's training part.
"""

from collections.abc import Sequence
from typing import Any

import numpy as np
from sklearn.calibration import CalibratedClassifierCV
from sklearn.dummy import DummyClassifier
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.naive_bayes import ComplementNB
from sklearn.pipeline import FeatureUnion, Pipeline
from sklearn.svm import LinearSVC
from sklearn.utils.class_weight import compute_sample_weight

from .configs import CALIBRATION, DEFAULT_MIN_DF, SEED, Config


def vectorizer(features: str, min_df: int) -> TfidfVectorizer | FeatureUnion:
    word = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, min_df=min_df, dtype=np.float32)
    if features in ("word", "none"):
        return word
    char = TfidfVectorizer(
        analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True, min_df=min_df, dtype=np.float32
    )
    return FeatureUnion([("word", word), ("char", char)])


def classifier(kind: str, params: dict[str, Any]) -> Any:
    if kind == "dummy":
        return DummyClassifier(strategy="prior")
    if kind == "cnb":
        return ComplementNB(alpha=params["alpha"])
    if kind == "lr":
        return LogisticRegression(
            C=params["C"], class_weight="balanced", max_iter=5000, random_state=SEED
        )
    if kind == "svm":
        return LinearSVC(C=params["C"], class_weight="balanced", random_state=SEED)
    raise ValueError(kind)


def min_df(params: dict[str, Any]) -> int:
    return params.get("min_df", DEFAULT_MIN_DF)


def pipeline(config: Config, params: dict[str, Any]) -> Pipeline:
    return Pipeline(
        [
            ("features", vectorizer(config.features, min_df(params))),
            ("clf", classifier(config.classifier, params)),
        ]
    )


def fit_kwargs(config: Config, labels: Sequence[str], prefix: str = "clf__") -> dict[str, Any]:
    """ComplementNB has no class_weight: the same balancing is passed as sample weights."""
    if config.classifier == "cnb":
        return {f"{prefix}sample_weight": compute_sample_weight("balanced", labels)}
    return {}


def fit(
    config: Config,
    params: dict[str, Any],
    texts: Sequence[str],
    labels: Sequence[str],
    calibration_folds: list[tuple[np.ndarray, np.ndarray]] | None = None,
) -> Any:
    """Fit a config. With ``calibration_folds`` (group-aware splits of exactly these rows), wrap
    it in CalibratedClassifierCV: the calibration data are out-of-fold scores from those splits,
    so no near-duplicate group is scored by a model that saw it, then one model is refitted on
    all rows (``ensemble=False``, so the artifact holds a single pipeline)."""
    x = np.asarray(texts, dtype=object)
    y = np.asarray(labels)
    if calibration_folds is None:
        return pipeline(config, params).fit(x, y, **fit_kwargs(config, y))
    model = CalibratedClassifierCV(
        pipeline(config, params), method=CALIBRATION, cv=calibration_folds, ensemble=False
    )
    return model.fit(x, y)


def linear_parts(model: Any) -> tuple[Any, Any]:
    """(feature step, linear classifier) of a fitted pipeline, calibrated or not."""
    if isinstance(model, CalibratedClassifierCV):
        model = model.calibrated_classifiers_[0].estimator
    return model.named_steps["features"], model.named_steps["clf"]
