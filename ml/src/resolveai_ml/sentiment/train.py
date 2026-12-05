"""Train, tune and evaluate the sentiment baseline (P5-T6): `sentiment train`.

Protocol (frozen in ``configs.py``): every config is tuned by grouped 5-fold CV on GoEmotions
train; the frozen rule picks the shipped config from out-of-fold macro-F1; then each config is
refitted on all of train with its best parameters and the test split is scored once. Writes the
artifact to ``ml/artifacts/<version>/`` (git-ignored) and ``ml/reports/sentiment/``.
"""

import hashlib
import time
import warnings
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from joblib import Parallel, delayed
from sklearn.exceptions import ConvergenceWarning
from sklearn.model_selection import StratifiedGroupKFold

from ..classifier import artifact
from ..classifier.models import classifier, fit_kwargs, min_df, pipeline, vectorizer
from ..classifier.train import git_state
from ..data.sources import MANIFEST_PATH, ML_ROOT
from ..eda import leakage
from ..labels import SENTIMENTS
from ..preprocess.build import NEAR
from ..preprocess.text import PREPROCESS_VERSION
from . import scoring
from .configs import CONFIGS, FOLDS, SEED, Config, select
from .data import Row, load, to_model_text

REPORT_DIR = ML_ROOT / "reports" / "sentiment"
FIXTURE = ML_ROOT / "tests" / "fixtures" / "sentiment_behaviour.json"
Fold = tuple[np.ndarray, np.ndarray]


def test_ids_sha256(rows: list[Row]) -> str:
    """Identifies the exact scored rows, so the pretrained results can be matched to them."""
    return hashlib.sha256("\n".join(r["id"] for r in rows).encode()).hexdigest()


def folds(rows: list[Row], n: int = FOLDS, seed: int = SEED) -> list[Fold]:
    groups = [r["group"] for r in rows]
    splitter = StratifiedGroupKFold(n_splits=n, shuffle=True, random_state=seed)
    result = list(splitter.split(np.zeros(len(rows)), [r["label"] for r in rows], groups))
    for train, val in result:
        if {groups[i] for i in train} & {groups[i] for i in val}:
            raise AssertionError("identical texts are on both sides of a fold")
    return result


def _fold(config: Config, points: list[dict], texts: np.ndarray, y: np.ndarray, split: Fold):
    train, val = split
    preds: list[np.ndarray] = [np.empty(0)] * len(points)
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
                clf.fit(x_train, y[train], **fit_kwargs(config, y[train], prefix=""))
            not_converged += sum(issubclass(w.category, ConvergenceWarning) for w in caught)
            preds[i] = clf.predict(x_val)
    return preds, not_converged


def grid_oof(config: Config, rows: list[Row], splits: list[Fold], n_jobs: int = FOLDS) -> dict:
    """Out-of-fold macro-F1 of every grid point; the best (ties: earlier) is kept."""
    points = list(config.points()) or [{}]
    texts = np.asarray([r["text"] for r in rows], dtype=object)
    y = np.asarray([r["label"] for r in rows])
    results = Parallel(n_jobs=n_jobs)(
        delayed(_fold)(config, points, texts, y, split) for split in splits
    )
    oof = [np.empty(len(rows), dtype=object) for _ in points]
    for (_, val), (preds, _) in zip(splits, results, strict=True):
        for i in range(len(points)):
            oof[i][val] = preds[i]
    scores = [scoring.macro_f1(y, pred) for pred in oof]
    best = max(range(len(points)), key=lambda i: (scores[i], -i))
    return {
        "points": [{"params": p, "macro_f1": s} for p, s in zip(points, scores, strict=True)],
        "params": points[best],
        "oof": scoring.evaluate(y, oof[best]),
        "not_converged": sum(r[1] for r in results),
    }


def fit(config: Config, params: dict, rows: list[Row]) -> Any:
    texts = np.asarray([r["text"] for r in rows], dtype=object)
    y = np.asarray([r["label"] for r in rows])
    return pipeline(config, params).fit(texts, y, **fit_kwargs(config, y))


def proba(model: Any, texts: list[str]) -> np.ndarray:
    """Probabilities in SENTIMENTS order (a model may lack a class)."""
    out = np.zeros((len(texts), len(SENTIMENTS)))
    cols = [SENTIMENTS.index(c) for c in model.classes_]
    out[:, cols] = model.predict_proba(np.asarray(texts, dtype=object))
    return out


def predict(model: Any, texts: list[str]) -> tuple[list[str], np.ndarray]:
    p = proba(model, texts)
    return [SENTIMENTS[i] for i in p.argmax(axis=1)], p


def behaviour(model: Any, cases: list[dict[str, str]]) -> dict[str, Any]:
    pred, _ = predict(model, [to_model_text(c["text"]) for c in cases])
    return {
        "cases": len(cases),
        "correct": sum(p == c["expected"] for p, c in zip(pred, cases, strict=True)),
        "by_expected": {
            s: [p for p, c in zip(pred, cases, strict=True) if c["expected"] == s]
            for s in SENTIMENTS
        },
    }


def top_features(model: Any, n: int = 15) -> dict[str, list[str]]:
    features, clf = model.named_steps["features"], model.named_steps["clf"]
    names = features.get_feature_names_out()
    return {
        str(c): [str(names[j]) for j in np.argsort(-clf.coef_[i])[:n]]
        for i, c in enumerate(clf.classes_)
    }


def run(
    train: list[Row],
    test: list[Row],
    counts: dict[str, Any],
    cases: list[dict[str, str]],
    n_jobs: int = FOLDS,
    folds_n: int = FOLDS,
) -> tuple[dict[str, Any], Any]:
    started = time.perf_counter()
    splits = folds(train, n=folds_n)
    cells = {key: grid_oof(config, train, splits, n_jobs) for key, config in CONFIGS.items()}
    tuned = time.perf_counter()
    selection = select({k: cells[k]["oof"]["macro_f1"] for k in ("S1", "S2", "S3")})
    y_test = [r["label"] for r in test]
    models = {}
    for key, config in CONFIGS.items():  # after selection: the test split is scored once
        models[key] = fit(config, cells[key]["params"], train)
        pred, p = predict(models[key], [r["text"] for r in test])
        cells[key]["test"] = scoring.evaluate(y_test, pred, p if key != "S0" else None)
        cells[key]["test"]["macro_f1_ci95"] = scoring.bootstrap(y_test, pred)
    chosen = models[selection["selected"]]
    best = leakage.max_similarity([r["text"] for r in train], [r["text"] for r in test])
    stats = {
        "task": "P5-T6",
        "code": git_state(),
        "protocol": {"seed": SEED, "folds": folds_n, "groups": "identical prepared text"},
        "data": {
            "source": "D8 GoEmotions (Apache 2.0)",
            "preprocess_version": PREPROCESS_VERSION,
            "counts": counts,
            "train_by_label": {s: sum(r["label"] == s for r in train) for s in SENTIMENTS},
            "test_by_label": {s: sum(r["label"] == s for r in test) for s in SENTIMENTS},
            "test_ids_sha256": test_ids_sha256(test),
            "test_similarity_to_train": leakage.similarity_summary(best),
            "near_duplicate_at": NEAR,
        },
        "configs": {k: {"name": c.name, "grid": c.grid} for k, c in CONFIGS.items()},
        "cells": cells,
        "selection": selection,
        "diagnostics": {
            "behaviour": behaviour(chosen, cases),
            "top_features": top_features(chosen)
            if CONFIGS[selection["selected"]].classifier == "lr"
            else {},
        },
        "timing": {
            "tuning_s": tuned - started,
            "final_fits_and_test_s": time.perf_counter() - tuned,
        },
    }
    return stats, chosen


def save_artifact(model: Any, stats: dict[str, Any], artifacts_dir: Path) -> dict[str, Any]:
    sel = stats["selection"]["selected"]
    day = datetime.now(UTC).strftime("%Y%m%d")
    name = f"sent-tfidf-{CONFIGS[sel].classifier}-{day}-{stats['code']['commit']}"
    metadata = {
        "version": name,
        "task": "P5-T6",
        "role": "sentiment",
        "config": sel,
        "config_name": CONFIGS[sel].name,
        "params": stats["cells"][sel]["params"],
        "classes": list(SENTIMENTS),
        "preprocess_version": PREPROCESS_VERSION,
        "input": "prepare(text), with GoEmotions' [NAME] read as <PII>",
        "training_sources": ["D8 GoEmotions train (Apache 2.0)"],
        "seed": SEED,
        "metrics": {"test": {k: stats["cells"][sel]["test"][k] for k in ("macro_f1", "accuracy")}},
        "behaviour": {k: stats["diagnostics"]["behaviour"][k] for k in ("cases", "correct")},
        "code": stats["code"],
        "environment": artifact.environment(),
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    saved = artifact.save(model, metadata, artifacts_dir / name)
    entry = {"version": name, "bytes": saved["artifact"]["bytes"]}
    entry["sha256"] = saved["artifact"]["sha256"]
    entry["bench"] = artifact.bench_in_subprocess(artifacts_dir / name)
    return entry


def main(out: Path = REPORT_DIR) -> int:
    import json

    from ..data.verify import verify_all
    from .report import write

    problems = [p for p in verify_all() if p.startswith("D8")]
    if problems:
        print("D8 does not match the manifest:\n" + "\n".join(problems))
        return 1
    train, train_counts = load("train")
    test, test_counts = load("test")
    files = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))["datasets"]["D8"]["files"]
    counts = {"train": train_counts, "test": test_counts}
    counts["sha256"] = {f["name"]: f["sha256"] for f in files}
    cases = json.loads(FIXTURE.read_text(encoding="utf-8"))["cases"]
    stats, model = run(train, test, counts, cases)
    stats["artifact"] = save_artifact(model, stats, artifact.ARTIFACTS_DIR)
    saved = out / "pretrained.json"  # kept only if it scored these same test rows
    write(stats, out, json.loads(saved.read_text(encoding="utf-8")) if saved.exists() else None)
    sel = stats["selection"]["selected"]
    print(f"selected {sel}: test macro-F1 {stats['cells'][sel]['test']['macro_f1']:.3f}; {out}")
    return 0
