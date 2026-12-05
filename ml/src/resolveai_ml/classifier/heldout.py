"""Held-out evaluation of the trained classifiers (P5-T5 PR 2).

``python -m resolveai_ml.classifier evaluate`` loads the two artifacts recorded in the committed
``reports/classifier/stats.json`` (sha256 checked), never refits or tunes them, and scores each
once on:

- **D7 ABCD dev + test**: never trained, tuned or selected on. Labels are the scenario the
  dataset's authors gave each conversation, mapped by ``TRAINING_D7`` (fixed before training).
  Also reported: the subset the provisional ``D7_SUBFLOWS`` maps (the open subflows were decided
  by labelling-guide rules), and the rows that are not near-duplicates (similarity < 0.9) of any
  training row.
- **D6 BANKING77 test, mapped subset**: human intent labels mapped by ``BANKING77_EVAL``
  (committed before any model run on D6). Out of domain: banking, five categories.

No model output, rule output or AI-generated label is ever used as a label here. Writes
``reports/classifier/heldout.json``; EVAL_REPORT.md and MODEL_CARD.md are re-rendered from the
committed stats.json plus these results.
"""

import csv
import json
from pathlib import Path
from typing import Any

import numpy as np

from ..data.sources import RAW_DIR
from ..data.verify import verify_all
from ..eda import leakage
from ..eda.report import load_d7
from ..labels import BANKING77_EVAL, D7_SUBFLOWS
from ..preprocess.build import NEAR, d7_rows
from ..preprocess.text import has_words, prepare
from . import artifact, metrics
from .cv import CLASSES
from .data import Row, load_rows
from .train import REPORT_DIR, _proba

THRESHOLD = 0.60  # the review threshold, unchanged
BOOTSTRAP = 1000
REGIMES = ("R2", "R1")


def abcd_rows(data: dict[str, list[dict[str, Any]]]) -> tuple[list[Row], dict[str, int]]:
    """Mapped, non-empty dev + test tickets, with the counts of what was left out."""
    rows: list[Row] = []
    counts = {"conversations": 0, "empty": 0, "unmapped": 0}
    for split in ("dev", "test"):
        for row in d7_rows(data[split]):
            counts["conversations"] += 1
            if not has_words(row["text"]):
                counts["empty"] += 1
            elif row["label"] is None:
                counts["unmapped"] += 1
            else:
                row["split"] = split
                row["provisional"] = D7_SUBFLOWS[row["source_label"]] is not None
                rows.append(row)
    return rows, counts


def banking_rows(path: Path) -> tuple[list[Row], dict[str, int]]:
    """Rows whose intent BANKING77_EVAL maps; the rest are counted, not scored."""
    rows: list[Row] = []
    counts = {"rows": 0, "excluded_intent": 0, "empty": 0}
    with path.open(encoding="utf-8", newline="") as handle:
        for index, record in enumerate(csv.DictReader(handle)):
            counts["rows"] += 1
            label = BANKING77_EVAL[record["category"]]
            text = prepare(record["text"])
            if label is None:
                counts["excluded_intent"] += 1
            elif not has_words(text):
                counts["empty"] += 1
            else:
                rows.append(
                    {
                        "id": f"b77-{index:04d}",
                        "source": "d6",
                        "source_label": record["category"],
                        "label": label,
                        "text": text,
                    }
                )
    return rows, counts


def score(labels: list[str], proba: np.ndarray) -> dict[str, Any]:
    pred = [CLASSES[i] for i in proba.argmax(axis=1)]
    confidence = proba.max(axis=1)
    result = metrics.evaluate(labels, pred)
    result["macro_f1_ci95"] = metrics.bootstrap_macro_f1(labels, pred, n=BOOTSTRAP)
    result["coverage"] = metrics.coverage(labels, pred, confidence)
    result["reliability"] = metrics.reliability(labels, pred, confidence)
    return result


def evaluate_sets(
    models: dict[str, Any], sets: dict[str, list[Row]], train_texts: list[str]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Per regime and set: scores on all rows and on named subsets; plus near-duplicate data."""
    subsets: dict[str, dict[str, np.ndarray]] = {}
    similarity: dict[str, Any] = {}
    for name, rows in sets.items():
        best = leakage.max_similarity(train_texts, [row["text"] for row in rows])
        similarity[name] = leakage.similarity_summary(best)
        masks = {"all": np.ones(len(rows), dtype=bool), "not_near_duplicate": best < NEAR}
        if rows and "provisional" in rows[0]:
            masks["provisional_map"] = np.array([row["provisional"] for row in rows])
        subsets[name] = masks
    results: dict[str, Any] = {}
    for regime, model in models.items():
        results[regime] = {}
        for name, rows in sets.items():
            proba = _proba(model, np.array([row["text"] for row in rows], dtype=object))
            labels = [row["label"] for row in rows]
            results[regime][name] = {
                subset: score([y for y, k in zip(labels, mask, strict=True) if k], proba[mask])
                for subset, mask in subsets[name].items()
            }
    return results, similarity


def load_models(stats: dict[str, Any], artifacts_dir: Path) -> dict[str, Any]:
    """The artifacts the committed report describes, refused if their bytes differ."""
    models = {}
    for regime in REGIMES:
        entry = stats["artifacts"][regime]
        model, metadata = artifact.load(artifacts_dir / entry["version"])
        if metadata["artifact"]["sha256"] != entry["sha256"]:
            raise artifact.ArtifactError(
                f"{entry['version']}: not the artifact in stats.json; retrain or restore it"
            )
        models[regime] = model
    return models


def run(
    stats: dict[str, Any],
    data: dict[str, list[dict[str, Any]]],
    banking_path: Path,
    train_texts: list[str],
    artifacts_dir: Path = artifact.ARTIFACTS_DIR,
) -> dict[str, Any]:
    abcd, abcd_counts = abcd_rows(data)
    banking, banking_counts = banking_rows(banking_path)
    models = load_models(stats, artifacts_dir)
    results, similarity = evaluate_sets(models, {"abcd": abcd, "banking77": banking}, train_texts)
    return {
        "task": "P5-T5 PR 2",
        "artifacts": {r: dict(stats["artifacts"][r]) for r in REGIMES},
        "threshold": THRESHOLD,
        "near_duplicate_at": NEAR,
        "bootstrap": BOOTSTRAP,
        "data": {
            "abcd": {
                **abcd_counts,
                "rows": len(abcd),
                "provisional_map_rows": sum(row["provisional"] for row in abcd),
                "by_split": {s: sum(row["split"] == s for row in abcd) for s in ("dev", "test")},
                "labels": "dataset scenario (flow, subflow) via TRAINING_D7",
            },
            "banking77": {
                **banking_counts,
                "scored": len(banking),
                "intents_mapped": sum(v is not None for v in BANKING77_EVAL.values()),
                "labels": "human intent annotations via BANKING77_EVAL",
            },
        },
        "similarity_to_training": similarity,
        "results": results,
    }


def main(out: Path = REPORT_DIR, raw_dir: Path = RAW_DIR) -> int:
    from .report import write

    problems = verify_all(raw_dir=raw_dir)
    if problems:
        print("raw data does not match the manifest:\n" + "\n".join(problems))
        return 1
    stats = json.loads((out / "stats.json").read_text(encoding="utf-8"))
    rows, _ = load_rows()
    heldout = run(stats, load_d7(raw_dir), raw_dir / "D6" / "test.csv", [r["text"] for r in rows])
    (out / "heldout.json").write_text(
        json.dumps(heldout, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    write(stats, out, heldout)
    r2 = heldout["results"]["R2"]
    print(
        f"R2 macro-F1: ABCD dev+test {r2['abcd']['all']['macro_f1']:.3f}, "
        f"BANKING77 {r2['banking77']['all']['macro_f1']:.3f}; wrote {out}"
    )
    return 0
