"""Measure and re-check acquired datasets without the network (P5-T1).

Usage (from ml/):
    uv run python -m resolveai_ml.data.verify      # re-hash every acquired file, re-measure it

Every figure in the data cards comes from ``measure`` (recorded in ml/data/manifest.json),
never from the upstream dataset card.
"""

import csv
import gzip
import hashlib
import json
import sys
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any

from .goemotions import read_emotions, read_examples
from .sources import MANIFEST_PATH, RAW_DIR, SOURCES, Source

# Columns whose distinct values are counted (labels); other columns only get empty counts.
LABEL_COLUMNS = ("category", "intent")
TEXT_COLUMNS = ("instruction", "text")  # the first one present is the text


class VerificationError(Exception):
    pass


def _normalised(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def csv_stats(path: Path, expected_columns: tuple[str, ...]) -> dict[str, Any]:
    """Rows, columns, empty cells, label counts and duplicate texts of a UTF-8 CSV file."""
    try:
        with path.open(encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            columns = tuple(reader.fieldnames or ())
            if columns != expected_columns:
                raise VerificationError(
                    f"{path.name}: columns {list(columns)} != expected {list(expected_columns)}"
                )
            rows = 0
            empty: Counter[str] = Counter()
            labels: dict[str, Counter[str]] = {c: Counter() for c in LABEL_COLUMNS if c in columns}
            pairs: Counter[tuple[str, str]] = Counter()
            texts: Counter[str] = Counter()
            text_column = next((c for c in TEXT_COLUMNS if c in columns), None)
            for row in reader:
                rows += 1
                for column in columns:
                    if not (row.get(column) or "").strip():
                        empty[column] += 1
                for column, counter in labels.items():
                    counter[row[column]] += 1
                if "category" in columns and "intent" in columns:
                    pairs[(row["category"], row["intent"])] += 1
                if text_column:
                    texts[_normalised(row[text_column])] += 1
    except UnicodeDecodeError as error:
        raise VerificationError(f"{path.name} is not valid UTF-8: {error}") from None

    stats: dict[str, Any] = {
        "rows": rows,
        "columns": list(columns),
        "empty_cells": {c: empty[c] for c in columns},
        "label_counts": {c: dict(sorted(counter.items())) for c, counter in labels.items()},
    }
    if pairs:
        stats["intents_by_category"] = {
            category: sorted(i for c, i in pairs if c == category)
            for category in sorted({c for c, _ in pairs})
        }
    if texts:
        stats["duplicate_texts"] = {
            # rows whose normalised text appeared earlier in the file
            "rows": sum(count - 1 for count in texts.values() if count > 1),
            "distinct_texts": len(texts),
        }
    return stats


ABCD_SPLITS = ("train", "dev", "test")


def abcd_stats(path: Path) -> dict[str, Any]:
    """Conversations per split, flow and subflow, and turn counts of ABCD's gzipped JSON."""
    try:
        with gzip.open(path, "rt", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise VerificationError(f"{path.name} is not gzipped UTF-8 JSON: {error}") from None
    if not isinstance(data, dict) or sorted(data) != sorted(ABCD_SPLITS):
        raise VerificationError(f"{path.name}: expected the splits {list(ABCD_SPLITS)}")

    ids: Counter[str] = Counter()
    splits: dict[str, Any] = {}
    for split in ABCD_SPLITS:
        flows: Counter[str] = Counter()
        subflows: Counter[str] = Counter()
        customer_turns = 0
        for convo in data[split]:
            ids[str(convo["convo_id"])] += 1
            flows[convo["scenario"]["flow"]] += 1
            subflows[f"{convo['scenario']['flow']}/{convo['scenario']['subflow']}"] += 1
            customer_turns += sum(1 for speaker, _ in convo["original"] if speaker == "customer")
        splits[split] = {
            "conversations": len(data[split]),
            "customer_turns": customer_turns,
            "flows": dict(sorted(flows.items())),
            "subflows": dict(sorted(subflows.items())),
        }
    return {
        "splits": splits,
        "conversations": sum(s["conversations"] for s in splits.values()),
        "duplicate_convo_ids": sum(count - 1 for count in ids.values() if count > 1),
    }


def goemotions_stats(path: Path) -> dict[str, Any]:
    """emotions.txt: the emotion list. A TSV split: rows, emotion counts, multi-label rows."""
    try:
        if path.suffix == ".txt":
            return {"emotions": read_emotions(path)}
        examples = read_examples(path)
    except (UnicodeDecodeError, ValueError) as error:
        raise VerificationError(f"{path.name}: {error}") from None
    counts: Counter[int] = Counter(i for e in examples for i in e.labels)
    texts = Counter(_normalised(e.text) for e in examples)
    return {
        "rows": len(examples),
        "empty_texts": sum(not e.text.strip() for e in examples),
        "multi_label_rows": sum(len(e.labels) > 1 for e in examples),
        "label_id_counts": {str(k): counts[k] for k in sorted(counts)},
        "duplicate_ids": len(examples) - len({e.id for e in examples}),
        "duplicate_texts": {
            "rows": sum(count - 1 for count in texts.values() if count > 1),
            "distinct_texts": len(texts),
        },
    }


def measure(path: Path, source: Source) -> dict[str, Any]:
    if source.format == "abcd-json-gz":
        return abcd_stats(path)
    if source.format == "goemotions":
        return goemotions_stats(path)
    columns = next((f.columns for f in source.files if f.name == path.name and f.columns), ())
    return csv_stats(path, columns or source.expected_columns)


def verify_all(manifest_path: Path = MANIFEST_PATH, raw_dir: Path = RAW_DIR) -> list[str]:
    """Re-check every recorded file; return problems (empty when all is well)."""
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    problems: list[str] = []
    for dataset_id, entry in manifest["datasets"].items():
        source = SOURCES.get(dataset_id)
        if source is None:
            problems.append(f"{dataset_id}: in the manifest but not in sources.py")
            continue
        if entry["revision"] != source.revision:
            problems.append(f"{dataset_id}: manifest revision differs from sources.py")
        for file in entry["files"]:
            path = raw_dir / dataset_id / file["name"]
            if not path.exists():
                problems.append(f"{dataset_id}/{file['name']}: not acquired (run acquire)")
                continue
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if digest != file["sha256"]:
                problems.append(f"{dataset_id}/{file['name']}: sha256 mismatch")
                continue
            if measure(path, source) != entry["stats"][file["name"]]:
                problems.append(f"{dataset_id}/{file['name']}: measured stats differ")
    return problems


def main() -> int:
    problems = verify_all()
    for problem in problems:
        print(f"error: {problem}", file=sys.stderr)
    if not problems:
        print("all acquired datasets match ml/data/manifest.json")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
