"""P5-T5 training run: grouped CV and tuning, the frozen selection rule, final fits, evaluation.

Usage (from ml/, after ``python -m resolveai_ml.preprocess``):
    uv run python -m resolveai_ml.classifier train

Order (each step only sees what the plan allows):

1. Load and verify train.jsonl (data.py). Split off the D1 held-out rows: sealed until step 5.
2. R2 (D1 train + D7 train): for each config, grouped 5-fold CV over its grid; best point by
   out-of-fold macro-F1.
3. Apply the frozen selection rule (configs.select) to the R2 out-of-fold scores. Recorded
   before anything below runs.
4. R1 (D1 train only): out-of-fold scores with R2's parameters. If the selected config is the
   LinearSVC, its calibrated out-of-fold probabilities (group-aware calibration folds).
5. Final fits on each regime's training rows (D1 held-out excluded, so reported numbers describe
   the exact artifacts); D1 held-out evaluation; R1 models on all D7 rows (domain-shift probe).
6. Diagnostics, artifacts (selected R2 model and its R1 counterpart), deployment measurements,
   report and model card.

Never reads ABCD dev/test or BANKING77; held-out evaluation is `heldout.py` (P5-T5 PR 2).
"""

import subprocess
import time
import warnings
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from joblib import Parallel, delayed
from sklearn.exceptions import ConvergenceWarning

from ..data.sources import ML_ROOT
from ..labels import CATEGORIES
from ..preprocess.text import PREPROCESS_VERSION, prepare
from . import artifact, metrics
from .configs import (
    CONFIGS,
    ELIGIBLE,
    FOLDS,
    LR_MARGIN,
    REGIMES,
    SEED,
    SHIPPING_REGIME,
    select,
)
from .cv import CLASSES, calibrated_oof, folds, grid_oof
from .data import Row, d1_heldout, d7_rows, load_rows, regime_rows
from .models import fit, linear_parts

REPORT_DIR = ML_ROOT / "reports" / "classifier"
TOP_FEATURES = 15


def _texts(rows: list[Row]) -> np.ndarray:
    return np.asarray([r["text"] for r in rows], dtype=object)


def _labels(rows: list[Row]) -> list[str]:
    return [r["label"] for r in rows]


def by_source(rows: list[Row], pred: Any) -> dict[str, Any]:
    """Overall and per-source metrics for predictions aligned with ``rows``."""
    pred = list(pred)
    out = {"all": metrics.evaluate(_labels(rows), pred)}
    for source in sorted({r["source"] for r in rows}):
        idx = [i for i, r in enumerate(rows) if r["source"] == source]
        if len(idx) < len(rows):
            out[source] = metrics.evaluate([rows[i]["label"] for i in idx], [pred[i] for i in idx])
    return out


def _fit_cell(key: str, regime: str, params: dict[str, Any], rows: list[Row], calib: Any) -> Any:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", ConvergenceWarning)  # counted during CV
        return fit(CONFIGS[key], params, _texts(rows), _labels(rows), calib)


def _proba(model: Any, texts: np.ndarray) -> np.ndarray:
    out = np.zeros((len(texts), len(CLASSES)))
    out[:, [CLASSES.index(c) for c in model.classes_]] = model.predict_proba(texts)
    return out


def confidence_diagnostics(labels: list[str], proba: np.ndarray) -> dict[str, Any]:
    pred = [CLASSES[i] for i in proba.argmax(axis=1)]
    conf = proba.max(axis=1)
    return {
        "coverage": metrics.coverage(labels, pred, conf),
        "reliability": metrics.reliability(labels, pred, conf),
    }


def top_features(model: Any, n: int = TOP_FEATURES) -> dict[str, list[str]]:
    features, clf = linear_parts(model)
    names = features.get_feature_names_out()
    return {
        str(c): [str(names[j]) for j in np.argsort(-clf.coef_[i])[:n]]
        for i, c in enumerate(clf.classes_)
    }


def behaviour(model: Any, cases: list[dict[str, str]]) -> dict[str, Any]:
    proba = _proba(model, np.asarray([prepare(c["text"]) for c in cases], dtype=object))
    order = np.argsort(-proba, axis=1)
    results = []
    for case, ranks in zip(cases, order, strict=True):
        top2 = [CLASSES[j] for j in ranks[:2]]
        results.append({"expected": case["expected"], "top1": top2[0], "top2": top2})
    supported = [r for r in results if r["expected"] in set(model.classes_)]
    return {
        "cases": len(results),
        "top1": sum(r["top1"] == r["expected"] for r in results),
        "top2": sum(r["expected"] in r["top2"] for r in results),
        "cases_with_supported_category": len(supported),
        "results": results,
    }


def git_state() -> dict[str, Any]:
    def git(*args: str) -> str:
        return subprocess.run(  # noqa: S603 - fixed arguments
            ["git", *args],  # noqa: S607 - git from PATH, as in development
            cwd=ML_ROOT,
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()

    return {
        "commit": git("rev-parse", "--short", "HEAD"),
        "dirty": bool(git("status", "--porcelain", "--", "src")),
    }


def run(
    rows: list[Row],
    data_sha: str,
    behaviour_cases: list[dict[str, str]],
    n_jobs: int = FOLDS,
    folds_n: int = FOLDS,
    artifacts_dir: Path | None = None,
    measure: bool = True,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Returns (stats, models) where models holds the selected config's R2 and R1 fits."""
    clock: dict[str, float] = {}
    t0 = time.perf_counter()
    train = {regime: regime_rows(rows, regime) for regime in REGIMES}
    held, d7 = d1_heldout(rows), d7_rows(rows)
    held_ids = {r["id"] for r in held}
    if any(r["id"] in held_ids for regime in train.values() for r in regime):
        raise AssertionError("a D1 held-out row reached training")
    splits = {regime: folds(train[regime], n=folds_n) for regime in REGIMES}

    cells: dict[str, dict[str, Any]] = {key: {} for key in CONFIGS}
    tuning: dict[str, Any] = {}
    oof_proba: dict[str, np.ndarray | None] = {}
    for key, config in CONFIGS.items():
        grid = grid_oof(config, train["R2"], splits["R2"], n_jobs=n_jobs)
        tuning[key] = {k: grid[k] for k in ("points", "params", "not_converged")}
        cells[key]["R2"] = {"oof": by_source(train["R2"], grid["pred"])}
        oof_proba[key] = grid["proba"]
    clock["tuning_r2_s"] = time.perf_counter() - t0

    selection = select({k: cells[k]["R2"]["oof"]["all"]["macro_f1"] for k in ELIGIBLE})
    selection["decided_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    selected = selection["selected"]

    t1 = time.perf_counter()
    for key, config in CONFIGS.items():
        grid = grid_oof(config, train["R1"], splits["R1"], [tuning[key]["params"]], n_jobs)
        cells[key]["R1"] = {"oof": by_source(train["R1"], grid["pred"])}
    if selection["calibrated"]:
        sel_oof_proba = calibrated_oof(
            CONFIGS[selected], tuning[selected]["params"], train["R2"], splits["R2"]
        )
    else:
        sel_oof_proba = oof_proba[selected]
    clock["r1_cv_s"] = time.perf_counter() - t1

    t2 = time.perf_counter()
    jobs = [(key, regime) for key in CONFIGS for regime in REGIMES]
    fitted = Parallel(n_jobs=n_jobs)(
        delayed(_fit_cell)(
            key,
            regime,
            tuning[key]["params"],
            train[regime],
            splits[regime] if key == selected and selection["calibrated"] else None,
        )
        for key, regime in jobs
    )
    models = dict(zip(jobs, fitted, strict=True))
    held_x, held_y = _texts(held), _labels(held)
    for (key, regime), model in models.items():
        pred = model.predict(held_x)
        cell = cells[key][regime]
        cell["d1_heldout"] = metrics.evaluate(held_y, pred)
        cell["d1_heldout"]["macro_f1_ci95"] = metrics.bootstrap_macro_f1(held_y, pred, seed=SEED)
        if regime == "R1":
            cell["d7_probe"] = metrics.evaluate(_labels(d7), model.predict(_texts(d7)))
    clock["final_fits_and_eval_s"] = time.perf_counter() - t2

    shipping = models[(selected, SHIPPING_REGIME)]
    again = _fit_cell(
        selected,
        SHIPPING_REGIME,
        tuning[selected]["params"],
        train[SHIPPING_REGIME],
        splits[SHIPPING_REGIME] if selection["calibrated"] else None,
    )
    held_proba = _proba(shipping, held_x)
    reproducible = bool(np.array_equal(held_proba, _proba(again, held_x)))

    diagnostics = {
        "r2_oof": confidence_diagnostics(_labels(train["R2"]), sel_oof_proba),
        "d1_heldout": confidence_diagnostics(held_y, held_proba),
        "top_features": top_features(shipping),
        "behaviour": {
            regime: behaviour(models[(selected, regime)], behaviour_cases) for regime in REGIMES
        },
        "refit_identical_probabilities": reproducible,
    }
    clock["total_s"] = time.perf_counter() - t0

    stats: dict[str, Any] = {
        "task": "P5-T5",
        "data": {
            "train_jsonl_sha256": data_sha,
            "preprocess_version": PREPROCESS_VERSION,
            "rows": {
                "R1_train": len(train["R1"]),
                "R2_train": len(train["R2"]),
                "R2_train_d7": sum(r["source"] == "d7" for r in train["R2"]),
                "d1_heldout": len(held),
                "d7_probe": len(d7),
            },
            "groups_r2": len({r["group"] for r in train["R2"]}),
        },
        "protocol": {
            "seed": SEED,
            "folds": folds_n,
            "lr_margin": LR_MARGIN,
            "shipping_regime": SHIPPING_REGIME,
        },
        "configs": {
            k: {
                "name": c.name,
                "features": c.features,
                "classifier": c.classifier,
                "grid": {g: list(v) for g, v in c.grid.items()},
            }
            for k, c in CONFIGS.items()
        },
        "tuning": tuning,
        "selection": selection,
        "cells": cells,
        "diagnostics": diagnostics,
        "timing": clock,
        "environment": artifact.environment(),
        "code": git_state(),
    }
    out_models = {regime: models[(selected, regime)] for regime in REGIMES}
    if artifacts_dir is not None:
        stats["artifacts"] = save_artifacts(stats, out_models, artifacts_dir, measure)
    return stats, out_models


def version(stats: dict[str, Any], regime: str) -> str:
    kind = CONFIGS[stats["selection"]["selected"]].classifier
    date = stats["selection"]["decided_at"][:10].replace("-", "")
    suffix = "" if regime == SHIPPING_REGIME else f"-{regime.lower()}"
    return f"clf-tfidf-{kind}-{date}-{stats['code']['commit']}{suffix}"


def save_artifacts(
    stats: dict[str, Any], models: dict[str, Any], artifacts_dir: Path, measure: bool
) -> dict[str, Any]:
    selected = stats["selection"]["selected"]
    out = {}
    for regime, model in models.items():
        name = version(stats, regime)
        cell = stats["cells"][selected][regime]
        metadata = artifact.save(
            model,
            {
                "version": name,
                "task": "P5-T5",
                "role": "shipping" if regime == SHIPPING_REGIME else "comparison (not shipped)",
                "config": selected,
                "config_name": CONFIGS[selected].name,
                "params": stats["tuning"][selected]["params"],
                "calibrated": stats["selection"]["calibrated"],
                "regime": regime,
                "training_sources": list(REGIMES[regime]),
                "classes": [str(c) for c in model.classes_],
                "categories": list(CATEGORIES),
                "input": f"text passed through prepare() version {PREPROCESS_VERSION}",
                "preprocess_version": PREPROCESS_VERSION,
                "train_jsonl_sha256": stats["data"]["train_jsonl_sha256"],
                "seed": SEED,
                "selection": stats["selection"],
                "selected_before_gold": True,
                "metrics": {
                    "cv_oof": cell["oof"]["all"]["macro_f1"],
                    "d1_heldout": cell["d1_heldout"]["macro_f1"],
                },
                "behaviour": {
                    k: v
                    for k, v in stats["diagnostics"]["behaviour"][regime].items()
                    if k != "results"
                },
                "environment": stats["environment"],
                "code": stats["code"],
                "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
            },
            artifacts_dir / name,
        )
        entry = {
            "version": name,
            "bytes": metadata["artifact"]["bytes"],
            "sha256": metadata["artifact"]["sha256"],
        }
        if measure and regime == SHIPPING_REGIME:
            entry["bench"] = artifact.bench_in_subprocess(artifacts_dir / name)
        out[regime] = entry
    return out


def main(out: Path = REPORT_DIR) -> int:
    import json

    from .report import write

    rows, sha = load_rows()
    cases = json.loads(
        (artifact.FIXTURES / "classifier_behaviour.json").read_text(encoding="utf-8")
    )["cases"]
    stats, _ = run(rows, sha, cases, artifacts_dir=artifact.ARTIFACTS_DIR)
    saved = out / "heldout.json"  # kept only if it still describes these artifacts
    write(stats, out, json.loads(saved.read_text(encoding="utf-8")) if saved.exists() else None)
    print(f"selected {stats['selection']['selected']}; wrote {out} and {stats['artifacts']}")
    return 0
