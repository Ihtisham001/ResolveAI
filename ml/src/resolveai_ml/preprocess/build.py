"""Build the training data (P5-T4) from the verified raw files.

Usage (from ml/, after acquiring D1 and D7 and drawing the gold sample):
    uv run python -m resolveai_ml.preprocess

Steps, in order (counts for each are in the report):

1. Tickets: D1 ``instruction``; D7 **train** split ``abcd_ticket``. ABCD dev and test are never
   used: the gold set comes from them.
2. ``prepare`` every text; drop texts with no words left.
3. Labels from ``TRAINING_D1`` / ``TRAINING_D7``; drop unmapped (D1 ``complaint``).
4. Duplicates, per source, on the prepared text: keep the first copy; drop every copy of a text
   that carries more than one label.
5. Gold protection: drop rows with similarity ≥ ``NEAR`` to any gold-sample ticket.
6. Groups: connected components of rows with similarity ≥ ``NEAR`` (near-duplicate clusters),
   written per row so cross-validation in P5-T5 is grouped.
7. D1 held-out split: one fold of a 5-fold StratifiedGroupKFold (seed 42), so no cluster is in
   both D1 train and D1 test. D7 rows are all training rows.

Writes ml/data/processed/train.jsonl (git-ignored: it holds dataset text) and the committed
ml/reports/preprocess/{stats.json, PREPROCESS_REPORT.md}. Deterministic.
"""

import hashlib
import json
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from ..data.sources import DATA_DIR, MANIFEST_PATH, ML_ROOT, RAW_DIR
from ..data.verify import verify_all
from ..eda import leakage
from ..eda.report import load_d1, load_d7
from ..eda.text import abcd_ticket
from ..gold.paths import SAMPLE_PATH, read_csv
from ..labels import (
    CATEGORIES,
    D1_INTENTS,
    D7_SUBFLOWS,
    TRAINING_D1,
    TRAINING_D7,
    d7_subflow_key,
)
from .text import PREPROCESS_VERSION, has_words, prepare

SEED = 42
NEAR = 0.9  # similarity at which two texts count as near-duplicates (EDA §5)
FOLDS = 5
PROCESSED_DIR = DATA_DIR / "processed"
OUTPUT_PATH = PROCESSED_DIR / "train.jsonl"
REPORT_DIR = ML_ROOT / "reports" / "preprocess"
SOURCES = ("d1", "d7")

Row = dict[str, Any]  # id, source, source_label, label, text (+ group, split later)


def d1_rows(rows: Iterable[dict[str, str]]) -> list[Row]:
    return [
        {
            "id": f"d1-{index:05d}",
            "source": "d1",
            "source_label": row["intent"],
            "label": TRAINING_D1[row["intent"]],
            "text": prepare(row["instruction"]),
        }
        for index, row in enumerate(rows)
    ]


def d7_rows(conversations: Iterable[dict[str, Any]]) -> list[Row]:
    rows = []
    for conversation in sorted(conversations, key=lambda c: int(c["convo_id"])):
        key = d7_subflow_key(conversation["scenario"]["flow"], conversation["scenario"]["subflow"])
        rows.append(
            {
                "id": f"d7-{int(conversation['convo_id']):05d}",
                "source": "d7",
                "source_label": key,
                "label": TRAINING_D7[key],
                "text": prepare(abcd_ticket(conversation)),
            }
        )
    return rows


def without_empty(rows: list[Row]) -> list[Row]:
    return [row for row in rows if has_words(row["text"])]


def mapped(rows: list[Row]) -> list[Row]:
    return [row for row in rows if row["label"] is not None]


def deduplicate(rows: list[Row]) -> tuple[list[Row], dict[str, int]]:
    """Per source: first copy of each prepared text; texts with two labels dropped entirely."""
    labels: dict[tuple[str, str], set[str]] = defaultdict(set)
    for row in rows:
        labels[(row["source"], row["text"])].add(row["label"])
    kept, seen = [], set()
    removed = {"duplicate_rows": 0, "conflicting_rows": 0, "conflicting_texts": 0}
    removed["conflicting_texts"] = sum(len(found) > 1 for found in labels.values())
    for row in rows:
        key = (row["source"], row["text"])
        if len(labels[key]) > 1:
            removed["conflicting_rows"] += 1
        elif key in seen:
            removed["duplicate_rows"] += 1
        else:
            seen.add(key)
            kept.append(row)
    return kept, removed


def gold_texts(data: dict[str, list[dict[str, Any]]], sample_path: Path = SAMPLE_PATH) -> list[str]:
    """Prepared text of every gold-sample ticket (ABCD dev and test)."""
    wanted = {int(row["convo_id"]) for row in read_csv(sample_path)}
    return [
        prepare(abcd_ticket(conversation))
        for split in ("dev", "test")
        for conversation in data[split]
        if int(conversation["convo_id"]) in wanted
    ]


def without_gold_neighbours(rows: list[Row], gold: Sequence[str]) -> tuple[list[Row], int]:
    best = leakage.max_similarity(gold, [row["text"] for row in rows])
    kept = [row for row, score in zip(rows, best, strict=True) if score < NEAR]
    return kept, len(rows) - len(kept)


def clusters(texts: Sequence[str], threshold: float = NEAR, chunk: int = 1000) -> np.ndarray:
    """Component id per text, linking texts whose similarity is ≥ ``threshold``."""
    matrix = leakage._vectoriser().fit_transform(texts)
    sources, targets = [], []
    for start in range(0, len(texts), chunk):
        block = (matrix[start : start + chunk] @ matrix.T).tocoo()
        near = block.data >= threshold
        sources.append(block.row[near] + start)
        targets.append(block.col[near])
    rows, cols = np.concatenate(sources), np.concatenate(targets)
    graph = coo_matrix((np.ones(len(rows)), (rows, cols)), shape=(len(texts), len(texts)))
    return connected_components(graph, directed=False)[1]


def assign_groups(rows: list[Row]) -> None:
    components = clusters([row["text"] for row in rows])
    for row, component in zip(rows, components, strict=True):
        row["group"] = f"g{int(component):05d}"


def assign_splits(rows: list[Row]) -> None:
    d1 = [row for row in rows if row["source"] == "d1"]
    _, test = leakage.grouped_split(
        [row["label"] for row in d1], [row["group"] for row in d1], FOLDS, SEED
    )
    held_out = {d1[index]["id"] for index in test}
    for row in rows:
        row["split"] = "test" if row["id"] in held_out else "train"


def _by_label(rows: Iterable[Row]) -> dict[str, int]:
    found = Counter(row["label"] for row in rows)
    return {label: found.get(label, 0) for label in CATEGORIES}


def _by_source(rows: Iterable[Row]) -> dict[str, int]:
    found = Counter(row["source"] for row in rows)
    return {source: found.get(source, 0) for source in SOURCES}


def _leakage(rows: list[Row]) -> dict[str, Any]:
    """D1 held-out vs D1 train, for the grouped split and (as reference) a random split."""
    d1 = [row for row in rows if row["source"] == "d1"]
    texts = [row["text"] for row in d1]
    train = [t for t, row in zip(texts, d1, strict=True) if row["split"] == "train"]
    test = [t for t, row in zip(texts, d1, strict=True) if row["split"] == "test"]
    random_train, random_test = leakage.random_split(
        [row["label"] for row in d1], test_size=len(test) / len(d1), seed=SEED
    )
    return {
        "grouped": leakage.similarity_summary(leakage.max_similarity(train, test)),
        "random": leakage.similarity_summary(
            leakage.max_similarity(
                [texts[i] for i in random_train], [texts[i] for i in random_test]
            )
        ),
    }


def build(
    d1: list[dict[str, str]], d7: dict[str, list[dict[str, Any]]], gold: Sequence[str]
) -> tuple[list[Row], dict[str, Any]]:
    steps: list[dict[str, Any]] = []

    def step(name: str, rows: list[Row]) -> list[Row]:
        steps.append({"step": name, **_by_source(rows), "total": len(rows)})
        return rows

    rows = step("tickets", d1_rows(d1) + d7_rows(d7["train"]))
    rows = step("with words after prepare", without_empty(rows))
    unmapped = Counter(row["source_label"] for row in rows if row["label"] is None)
    rows = step("mapped to a category", mapped(rows))
    rows, removed = deduplicate(rows)
    step("deduplicated", rows)
    rows, near_gold = without_gold_neighbours(rows, gold)
    step("no gold-set near-duplicate", rows)
    assign_groups(rows)
    assign_splits(rows)

    sizes = Counter(row["group"] for row in rows)
    stats = {
        "preprocess_version": PREPROCESS_VERSION,
        "seed": SEED,
        "near_duplicate_threshold": NEAR,
        "steps": steps,
        "unmapped_dropped": dict(sorted(unmapped.items())),
        "duplicates": removed,
        "gold": {"tickets": len(gold), "training_rows_dropped": near_gold},
        "groups": {
            "groups": len(sizes),
            "rows_in_shared_groups": sum(n for n in sizes.values() if n > 1),
            "largest": max(sizes.values()),
        },
        "labels": {
            "d1_train": _by_label(r for r in rows if r["source"] == "d1" and r["split"] == "train"),
            "d1_test": _by_label(r for r in rows if r["source"] == "d1" and r["split"] == "test"),
            "d7_train": _by_label(r for r in rows if r["source"] == "d7"),
        },
        "remapped_by_training_map": _remapped(rows),
        "leakage_d1_test_vs_train": _leakage(rows),
    }
    return rows, stats


def _remapped(rows: list[Row]) -> dict[str, int]:
    """Rows whose source label was open in the provisional map, by training category."""
    provisional = {"d1": D1_INTENTS, "d7": D7_SUBFLOWS}
    found = Counter(
        row["label"] for row in rows if provisional[row["source"]][row["source_label"]] is None
    )
    return dict(sorted(found.items()))


def jsonl_bytes(rows: list[Row]) -> bytes:
    fields = ("id", "source", "source_label", "label", "group", "split", "text")
    return "".join(
        json.dumps({f: row[f] for f in fields}, ensure_ascii=False) + "\n" for row in rows
    ).encode("utf-8")


def _table(header: list[str], rows: list[list[object]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    lines += ["| " + " | ".join(str(cell) for cell in row) + " |" for row in rows]
    return "\n".join(lines)


def _pct(value: float) -> str:
    return f"{value:.1%}"


def render(stats: dict[str, Any]) -> str:
    labels, leak, out = stats["labels"], stats["leakage_d1_test_vs_train"], stats["output"]
    dup = stats["duplicates"]
    return "\n".join(
        [
            "# Preprocessing report (P5-T4)",
            "",
            "Generated by `python -m resolveai_ml.preprocess`; do not edit by hand. Method: "
            "`ml/src/resolveai_ml/preprocess/` and "
            "[LABEL_MAPPING.md](../../data/LABEL_MAPPING.md). "
            f"Text function `prepare` version {stats['preprocess_version']}; seed {stats['seed']}; "
            f"near-duplicate threshold {stats['near_duplicate_threshold']} (TF-IDF character "
            "3–5-gram cosine similarity).",
            "",
            "## 1. Rows after each step",
            "",
            _table(
                ["Step", "D1", "D7 train", "Total"],
                [
                    [s["step"], f"{s['d1']:,}", f"{s['d7']:,}", f"{s['total']:,}"]
                    for s in stats["steps"]
                ],
            ),
            "",
            "- Unmapped and dropped: "
            + (", ".join(f"{k} ({v:,})" for k, v in stats["unmapped_dropped"].items()) or "none")
            + ".",
            f"- Duplicates: {dup['duplicate_rows']:,} repeated rows dropped; "
            f"{dup['conflicting_texts']:,} texts with two labels "
            f"({dup['conflicting_rows']:,} rows) dropped entirely.",
            f"- Gold protection: {stats['gold']['training_rows_dropped']:,} training rows had "
            f"similarity ≥ {stats['near_duplicate_threshold']} to one of the "
            f"{stats['gold']['tickets']} gold-set tickets and were dropped.",
            "- Labels open in the provisional map and decided by the guide's rules: "
            + ", ".join(f"{k} {v:,}" for k, v in stats["remapped_by_training_map"].items())
            + " rows.",
            "",
            "## 2. Categories",
            "",
            _table(
                ["Category", "D1 train", "D1 held-out", "D7 train"],
                [
                    [
                        c,
                        f"{labels['d1_train'][c]:,}",
                        f"{labels['d1_test'][c]:,}",
                        f"{labels['d7_train'][c]:,}",
                    ]
                    for c in CATEGORIES
                ],
            ),
            "",
            "No resampling: training uses class weights and reports macro-F1 (P5-T5).",
            "",
            "## 3. Groups and the D1 held-out split",
            "",
            f"{stats['groups']['groups']:,} near-duplicate groups; "
            f"{stats['groups']['rows_in_shared_groups']:,} rows share a group with another row; "
            f"the largest has {stats['groups']['largest']:,} rows. The D1 held-out split is one "
            "fold of a 5-fold stratified group split, so no group is in both D1 train and D1 "
            "held-out.",
            "",
            _table(
                ["D1 split", "Held-out rows", "Median best similarity", "≥ 0.8", "≥ 0.9", "≥ 0.95"],
                [
                    [
                        name,
                        f"{s['test_rows']:,}",
                        s["median"],
                        _pct(s["share_at_least_0.8"]),
                        _pct(s["share_at_least_0.9"]),
                        _pct(s["share_at_least_0.95"]),
                    ]
                    for name, s in (
                        ("grouped (used)", leak["grouped"]),
                        ("random (reference)", leak["random"]),
                    )
                ],
            ),
            "",
            "Grouping links pairs at ≥ 0.9 with TF-IDF weights fitted on all training rows; this "
            "check refits them on D1 alone, so a few pairs near the threshold score above it here. "
            "D1 is templated, so held-out texts stay close to training texts (median above): the "
            "D1 held-out score remains optimistic, and the gold set is the headline metric.",
            "",
            "## 4. Output",
            "",
            f"`ml/data/processed/train.jsonl` (git-ignored): {out['rows']:,} rows, sha256 "
            f"`{out['sha256']}`. Inputs: D1 sha256 `{out['inputs']['D1'][:12]}…`, D7 sha256 "
            f"`{out['inputs']['D7'][:12]}…`, gold sample sha256 "
            f"`{out['inputs']['gold_sample'][:12]}…`.",
            "",
            "## Attribution",
            "",
            "D1: Bitext – Customer Service Tagged Training Dataset for LLM-based Virtual "
            "Assistants, © Bitext, CDLA-Sharing-1.0. D7: Action-Based Conversations Dataset "
            "(ABCD), Copyright (c) 2021 ASAPP Research, MIT. This report contains aggregate "
            "figures only.",
            "",
        ]
    )


def _input_hashes(sample_path: Path) -> dict[str, str]:
    datasets = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))["datasets"]
    return {source: datasets[source]["files"][0]["sha256"] for source in ("D1", "D7")} | {
        "gold_sample": hashlib.sha256(sample_path.read_bytes()).hexdigest()
    }


def main(raw_dir: Path = RAW_DIR, out: Path = REPORT_DIR, output: Path = OUTPUT_PATH) -> int:
    problems = verify_all(MANIFEST_PATH, raw_dir)
    if problems:
        for problem in problems:
            print(f"error: {problem}")
        return 1
    d7 = load_d7(raw_dir)
    rows, stats = build(load_d1(raw_dir), d7, gold_texts(d7))
    data = jsonl_bytes(rows)
    stats["output"] = {
        "rows": len(rows),
        "sha256": hashlib.sha256(data).hexdigest(),
        "inputs": _input_hashes(SAMPLE_PATH),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(data)
    out.mkdir(parents=True, exist_ok=True)
    (out / "stats.json").write_text(
        json.dumps(stats, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (out / "PREPROCESS_REPORT.md").write_text(render(stats), encoding="utf-8")
    print(f"wrote {output} ({len(rows):,} rows) and {out}")
    return 0
