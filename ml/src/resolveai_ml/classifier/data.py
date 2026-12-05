"""Training rows for P5-T5: load the P5-T4 output, verify it, and keep its boundaries.

Boundaries (each enforced here, each tested):

- The file must be exactly the one the committed preprocessing report describes (sha256) and
  made by the current ``prepare`` version.
- D7 rows are ABCD **train** rows only, and no row is one of the 600 gold-sample conversations.
  Only the ids in ml/data/gold/sample.csv are read; gold **labels** never are.
- D1 held-out rows (``split == "test"``) are returned separately and never reach CV or tuning.
"""

import hashlib
import json
from pathlib import Path
from typing import Any

from ..data.sources import DATA_DIR, ML_ROOT
from ..gold.paths import SAMPLE_PATH, read_csv
from ..labels import CATEGORIES, TRAINING_D1, TRAINING_D7
from ..preprocess.text import PREPROCESS_VERSION
from .configs import REGIMES

TRAIN_PATH = DATA_DIR / "processed" / "train.jsonl"
PREPROCESS_STATS = ML_ROOT / "reports" / "preprocess" / "stats.json"

Row = dict[str, Any]


class DataError(ValueError):
    """The training data is not what P5-T5 may train on."""


def gold_ids(sample_path: Path = SAMPLE_PATH) -> set[str]:
    """Training-row ids of the gold-sample conversations (ids only; no labels are read)."""
    return {f"d7-{int(row['convo_id']):05d}" for row in read_csv(sample_path)}


def check_rows(rows: list[Row], gold: set[str]) -> None:
    training = {"d1": TRAINING_D1, "d7": TRAINING_D7}
    seen: set[str] = set()
    for row in rows:
        source = row["source"]
        if source not in training:
            raise DataError(f"{row['id']}: unknown source {source!r}")
        if row["id"] in seen:
            raise DataError(f"{row['id']}: duplicate id")
        seen.add(row["id"])
        if row["id"] in gold:
            raise DataError(f"{row['id']}: a gold-set conversation is in the training data")
        if row["label"] not in CATEGORIES:
            raise DataError(f"{row['id']}: unknown category {row['label']!r}")
        if training[source].get(row["source_label"]) != row["label"]:
            raise DataError(f"{row['id']}: label does not follow the approved training map")
        if row["split"] not in ("train", "test") or (source == "d7" and row["split"] != "train"):
            raise DataError(f"{row['id']}: D7 rows must be ABCD train rows (split 'train')")


def load_rows(
    path: Path = TRAIN_PATH,
    stats_path: Path = PREPROCESS_STATS,
    sample_path: Path = SAMPLE_PATH,
) -> tuple[list[Row], str]:
    """All rows of train.jsonl, verified; returns (rows, sha256)."""
    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    if stats["preprocess_version"] != PREPROCESS_VERSION:
        raise DataError("train.jsonl was made by another prepare() version: re-run preprocess")
    data = path.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    if sha != stats["output"]["sha256"]:
        raise DataError("train.jsonl does not match the committed preprocessing report")
    rows = [json.loads(line) for line in data.decode("utf-8").splitlines()]
    check_rows(rows, gold_ids(sample_path))
    return rows, sha


def regime_rows(rows: list[Row], regime: str) -> list[Row]:
    """Training rows of a regime: never a D1 held-out row."""
    sources = REGIMES[regime]
    return [r for r in rows if r["source"] in sources and r["split"] == "train"]


def d1_heldout(rows: list[Row]) -> list[Row]:
    return [r for r in rows if r["source"] == "d1" and r["split"] == "test"]


def d7_rows(rows: list[Row]) -> list[Row]:
    return [r for r in rows if r["source"] == "d7"]
