"""Gold-set report: label distribution, agreement with the provisional mapping, and the
second-pass (intra-annotator) agreement as Cohen's κ.

Reads only committed files (sample.csv and the labels CSVs), so it needs no dataset. The gold
label is the first-pass label; the second pass only measures consistency.
"""

import datetime as dt
import json
import math
from collections import Counter
from pathlib import Path
from typing import Any

from sklearn.metrics import cohen_kappa_score

from ..labels import CATEGORIES
from .ingest import UNCLEAR
from .paths import GOLD_DIR, REPORT_DIR, SAMPLE_PATH, labels_path, read_csv
from .sample import SENTIMENTS

GOLD_LABELS = (*CATEGORIES, UNCLEAR)


def _counts(values: list[str], order: tuple[str, ...]) -> dict[str, int]:
    found = Counter(values)
    return {label: found.get(label, 0) for label in order}


def _kappa(a: list[str], b: list[str]) -> float | None:
    value = float(cohen_kappa_score(a, b))
    return None if math.isnan(value) else round(value, 3)


def _share(part: int, whole: int) -> float | None:
    return round(part / whole, 3) if whole else None


def compute(
    sample: list[dict[str, str]],
    pass1: list[dict[str, str]],
    pass2: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    stratum = {row["convo_id"]: row["stratum"] for row in sample}
    gold = {row["convo_id"]: row for row in pass1}
    if set(gold) != set(stratum):
        raise ValueError("labels-pass1.csv does not cover exactly the conversations in sample.csv")

    per_stratum: dict[str, dict[str, Any]] = {}
    confusion: dict[str, dict[str, int]] = {}
    disagreements: dict[str, list[int]] = {}
    for category in CATEGORIES:
        ids = sorted((c for c, s in stratum.items() if s == category), key=int)
        labels = [gold[c]["category"] for c in ids]
        decided = [label for label in labels if label != UNCLEAR]
        agree = sum(label == category for label in decided)
        per_stratum[category] = {
            "tickets": len(ids),
            "unclear": len(labels) - len(decided),
            "agree": agree,
            "share": _share(agree, len(decided)),
        }
        confusion[category] = _counts(labels, GOLD_LABELS)
        for c, label in zip(ids, labels, strict=True):
            if label not in (category, UNCLEAR):
                disagreements.setdefault(f"{category} → {label}", []).append(int(c))
    decided_total = sum(s["tickets"] - s["unclear"] for s in per_stratum.values())
    agree_total = sum(s["agree"] for s in per_stratum.values())
    days = sorted(row["labelled_on"] for row in pass1)

    result: dict[str, Any] = {
        "sample": {
            "tickets": len(sample),
            "per_stratum": _counts([row["stratum"] for row in sample], CATEGORIES),
            "second_pass": sum(bool(row["pass2_key"]) for row in sample),
        },
        "pass1": {
            "labelled": len(pass1),
            "first_day": days[0],
            "last_day": days[-1],
            "category": _counts([row["category"] for row in pass1], GOLD_LABELS),
            "sentiment": _counts([row["sentiment"] for row in pass1], SENTIMENTS),
            "notes": sum(bool(row["note"]) for row in pass1),
        },
        "provisional": {
            "compared": decided_total,
            "agree": agree_total,
            "share": _share(agree_total, decided_total),
            "per_stratum": per_stratum,
            "confusion": confusion,
            "disagreements": dict(sorted(disagreements.items())),
        },
        "pass2": None,
    }
    if pass2 is not None:
        result["pass2"] = _second_pass(gold, pass2)
    return result


def _second_pass(gold: dict[str, dict[str, str]], pass2: list[dict[str, str]]) -> dict[str, Any]:
    ids = sorted((row["convo_id"] for row in pass2), key=int)
    second = {row["convo_id"]: row for row in pass2}
    out: dict[str, Any] = {"tickets": len(ids)}
    for field in ("category", "sentiment"):
        a = [gold[c][field] for c in ids]
        b = [second[c][field] for c in ids]
        same = sum(x == y for x, y in zip(a, b, strict=True))
        out[field] = {
            "kappa": _kappa(a, b),
            "agree": same,
            "share": _share(same, len(ids)),
            "disagreements": [[int(c), x, y] for c, x, y in zip(ids, a, b, strict=True) if x != y],
        }
    gaps = [
        (
            dt.date.fromisoformat(second[c]["labelled_on"])
            - dt.date.fromisoformat(gold[c]["labelled_on"])
        ).days
        for c in ids
    ]
    out["min_gap_days"] = min(gaps)
    return out


def _pct(value: float | None) -> str:
    return "–" if value is None else f"{value:.1%}"


def _table(header: list[str], rows: list[list[object]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    lines += ["| " + " | ".join(str(cell) for cell in row) + " |" for row in rows]
    return "\n".join(lines)


def render(result: dict[str, Any]) -> str:
    p1, prov = result["pass1"], result["provisional"]
    lines = [
        "# Gold evaluation set: labels and agreement (P5-T3)",
        "",
        "Generated by `python -m resolveai_ml.gold report` from `ml/data/gold/`; do not edit by "
        "hand. Method: [GOLD_SET.md](../../data/GOLD_SET.md); guide: "
        "[GUIDE.md](../../labelling/GUIDE.md). The tickets are role-play written by crowd workers "
        "(ABCD), not real customer tickets.",
        "",
        "## 1. Labels (first pass = gold)",
        "",
        f"{p1['labelled']} tickets labelled by one annotator, {p1['first_day']} to "
        f"{p1['last_day']}; {p1['notes']} carry a note.",
        "",
        _table(
            ["Category", "Tickets"],
            [[label, count] for label, count in p1["category"].items()],
        ),
        "",
        _table(
            ["Sentiment", "Tickets"],
            [[label, count] for label, count in p1["sentiment"].items()],
        ),
        "",
        "## 2. Agreement with the provisional mapping",
        "",
        f"The gold label equals the provisional category (the sampling stratum) for "
        f"**{prov['agree']} of {prov['compared']}** tickets with a category "
        f"({_pct(prov['share'])}); unclear tickets are left out.",
        "",
        _table(
            ["Stratum", "Tickets", "Unclear", "Agree", "Share"],
            [
                [c, s["tickets"], s["unclear"], s["agree"], _pct(s["share"])]
                for c, s in prov["per_stratum"].items()
            ],
        ),
        "",
        "Confusion (rows: stratum; columns: gold label):",
        "",
        _table(
            ["Stratum", *GOLD_LABELS],
            [[c, *row.values()] for c, row in prov["confusion"].items()],
        ),
        "",
        "Disagreements (ABCD conversation ids):",
        "",
    ]
    if prov["disagreements"]:
        lines += [
            f"- {pair}: {len(ids)} ({', '.join(map(str, ids))})"
            for pair, ids in prov["disagreements"].items()
        ]
    else:
        lines.append("- none")
    lines += ["", "## 3. Second pass (intra-annotator agreement)", ""]
    p2 = result["pass2"]
    if p2 is None:
        lines.append("Pending: the second pass is labelled at least three days after the first.")
    else:
        lines += [
            f"{p2['tickets']} tickets labelled again, at least {p2['min_gap_days']} days after "
            "their first label, without seeing it.",
            "",
            _table(
                ["Label", "Cohen's κ", "Same label"],
                [
                    [
                        f,
                        p2[f]["kappa"] if p2[f]["kappa"] is not None else "–",
                        f"{p2[f]['agree']} of {p2['tickets']} ({_pct(p2[f]['share'])})",
                    ]
                    for f in ("category", "sentiment")
                ],
            ),
            "",
            "Category disagreements (id: first → second): "
            + (
                "; ".join(f"{c}: {a} → {b}" for c, a, b in p2["category"]["disagreements"])
                or "none"
            ),
        ]
    lines += [
        "",
        "## Attribution",
        "",
        "Tickets from the Action-Based Conversations Dataset (ABCD), Copyright (c) 2021 ASAPP "
        "Research, MIT. This report and `ml/data/gold/` contain ids, labels and counts only, "
        "never ticket text.",
        "",
    ]
    return "\n".join(lines)


def write(result: dict[str, Any], out: Path = REPORT_DIR) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "stats.json").write_text(
        json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (out / "GOLD_REPORT.md").write_text(render(result), encoding="utf-8")


def main(gold_dir: Path = GOLD_DIR, sample_path: Path = SAMPLE_PATH, out: Path = REPORT_DIR) -> int:
    first, second = labels_path(1, gold_dir), labels_path(2, gold_dir)
    if not first.exists():
        print(f"{first} does not exist yet: import the first pass before the report.")
        return 1
    result = compute(
        read_csv(sample_path), read_csv(first), read_csv(second) if second.exists() else None
    )
    write(result, out)
    print(f"wrote {out / 'GOLD_REPORT.md'} and {out / 'stats.json'}")
    return 0
