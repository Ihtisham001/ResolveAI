"""Descriptive statistics for the EDA (P5-T2). Pure functions over (text, label) records."""

import statistics
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence

from .text import PLACEHOLDER, normalise, words


def summary(values: Sequence[int]) -> dict[str, float]:
    """Min, quartiles, 95th percentile, max and mean (nearest-rank percentiles)."""
    if not values:
        return {}
    ordered = sorted(values)

    def rank(p: float) -> int:
        return ordered[min(len(ordered) - 1, max(0, round(p * len(ordered)) - 1))]

    return {
        "n": len(ordered),
        "min": ordered[0],
        "p25": rank(0.25),
        "median": rank(0.5),
        "p75": rank(0.75),
        "p95": rank(0.95),
        "max": ordered[-1],
        "mean": round(statistics.fmean(ordered), 1),
    }


def lengths_by_label(records: Iterable[tuple[str, str]]) -> dict[str, dict[str, dict[str, float]]]:
    """Word and character length summaries per label, plus an "_all" row."""
    by_label: dict[str, tuple[list[int], list[int]]] = defaultdict(lambda: ([], []))
    for text, label in records:
        for key in (label, "_all"):
            by_label[key][0].append(len(words(text)))
            by_label[key][1].append(len(text))
    return {
        label: {"words": summary(w), "chars": summary(c)}
        for label, (w, c) in sorted(by_label.items())
    }


def duplicates(records: Sequence[tuple[str, str]]) -> dict[str, int]:
    """Exact and normalised duplicates, and normalised texts carrying more than one label."""
    exact = Counter(text for text, _ in records)
    labels: dict[str, set[str]] = defaultdict(set)
    counts: Counter[str] = Counter()
    for text, label in records:
        key = normalise(text)
        labels[key].add(label)
        counts[key] += 1
    conflicting = [key for key, found in labels.items() if len(found) > 1]
    return {
        "rows": len(records),
        "exact_duplicate_rows": sum(n - 1 for n in exact.values() if n > 1),
        "normalised_duplicate_rows": sum(n - 1 for n in counts.values() if n > 1),
        "distinct_normalised_texts": len(counts),
        "conflicting_texts": len(conflicting),
        "conflicting_rows": sum(counts[key] for key in conflicting),
    }


def placeholders(records: Sequence[tuple[str, str]], dominance: float = 0.9) -> dict[str, object]:
    """How often ``{{…}}`` placeholders appear per label, and which ones give a label away.

    A placeholder is "label-revealing" when at least ``dominance`` of the rows containing it
    (and at least 20 rows) carry one label: a model could learn it instead of the language.
    """
    rows_with: Counter[str] = Counter()
    totals: Counter[str] = Counter()
    by_placeholder: dict[str, Counter[str]] = defaultdict(Counter)
    for text, label in records:
        totals[label] += 1
        found = set(PLACEHOLDER.findall(text))
        if found:
            rows_with[label] += 1
        for placeholder in found:
            by_placeholder[placeholder][label] += 1
    revealing = {}
    for placeholder, counter in sorted(by_placeholder.items()):
        n = sum(counter.values())
        label, top = counter.most_common(1)[0]
        if n >= 20 and top / n >= dominance:
            revealing[placeholder] = {"label": label, "rows": n, "share": round(top / n, 3)}
    return {
        "share_with_placeholder": {
            label: round(rows_with[label] / totals[label], 3) for label in sorted(totals)
        },
        "distinct_placeholders": len(by_placeholder),
        "label_revealing": revealing,
    }
