"""Online predictions: ticket category and sentiment (P5-T7).

Each predictor wraps one checked artifact (``artifacts.load``) and applies ``prepare`` itself,
exactly as training did. A text with no words left after ``prepare`` (only entities or
punctuation) gets no prediction (``None``): the caller records that, nothing is guessed.

Confidence is the model's probability for its top label. ``needs_review`` is set below the review
threshold (0.60 by default, an organisation setting later; FR-3.3). Evaluation of both models,
including how far to trust these probabilities, is in docs/MODEL_EVALUATION.md.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from . import artifacts
from .text import has_words, prepare

REVIEW_THRESHOLD = 0.60
TOP_K = 3


@dataclass(frozen=True)
class Scored:
    label: str
    probability: float


@dataclass(frozen=True)
class CategoryPrediction:
    label: str  # category key, e.g. "payment_issues"
    confidence: float
    top_k: tuple[Scored, ...]  # best first; the first entry is ``label``
    needs_review: bool


@dataclass(frozen=True)
class SentimentPrediction:
    label: str  # negative | neutral | positive
    confidence: float
    polarity: float  # P(positive) - P(negative), in [-1, 1]
    probabilities: dict[str, float]


class _Predictor:
    task = ""

    def __init__(self, model: Any, metadata: dict[str, Any]) -> None:
        self.model = model
        self.metadata = metadata
        self.classes: tuple[str, ...] = tuple(str(c) for c in model.classes_)

    @property
    def version(self) -> str:
        return str(self.metadata["version"])

    @classmethod
    def from_spec(cls, spec: artifacts.ModelSpec, models_dir: Path | None = None) -> Any:
        if spec.task != cls.task:
            raise artifacts.ArtifactError(f"{spec.version} is a {spec.task} model, not {cls.task}")
        return cls(*artifacts.load(spec, models_dir or artifacts.default_models_dir()))

    @classmethod
    def from_lock(cls, models_dir: Path | None = None, lock: Path = artifacts.LOCK_PATH) -> Any:
        """The lock's model for this task (tests; the worker loads the registry's active one)."""
        return cls.from_spec(artifacts.spec_for(cls.task, lock), models_dir)

    def _proba(self, texts: Sequence[str]) -> tuple[list[int], np.ndarray]:
        """Indexes of the texts that have words, and their probabilities (columns = classes)."""
        prepared = [prepare(t) for t in texts]
        keep = [i for i, p in enumerate(prepared) if has_words(p)]
        if not keep:
            return keep, np.zeros((0, len(self.classes)))
        rows = np.asarray([prepared[i] for i in keep], dtype=object)
        return keep, np.asarray(self.model.predict_proba(rows), dtype=np.float64)


class Classifier(_Predictor):
    task = "classification"

    def predict_many(
        self, texts: Sequence[str], threshold: float = REVIEW_THRESHOLD
    ) -> list[CategoryPrediction | None]:
        out: list[CategoryPrediction | None] = [None] * len(texts)
        keep, proba = self._proba(texts)
        for i, row in zip(keep, proba, strict=True):
            ranked = sorted(zip(self.classes, row, strict=True), key=lambda c: (-c[1], c[0]))
            top = tuple(Scored(label, float(p)) for label, p in ranked[:TOP_K])
            out[i] = CategoryPrediction(
                label=top[0].label,
                confidence=top[0].probability,
                top_k=top,
                needs_review=top[0].probability < threshold,
            )
        return out

    def predict(self, text: str, threshold: float = REVIEW_THRESHOLD) -> CategoryPrediction | None:
        return self.predict_many([text], threshold)[0]


class Sentiment(_Predictor):
    task = "sentiment"

    def predict_many(self, texts: Sequence[str]) -> list[SentimentPrediction | None]:
        out: list[SentimentPrediction | None] = [None] * len(texts)
        keep, proba = self._proba(texts)
        for i, row in zip(keep, proba, strict=True):
            p = {label: float(v) for label, v in zip(self.classes, row, strict=True)}
            label = self.classes[int(row.argmax())]  # ties: first class, as in training
            out[i] = SentimentPrediction(
                label=label,
                confidence=p[label],
                polarity=p.get("positive", 0.0) - p.get("negative", 0.0),
                probabilities=p,
            )
        return out

    def predict(self, text: str) -> SentimentPrediction | None:
        return self.predict_many([text])[0]
