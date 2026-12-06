"""Run the P6-T2 comparison and write reports/similarity/ (results.json, SIMILARITY_REPORT.md).

    cd ml && uv run --group embedder python -m resolveai_ml.similarity evaluate

Protocol, fixed before the first run:

1. Relevance = same author intent label (ABCD subflow; BANKING77 intent). Weak supervision for
   **intent similarity**, not duplicate relevance.
2. Every unordered pair of tickets within a corpus is scored (no sampling).
3. The threshold for each method is chosen on **D7 dev only** (``metrics.select_threshold``)
   and applied unchanged to D7 test and BANKING77. Nothing is tuned on a test set.
4. The recommended method is the one with the highest **D7 dev** PR-AUC; the shipped embedder
   (MiniLM) is kept unless another method beats it there by more than ``SWITCH_MARGIN``.
5. Test-set intervals: ``BOOTSTRAP`` resamples of tickets, seed ``SEED``.
"""

import json
import platform
from importlib.metadata import version
from pathlib import Path
from typing import Any

import numpy as np

from ..data.sources import ML_ROOT, RAW_DIR
from ..data.verify import verify_all
from ..eda.report import load_d7
from . import corpora, encoders, metrics

REPORT_DIR = ML_ROOT / "reports" / "similarity"
SELECTION = "d7_dev"
TESTS = ("d7_test", "banking77")
SHIPPED = "minilm"
SWITCH_MARGIN = 0.02
BOOTSTRAP = 200
SEED = 42
NEAR = 0.9  # TF-IDF cosine at or above which two tickets are near-identical text (as P5-T4)
PARITY_TEXTS = 64
PARITY_TOLERANCE = 1e-4


def _corpus_info(items: list[corpora.Item], counts: dict[str, int]) -> dict[str, Any]:
    labels = [item["label"] for item in items]
    sizes = np.unique(labels, return_counts=True)[1]
    n = len(items)
    relevant = int(np.sum(sizes * (sizes - 1) // 2))
    return {
        **counts,
        "tickets": n,
        "labels": len(sizes),
        "label_size": {
            "min": int(sizes.min()),
            "median": float(np.median(sizes)),
            "max": int(sizes.max()),
        },
        "pairs": n * (n - 1) // 2,
        "relevant_pairs": relevant,
        "prevalence": relevant / (n * (n - 1) / 2),
    }


def _near_identical(tfidf_sim: np.ndarray, pairs: metrics.Pairs) -> dict[str, Any]:
    near = tfidf_sim[pairs.i, pairs.j] >= NEAR
    return {
        "near_identical_pairs": int(near.sum()),
        "relevant_pairs_near_identical": float(near[pairs.relevant].mean()),
        "near_identical_pairs_relevant": float(pairs.relevant[near].mean()) if near.any() else None,
    }


def run(raw_dir: Path = RAW_DIR, bootstrap: int = BOOTSTRAP, check_parity: bool = True):
    data = load_d7(raw_dir)
    built = {
        "d7_dev": corpora.d7_corpus(data["dev"]),
        "d7_test": corpora.d7_corpus(data["test"]),
        "banking77": corpora.banking_corpus(raw_dir / "D6" / "test.csv"),
    }
    items = {name: rows for name, (rows, _) in built.items()}
    methods: list[Any] = [encoders.Tfidf(corpora.d7_train_texts(data["train"]))]
    methods += [encoders.Onnx(spec) for spec in encoders.specs()]

    if check_parity:
        sample = [item["raw"] for item in items[SELECTION][:PARITY_TEXTS]]
        for method in methods[1:]:
            diff = encoders.parity(method, sample)
            method.info["parity_max_abs_diff"] = diff
            if diff > PARITY_TOLERANCE:
                raise SystemExit(f"{method.name}: ONNX differs from PyTorch by {diff:.2e}")

    sims = {
        m.name: {
            c: m.similarity([r["prepared"] for r in rows], [r["raw"] for r in rows])
            for c, rows in items.items()
        }
        for m in methods
    }

    results: dict[str, Any] = {}
    for m in methods:
        out: dict[str, Any] = {}
        pairs = {
            c: metrics.Pairs.build(
                sims[m.name][c], [r["label"] for r in rows], [r["group"] for r in rows]
            )
            for c, rows in items.items()
        }
        chosen = metrics.select_threshold(pairs[SELECTION])
        for c, rows in items.items():
            per_query = metrics.retrieval(
                sims[m.name][c], [r["label"] for r in rows], chosen["threshold"]
            )
            out[c] = {
                **metrics.pair_metrics(pairs[c], pairs[c].weights(None), chosen["threshold"]),
                **metrics.retrieval_summary(per_query),
                "near_identical": _near_identical(sims["tfidf"][c], pairs[c]),
            }
            if c in TESTS and bootstrap:
                out[c]["ci95"] = metrics.bootstrap(
                    pairs[c], per_query, chosen["threshold"], bootstrap, SEED
                )
        results[m.name] = {"threshold": chosen, "info": m.info, "corpora": out}

    return {
        "task": "P6-T2",
        "relevance": "same dataset-author intent label (ABCD subflow, BANKING77 intent): "
        "weak supervision for intent similarity, not duplicate relevance",
        "protocol": {
            "pairs": "all unordered pairs within a corpus",
            "threshold_selected_on": SELECTION,
            "threshold_rule": (
                f"lowest score with precision >= {metrics.TARGET_PRECISION}, else max F1"
            ),
            "model_selection": (
                f"highest {SELECTION} PR-AUC; keep {SHIPPED} unless beaten by > {SWITCH_MARGIN}"
            ),
            "bootstrap": {"resamples": bootstrap, "unit": "ticket", "seed": SEED},
            "k": metrics.K,
            "mrr_depth": metrics.MRR_DEPTH,
            "near_identical_at": NEAR,
        },
        "corpora": {name: _corpus_info(rows, counts) for name, (rows, counts) in built.items()},
        "recommendation": recommend(results),
        "results": results,
        "environment": {
            "python": platform.python_version(),
            "machine": platform.machine(),
            "packages": {
                p: version(p) for p in ("numpy", "scikit-learn", "onnxruntime", "tokenizers")
            },
            "onnx_threads": encoders.THREADS,
        },
    }


def recommend(results: dict[str, Any]) -> dict[str, Any]:
    dev = {name: r["corpora"][SELECTION]["pr_auc"] for name, r in results.items()}
    best = max(dev, key=lambda name: dev[name])
    chosen = best if dev[best] - dev[SHIPPED] > SWITCH_MARGIN else SHIPPED
    return {
        "method": chosen,
        "threshold": results[chosen]["threshold"]["threshold"],
        "dev_pr_auc": dev,
        "switch": chosen != SHIPPED,
    }


def _clean(value: Any) -> Any:
    """NaN (a metric with no defined value) becomes null, so results.json is strict JSON."""
    if isinstance(value, float) and value != value:
        return None
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    return value


def main(out: Path = REPORT_DIR, raw_dir: Path = RAW_DIR) -> int:
    from .report import write

    problems = verify_all(raw_dir=raw_dir)
    if problems:
        print("raw data does not match the manifest:\n" + "\n".join(problems))
        return 1
    result = _clean(run(raw_dir))
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(
        json.dumps(result, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8"
    )
    write(result, out)
    rec = result["recommendation"]
    print(
        f"recommended {rec['method']} at {rec['threshold']:.3f}; "
        f"dev PR-AUC {rec['dev_pr_auc']}; wrote {out}"
    )
    return 0
