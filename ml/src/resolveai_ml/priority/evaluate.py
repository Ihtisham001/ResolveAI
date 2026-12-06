"""Evaluate the shipped priority rules on D9 (P6-T4). Writes reports/priority/.

    cd ml && uv run python -m resolveai_ml.priority evaluate

Protocol, fixed before the first run (owner's decisions, 2026-12-07):

1. The scorer is ``backend/ml_runtime/priority.py`` loaded from that file (``load_scorer``), the
   rules version it declares, **untuned**. Its category and sentiment inputs come from the shipped
   classifier and sentiment artifacts (the versions in ``backend/ml_runtime/models.lock.json``),
   applied as the backend applies them (``prepare`` + ``has_words``).
2. Labels: D9 operational priority via ``labels.D9_PRIORITY``. Weak labels: agreement, not accuracy.
3. Metrics per half and overall: exact agreement, quadratically weighted kappa (ordinal),
   agreement within one level, macro-F1 over the four levels, Spearman correlation of the score
   with the label's rank, the confusion matrix; 95% bootstrap intervals (``BOOTSTRAP`` resamples of
   tickets, seed ``SEED``). Baseline: every ticket Medium (ResolveAI's default priority).
4. Signal coverage: how often each reason fires, and the share of tickets with a note.
"""

import importlib.util
import json
import sys
from collections import Counter
from pathlib import Path
from types import ModuleType
from typing import Any

import numpy as np
from scipy.stats import spearmanr

from ..classifier import artifact
from ..data.sources import ML_ROOT, RAW_DIR
from ..data.verify import verify_all
from ..preprocess.text import has_words, prepare
from . import data

REPO = ML_ROOT.parent
SCORER = REPO / "backend" / "ml_runtime" / "priority.py"
LOCK = REPO / "backend" / "ml_runtime" / "models.lock.json"
ARTIFACTS = ML_ROOT / "artifacts"
REPORT_DIR = ML_ROOT / "reports" / "priority"
LEVELS = ("low", "medium", "high", "critical")
BOOTSTRAP = 1000
SEED = 42


def load_scorer(path: Path = SCORER) -> ModuleType:
    """The backend's scorer module, loaded from its file (it uses only the standard library)."""
    spec = importlib.util.spec_from_file_location("resolveai_priority_scorer", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses resolve their module by name
    spec.loader.exec_module(module)
    return module


def shipped_versions(lock: Path = LOCK) -> dict[str, str]:
    models = json.loads(lock.read_text(encoding="utf-8"))["models"]
    return {m["task"]: m["version"] for m in models if m["task"] in ("classification", "sentiment")}


def _predict(model: Any, texts: list[str]) -> list[dict[str, float] | None]:
    prepared = [prepare(t) for t in texts]
    keep = [i for i, p in enumerate(prepared) if has_words(p)]
    out: list[dict[str, float] | None] = [None] * len(texts)
    if keep:
        proba = model.predict_proba(np.asarray([prepared[i] for i in keep], dtype=object))
        for i, row in zip(keep, proba, strict=True):
            out[i] = {str(c): float(p) for c, p in zip(model.classes_, row, strict=True)}
    return out


def signals_for(
    scorer: ModuleType, tickets: list[data.Ticket], models: dict[str, Any]
) -> list[Any]:
    texts = [t["text"] for t in tickets]
    categories = _predict(models["classification"], texts)
    sentiments = _predict(models["sentiment"], texts)
    out = []
    for ticket, category, sentiment in zip(tickets, categories, sentiments, strict=True):
        label = max(category, key=lambda c: category[c]) if category else None
        mood = max(sentiment, key=lambda c: sentiment[c]) if sentiment else None
        polarity = (
            (sentiment.get("positive", 0.0) - sentiment.get("negative", 0.0)) if sentiment else None
        )
        out.append(
            scorer.Signals(
                text=ticket["text"],
                category=label,
                sentiment=mood,
                polarity=polarity,
                repeat_contacts_7d=ticket["repeat_contacts_7d"],
                duplicate_cluster_24h=None,
            )
        )
    return out


# ---------------------------------------------------------------------------------- metrics


def _ranks(labels: list[str]) -> np.ndarray:
    return np.asarray([LEVELS.index(label) for label in labels])


def confusion(truth: list[str], predicted: list[str]) -> list[list[int]]:
    matrix = np.zeros((4, 4), dtype=int)
    for t, p in zip(_ranks(truth), _ranks(predicted), strict=True):
        matrix[t, p] += 1
    return matrix.tolist()


def quadratic_kappa(truth: np.ndarray, predicted: np.ndarray) -> float:
    k = len(LEVELS)
    observed = np.zeros((k, k))
    np.add.at(observed, (truth, predicted), 1)
    expected = np.outer(np.bincount(truth, minlength=k), np.bincount(predicted, minlength=k))
    expected = expected / max(len(truth), 1)
    weights = (np.subtract.outer(np.arange(k), np.arange(k)) ** 2) / (k - 1) ** 2
    denominator = float((weights * expected).sum())
    return 1.0 - float((weights * observed).sum()) / denominator if denominator else float("nan")


def macro_f1(truth: np.ndarray, predicted: np.ndarray) -> float:
    scores = []
    for level in range(len(LEVELS)):
        if not (truth == level).any():
            continue  # macro over the levels present in the labels
        tp = int(((truth == level) & (predicted == level)).sum())
        fp = int(((truth != level) & (predicted == level)).sum())
        fn = int(((truth == level) & (predicted != level)).sum())
        scores.append(2 * tp / (2 * tp + fp + fn) if tp else 0.0)
    return float(np.mean(scores))


def _point(truth: np.ndarray, predicted: np.ndarray) -> dict[str, float]:
    return {
        "agreement": float((truth == predicted).mean()),
        "within_one": float((np.abs(truth - predicted) <= 1).mean()),
        "quadratic_kappa": quadratic_kappa(truth, predicted),
        "macro_f1": macro_f1(truth, predicted),
    }


def score_metrics(
    truth: list[str], predicted: list[str], scores: list[int], bootstrap: int = BOOTSTRAP
) -> dict[str, Any]:
    t, p = _ranks(truth), _ranks(predicted)
    result: dict[str, Any] = {
        "tickets": len(truth),
        **_point(t, p),
        "spearman_score": float(spearmanr(scores, t).statistic) if len(set(scores)) > 1 else None,
        "confusion": confusion(truth, predicted),
        "predicted": dict(Counter(predicted)),
    }
    rng = np.random.default_rng(SEED)
    draws: dict[str, list[float]] = {key: [] for key in ("agreement", "quadratic_kappa")}
    for _ in range(bootstrap):
        index = rng.integers(0, len(t), len(t))
        point = _point(t[index], p[index])
        for key in draws:
            draws[key].append(point[key])
    result["ci95"] = {
        key: [float(np.nanpercentile(v, 2.5)), float(np.nanpercentile(v, 97.5))]
        for key, v in draws.items()
        if v
    }
    return result


# ------------------------------------------------------------------------------------- run


def run(raw_dir: Path = RAW_DIR, bootstrap: int = BOOTSTRAP) -> dict[str, Any]:
    scorer = load_scorer()
    tickets, counts = data.load(raw_dir)
    versions = shipped_versions()
    models = {}
    artifact_sha = {}
    for task, version in versions.items():
        model, metadata = artifact.load(ARTIFACTS / version)
        models[task] = model
        artifact_sha[task] = metadata["artifact"]["sha256"]
    results = [scorer.recommend(s) for s in signals_for(scorer, tickets, models)]

    halves: dict[str, list[int]] = {
        "dev": [i for i, t in enumerate(tickets) if t["split"] == "dev"],
        "test": [i for i, t in enumerate(tickets) if t["split"] == "test"],
        "all": list(range(len(tickets))),
    }
    evaluation = {}
    for half, index in halves.items():
        truth = [tickets[i]["label"] for i in index]
        evaluation[half] = {
            "scorer": score_metrics(
                truth,
                [results[i].level for i in index],
                [results[i].score for i in index],
                bootstrap,
            ),
            "always_medium": score_metrics(truth, ["medium"] * len(index), [0] * len(index), 0),
            "labels": dict(Counter(truth)),
        }
    fired = Counter(reason.code for r in results for reason in r.reasons)
    return {
        "task": "P6-T4",
        "labels": (
            "D9 operational priority via labels.D9_PRIORITY: weak labels, agreement not accuracy"
        ),
        "rules_version": scorer.RULES_VERSION,
        "scorer_file": "backend/ml_runtime/priority.py",
        "models": {
            task: {"version": v, "sha256": artifact_sha[task]} for task, v in versions.items()
        },
        "data": {
            **counts,
            "by_split": {h: len(i) for h, i in halves.items() if h != "all"},
            "source_labels": dict(Counter(t["source_label"] for t in tickets)),
        },
        "coverage": {
            "reasons": {code: fired[code] / len(tickets) for code in sorted(fired)},
            "capped_by_sentiment_rule": sum(r.capped_by_sentiment_rule for r in results)
            / len(tickets),
            "repeat_contacts_median": float(np.median([t["repeat_contacts_7d"] for t in tickets])),
        },
        "bootstrap": {"resamples": bootstrap, "unit": "ticket", "seed": SEED},
        "results": evaluation,
    }


def main(out: Path = REPORT_DIR, raw_dir: Path = RAW_DIR) -> int:
    from .report import write

    problems = verify_all(raw_dir=raw_dir)
    if problems:
        print("raw data does not match the manifest:\n" + "\n".join(problems))
        return 1
    result = run(raw_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    write(result, out)
    test = result["results"]["test"]["scorer"]
    print(
        f"test: agreement {test['agreement']:.3f}, quadratic kappa {test['quadratic_kappa']:.3f} "
        f"({test['tickets']} tickets); wrote {out}"
    )
    return 0
