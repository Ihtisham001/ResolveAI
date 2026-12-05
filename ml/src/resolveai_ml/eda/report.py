"""Build the EDA report for D1 and D7 (P5-T2).

Usage (from ml/, after acquiring D1 and D7):
    uv run python -m resolveai_ml.eda

Writes ml/reports/eda/stats.json, figures/*.png and EDA_REPORT.md. Every number in the report
comes from stats.json; the run is deterministic (fixed seed).
"""

import csv
import gzip
import json
from collections import Counter
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from ..data.sources import ML_ROOT, RAW_DIR, SOURCES
from ..data.verify import verify_all
from ..labels import CATEGORIES, D1_INTENTS, D7_SUBFLOWS, d7_subflow_key
from . import leakage, stats
from .text import abcd_ticket, has_content, strip_placeholders, words

SEED = 42
OPEN = "open"
REPORT_DIR = ML_ROOT / "reports" / "eda"


def load_d1(raw_dir: Path = RAW_DIR) -> list[dict[str, str]]:
    path = raw_dir / "D1" / SOURCES["D1"].files[0].name
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def load_d7(raw_dir: Path = RAW_DIR) -> dict[str, list[dict[str, Any]]]:
    path = raw_dir / "D7" / SOURCES["D7"].files[0].name
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        data: dict[str, list[dict[str, Any]]] = json.load(handle)
    return data


def d7_category(conversation: dict[str, Any]) -> str:
    key = d7_subflow_key(conversation["scenario"]["flow"], conversation["scenario"]["subflow"])
    if key not in D7_SUBFLOWS:
        raise KeyError(f"ABCD subflow {key} is not in labels.D7_SUBFLOWS")
    return D7_SUBFLOWS[key] or OPEN


def _counts(labels: list[str]) -> dict[str, int]:
    return dict(sorted(Counter(labels).items()))


def open_intent_affinity(rows: list[dict[str, str]]) -> dict[str, list[list[object]]]:
    """For each open D1 intent: the two mapped categories whose texts are most similar to it
    (cosine between TF-IDF centroids). Evidence for the labelling guide, not a decision."""
    texts = [strip_placeholders(r["instruction"]) for r in rows]
    matrix = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, min_df=2).fit_transform(texts)
    labels = np.array([D1_INTENTS[r["intent"]] or f"open:{r['intent']}" for r in rows])

    def centroid(mask: np.ndarray) -> np.ndarray:
        return np.asarray(matrix[mask].mean(axis=0))

    mapped = [c for c in CATEGORIES if (labels == c).any()]
    centroids = np.vstack([centroid(labels == c) for c in mapped])
    result = {}
    for intent in sorted(i for i, c in D1_INTENTS.items() if c is None):
        scores = cosine_similarity(centroid(labels == f"open:{intent}"), centroids).ravel()
        top = np.argsort(-scores)[:2]
        result[intent] = [[mapped[i], round(float(scores[i]), 3)] for i in top]
    return result


def compute(raw_dir: Path = RAW_DIR) -> dict[str, Any]:
    rows = load_d1(raw_dir)
    texts = [r["instruction"] for r in rows]
    intents = [r["intent"] for r in rows]
    mapped = [D1_INTENTS[i] or OPEN for i in intents]
    flags = Counter(flag for r in rows for flag in r["flags"])

    random_train, random_test = leakage.random_split(intents, 0.15, SEED)
    groups = [strip_placeholders(t) for t in texts]
    grouped_train, grouped_test = leakage.grouped_split(intents, groups, 7, SEED)

    def split_similarity(train_ix: list[int], test_ix: list[int]) -> dict[str, float]:
        best = leakage.max_similarity([texts[i] for i in train_ix], [texts[i] for i in test_ix])
        return leakage.similarity_summary(best)

    d1 = {
        "rows": len(rows),
        "source_categories": _counts([r["category"] for r in rows]),
        "intents": _counts(intents),
        "mapped_categories": _counts(mapped),
        "lengths_by_mapped_category": stats.lengths_by_label(zip(texts, mapped, strict=True)),
        "duplicates_by_intent": stats.duplicates(list(zip(texts, intents, strict=True))),
        "duplicates_by_mapped_category": stats.duplicates(list(zip(texts, mapped, strict=True))),
        "placeholders_by_intent": stats.placeholders(list(zip(texts, intents, strict=True))),
        "flags": dict(sorted(flags.items())),
        "leakage": {
            "random_stratified_15pct": split_similarity(random_train, random_test),
            "grouped_by_template_1_of_7_folds": split_similarity(grouped_train, grouped_test),
            "template_groups": len(set(groups)),
        },
        "open_intent_affinity": open_intent_affinity(rows),
    }

    data = load_d7(raw_dir)
    tickets = {split: [abcd_ticket(c) for c in convos] for split, convos in data.items()}
    categories = {split: [d7_category(c) for c in convos] for split, convos in data.items()}
    all_tickets = [t for split in ("train", "dev", "test") for t in tickets[split]]
    all_categories = [c for split in ("train", "dev", "test") for c in categories[split]]
    nonempty_train = [t for t in tickets["train"] if t]
    nonempty_test = [t for t in tickets["test"] if t]
    d1_train = [texts[i] for i in grouped_train]
    d7 = {
        "conversations": {split: len(convos) for split, convos in data.items()},
        "mapped_categories": {split: _counts(categories[split]) for split in data},
        "tickets": {
            "empty": sum(1 for t in all_tickets if not t),
            "without_content": sum(1 for t in all_tickets if t and not has_content(t)),
            "lengths_by_mapped_category": stats.lengths_by_label(
                zip(all_tickets, all_categories, strict=True)
            ),
            "duplicates": stats.duplicates(list(zip(all_tickets, all_categories, strict=True))),
        },
        "leakage": {
            "official_train_vs_test": leakage.similarity_summary(
                leakage.max_similarity(nonempty_train, nonempty_test)
            ),
        },
        # Conversations eligible for the gold set: test and dev splits, with a non-empty ticket.
        "gold_pool_test_plus_dev": _counts(
            [
                category
                for split in ("test", "dev")
                for category, ticket in zip(categories[split], tickets[split], strict=True)
                if ticket
            ]
        ),
    }
    cross = leakage.similarity_summary(leakage.max_similarity(d1_train, nonempty_test))
    return {
        "seed": SEED,
        "d1": d1,
        "d7": d7,
        "cross_dataset": {"d1_train_vs_d7_test_tickets": cross},
        "d7_ticket_word_lengths": [len(words(t)) for t in all_tickets],
    }


def _save(figure: plt.Figure, path: Path) -> None:
    figure.tight_layout()
    figure.savefig(path, dpi=110, metadata={"Software": None})
    plt.close(figure)


def figures(result: dict[str, Any], out: Path, d1_lengths: list[int]) -> list[str]:
    out.mkdir(parents=True, exist_ok=True)
    names = []
    labels = [*CATEGORIES, OPEN]
    d1_counts = [result["d1"]["mapped_categories"].get(c, 0) for c in labels]
    d7_counts = [result["d7"]["mapped_categories"]["train"].get(c, 0) for c in labels]
    figure, axis = plt.subplots(figsize=(8, 4.5))
    y = np.arange(len(labels))
    axis.barh(y - 0.2, d1_counts, height=0.4, label="D1 (all rows)", color="#4C72B0")
    axis.barh(y + 0.2, d7_counts, height=0.4, label="D7 train conversations", color="#DD8452")
    axis.set_yticks(y, labels)
    axis.invert_yaxis()
    axis.set_xlabel("rows / conversations")
    axis.set_title("Mapped category balance (provisional mapping)")
    axis.legend()
    _save(figure, out / "category_balance.png")
    names.append("category_balance.png")

    figure, axis = plt.subplots(figsize=(8, 4))
    bins = np.arange(0, 81, 2)
    d7_lengths = [n for n in result["d7_ticket_word_lengths"] if n]
    axis.hist(np.clip(d1_lengths, 0, 80), bins=bins, alpha=0.6, label="D1 instructions")
    axis.hist(np.clip(d7_lengths, 0, 80), bins=bins, alpha=0.6, label="D7 tickets")
    axis.set_xlabel("words (80+ shown at 80)")
    axis.set_ylabel("texts")
    axis.set_title("Text length")
    axis.legend()
    _save(figure, out / "text_length.png")
    names.append("text_length.png")

    splits = {
        "D1 random split": result["d1"]["leakage"]["random_stratified_15pct"],
        "D1 grouped split": result["d1"]["leakage"]["grouped_by_template_1_of_7_folds"],
        "D7 train vs test": result["d7"]["leakage"]["official_train_vs_test"],
        "D1 train vs D7 test": result["cross_dataset"]["d1_train_vs_d7_test_tickets"],
    }
    figure, axis = plt.subplots(figsize=(8, 3.8))
    x = np.arange(len(splits))
    for offset, threshold in zip((-0.25, 0, 0.25), leakage.THRESHOLDS, strict=True):
        values = [s[f"share_at_least_{threshold}"] for s in splits.values()]
        axis.bar(x + offset, values, width=0.25, label=f"similarity ≥ {threshold}")
    axis.set_xticks(x, list(splits))
    axis.set_ylabel("share of test texts")
    axis.set_ylim(0, 1)
    axis.set_title("Nearest training text similarity (TF-IDF char 3–5-grams)")
    axis.legend()
    _save(figure, out / "leakage.png")
    names.append("leakage.png")
    return names


def _pct(value: float) -> str:
    return f"{value * 100:.1f}%"


def _table(header: list[str], rows: list[list[object]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]
    return "\n".join(lines)


def render(result: dict[str, Any]) -> str:
    d1, d7, cross = result["d1"], result["d7"], result["cross_dataset"]
    labels = [*CATEGORIES, OPEN]
    lengths1, lengths7 = (
        d1["lengths_by_mapped_category"],
        d7["tickets"]["lengths_by_mapped_category"],
    )

    def leak_row(name: str, s: dict[str, float]) -> list[object]:
        return [
            name,
            f"{s['test_rows']:,}",
            s["median"],
            *(_pct(s[f"share_at_least_{t}"]) for t in leakage.THRESHOLDS),
        ]

    dup1, dup7 = d1["duplicates_by_intent"], d7["tickets"]["duplicates"]
    revealing = d1["placeholders_by_intent"]["label_revealing"]
    parts = [
        "# EDA report: D1 (Bitext) and D7 (ABCD)",
        "",
        "Generated by `uv run python -m resolveai_ml.eda` (P5-T2) from the files pinned in "
        "[ml/data/manifest.json](../../data/manifest.json); every number comes from "
        f"[stats.json](stats.json). Seed {result['seed']}. Categories use the **provisional** "
        "mapping in [LABEL_MAPPING.md](../../data/LABEL_MAPPING.md); `open` = not yet mapped.",
        "",
        "## 1. Class balance",
        "",
        _table(
            ["Category", "D1 rows", "D7 train", "D7 dev", "D7 test"],
            [
                [c, f"{d1['mapped_categories'].get(c, 0):,}"]
                + [f"{d7['mapped_categories'][s].get(c, 0):,}" for s in ("train", "dev", "test")]
                for c in labels
            ],
        ),
        "",
        f"D1: {d1['rows']:,} rows, {len(d1['intents'])} intents. D7: "
        + ", ".join(f"{d7['conversations'][s]:,} {s}" for s in ("train", "dev", "test"))
        + " conversations.",
        "",
        "![Category balance](figures/category_balance.png)",
        "",
        "## 2. Text length (words)",
        "",
        _table(
            ["Category", "D1 median", "D1 p95", "D7 ticket median", "D7 ticket p95"],
            [
                [
                    c,
                    lengths1.get(c, {}).get("words", {}).get("median", "–"),
                    lengths1.get(c, {}).get("words", {}).get("p95", "–"),
                    lengths7.get(c, {}).get("words", {}).get("median", "–"),
                    lengths7.get(c, {}).get("words", {}).get("p95", "–"),
                ]
                for c in [*labels, "_all"]
            ],
        ),
        "",
        "D7 tickets are the customer's turns before the agent's first action (at most 3, "
        "identity-only turns removed, identity details scrubbed). "
        f"Empty tickets: {d7['tickets']['empty']:,}; tickets with no request in them "
        f"(greetings or identity only): {d7['tickets']['without_content']:,}.",
        "",
        "![Text length](figures/text_length.png)",
        "",
        "## 3. Duplicates and conflicting labels",
        "",
        _table(
            ["", "D1 (by intent)", "D7 tickets (by category)"],
            [
                [k.replace("_", " "), f"{dup1[k]:,}", f"{dup7[k]:,}"]
                for k in (
                    "rows",
                    "exact_duplicate_rows",
                    "normalised_duplicate_rows",
                    "distinct_normalised_texts",
                    "conflicting_texts",
                    "conflicting_rows",
                )
            ],
        ),
        "",
        "## 4. D1 placeholders (`{{…}}`)",
        "",
        f"{d1['placeholders_by_intent']['distinct_placeholders']} distinct placeholders. "
        f"{len(revealing)} are label-revealing (≥ 90% of the ≥ 20 rows containing them share "
        "one intent):",
        "",
        _table(
            ["Placeholder", "Intent", "Rows", "Share"],
            [[f"`{p}`", v["label"], v["rows"], _pct(v["share"])] for p, v in revealing.items()],
        )
        if revealing
        else "_None._",
        "",
        "Share of rows with any placeholder, per intent: "
        + ", ".join(
            f"{k} {_pct(v)}"
            for k, v in d1["placeholders_by_intent"]["share_with_placeholder"].items()
        )
        + ".",
        "",
        "## 5. Near-duplicate leakage",
        "",
        _table(
            ["Split", "Test texts", "Median", "≥ 0.8", "≥ 0.9", "≥ 0.95"],
            [
                leak_row(
                    "D1 random, stratified by intent (15%)",
                    d1["leakage"]["random_stratified_15pct"],
                ),
                leak_row(
                    "D1 grouped by template (1 of 7 folds)",
                    d1["leakage"]["grouped_by_template_1_of_7_folds"],
                ),
                leak_row("D7 official train vs test", d7["leakage"]["official_train_vs_test"]),
                leak_row("D1 grouped train vs D7 test", cross["d1_train_vs_d7_test_tickets"]),
            ],
        ),
        "",
        f"Template groups in D1 (placeholder-free normalised text): "
        f"{d1['leakage']['template_groups']:,}. Similarity = highest cosine to any training text.",
        "",
        "![Leakage](figures/leakage.png)",
        "",
        "## 6. Open D1 intents: nearest mapped categories",
        "",
        _table(
            ["Open intent", "Closest", "Second"],
            [
                [intent, f"{a[0]} ({a[1]})", f"{b[0]} ({b[1]})"]
                for intent, (a, b) in d1["open_intent_affinity"].items()
            ],
        ),
        "",
        "Cosine between TF-IDF centroids: evidence for the labelling guide, not a decision.",
        "",
        "## 7. Gold-set pool (D7 test + dev, non-empty tickets, provisional categories)",
        "",
        _table(
            ["Category", "Conversations"],
            [[c, f"{d7['gold_pool_test_plus_dev'].get(c, 0):,}"] for c in labels],
        ),
        "",
        "## Attribution",
        "",
        "D1: Bitext – Customer Service Tagged Training Dataset for LLM-based Virtual Assistants, "
        "© Bitext, CDLA-Sharing-1.0. D7: Action-Based Conversations Dataset (ABCD), "
        "Copyright (c) 2021 ASAPP Research, MIT. This report contains aggregate figures only.",
        "",
    ]
    return "\n".join(parts)


def write(result: dict[str, Any], d1_lengths: list[int], out: Path = REPORT_DIR) -> None:
    out.mkdir(parents=True, exist_ok=True)
    figures(result, out / "figures", d1_lengths)
    stored = {k: v for k, v in result.items() if k != "d7_ticket_word_lengths"}
    (out / "stats.json").write_text(json.dumps(stored, indent=2, sort_keys=True) + "\n")
    (out / "EDA_REPORT.md").write_text(render(result), encoding="utf-8")


def main() -> int:
    problems = [p for p in verify_all() if p.split("/")[0].split(":")[0] in ("D1", "D7")]
    if problems:
        for problem in problems:
            print(f"error: {problem}")
        return 1
    result = compute()
    d1_lengths = [len(words(r["instruction"])) for r in load_d1()]
    write(result, d1_lengths)
    print(f"wrote {REPORT_DIR.relative_to(ML_ROOT.parent)}/EDA_REPORT.md")
    return 0
