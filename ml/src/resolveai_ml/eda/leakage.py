"""Near-duplicate leakage checks for the EDA (P5-T2).

For a candidate train/test split, every test text is compared with its most similar training
text (cosine similarity of TF-IDF character 3–5-grams). Many near-identical pairs mean the test
score measures memorised templates rather than generalisation.
"""

from collections.abc import Sequence

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.model_selection import StratifiedGroupKFold, train_test_split

THRESHOLDS = (0.8, 0.9, 0.95)


def _vectoriser() -> TfidfVectorizer:
    return TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True, min_df=2)


def max_similarity(train: Sequence[str], test: Sequence[str], chunk: int = 2000) -> np.ndarray:
    """For each test text, the highest cosine similarity to any training text."""
    vectoriser = _vectoriser().fit(list(train) + list(test))
    train_matrix = vectoriser.transform(train)
    test_matrix = vectoriser.transform(test)
    best = np.zeros(len(test))
    for start in range(0, len(test), chunk):
        block = test_matrix[start : start + chunk] @ train_matrix.T
        best[start : start + chunk] = block.max(axis=1).toarray().ravel()
    return best


def similarity_summary(best: np.ndarray) -> dict[str, float]:
    return {
        "test_rows": len(best),
        "median": round(float(np.median(best)), 3),
        **{f"share_at_least_{t}": round(float(np.mean(best >= t)), 3) for t in THRESHOLDS},
    }


def random_split(labels: Sequence[str], test_size: float, seed: int) -> tuple[list[int], list[int]]:
    indices = list(range(len(labels)))
    train, test = train_test_split(indices, test_size=test_size, stratify=labels, random_state=seed)
    return sorted(train), sorted(test)


def grouped_split(
    labels: Sequence[str], groups: Sequence[str], folds: int, seed: int
) -> tuple[list[int], list[int]]:
    """One fold of a stratified group k-fold: no group is in both train and test."""
    splitter = StratifiedGroupKFold(n_splits=folds, shuffle=True, random_state=seed)
    train, test = next(splitter.split(np.zeros(len(labels)), labels, groups))
    return sorted(train.tolist()), sorted(test.tolist())
