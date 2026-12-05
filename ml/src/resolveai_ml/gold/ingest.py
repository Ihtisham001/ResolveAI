"""Validated import of a labelling-page export into the committed labels CSV.

The export must come from the current sample (same batch id), cover every ticket of its pass
exactly once with valid labels, and carry no ticket text in its notes. A second-pass import also
needs the first pass and at least ``MIN_GAP_DAYS`` between the two labels of every ticket.
"""

import datetime as dt
import json
from pathlib import Path
from typing import Any

from ..eda.text import words
from ..labels import CATEGORIES
from .paths import (
    GOLD_DIR,
    LABEL_COLUMNS,
    LABELLING_DIR,
    SAMPLE_PATH,
    batch_id,
    batch_path,
    labels_path,
    read_csv,
    write_csv,
)
from .sample import SENTIMENTS

UNCLEAR = "unclear"
MAX_NOTE = 200
MIN_GAP_DAYS = 3
QUOTE_WORDS = 6  # a note sharing this many consecutive words with its ticket is a quotation


class LabelImportError(ValueError):
    """The export cannot be imported; the message lists every problem found."""


def _shingles(text: str, n: int = QUOTE_WORDS) -> set[tuple[str, ...]]:
    tokens = words(text)
    return {tuple(tokens[i : i + n]) for i in range(len(tokens) - n + 1)}


def read_batch(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8").strip()
    prefix = "window.GOLD_BATCH = "
    if not text.startswith(prefix) or not text.endswith(";"):
        raise LabelImportError(f"{path} is not a labelling batch")
    return dict(json.loads(text[len(prefix) : -1]))


def _date(value: object) -> dt.date | None:
    try:
        return dt.datetime.fromisoformat(str(value).replace("Z", "+00:00")).date()
    except ValueError:
        return None


def validate(
    export: Any,
    pass_no: int,
    sample: list[dict[str, str]],
    sample_bytes: bytes,
    texts: dict[str, str] | None = None,
    first_pass: list[dict[str, str]] | None = None,
) -> list[dict[str, object]]:
    """Check an export; return the label rows (by convo_id) or raise with every problem."""
    problems: list[str] = []
    if not isinstance(export, dict):
        raise LabelImportError("the export is not a JSON object")
    expected_id = batch_id(sample_bytes, pass_no)
    if export.get("pass") != pass_no:
        problems.append(f"the export is for pass {export.get('pass')!r}, not pass {pass_no}")
    if export.get("batch_id") != expected_id:
        problems.append(
            f"batch id {export.get('batch_id')!r} does not match the current sample "
            f"({expected_id}): it was labelled from a different sample"
        )
    items = export.get("items")
    if not isinstance(items, list):
        raise LabelImportError("; ".join([*problems, "the export has no items list"]))

    key_column = f"pass{pass_no}_key"
    convo_by_key = {row[key_column]: row["convo_id"] for row in sample if row[key_column]}
    allowed = (*CATEGORIES, UNCLEAR)
    rows: list[dict[str, object]] = []
    seen: set[str] = set()
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            problems.append(f"item {index} is not an object")
            continue
        key = str(item.get("key"))
        if key in seen:
            problems.append(f"{key}: labelled twice")
            continue
        seen.add(key)
        if key not in convo_by_key:
            problems.append(f"{key}: not a ticket of pass {pass_no}")
            continue
        category, sentiment = item.get("category"), item.get("sentiment")
        note = item.get("note") or ""
        labelled_on = _date(item.get("labelled_at"))
        if category not in allowed:
            problems.append(f"{key}: category {category!r} is not one of {', '.join(allowed)}")
        if sentiment not in SENTIMENTS:
            problems.append(f"{key}: sentiment {sentiment!r} is not one of {', '.join(SENTIMENTS)}")
        if not isinstance(note, str) or len(note) > MAX_NOTE:
            problems.append(f"{key}: the note must be text of at most {MAX_NOTE} characters")
            note = ""
        elif texts and key in texts and _shingles(note) & _shingles(texts[key]):
            problems.append(f"{key}: the note quotes the ticket; notes are published")
        if labelled_on is None:
            problems.append(f"{key}: labelled_at {item.get('labelled_at')!r} is not a timestamp")
        rows.append(
            {
                "convo_id": convo_by_key[key],
                "category": category,
                "sentiment": sentiment,
                "note": " ".join(note.split()),
                "labelled_on": labelled_on.isoformat() if labelled_on else "",
            }
        )
    missing = sorted(set(convo_by_key) - seen)
    if missing:
        shown = ", ".join(missing[:10]) + (" …" if len(missing) > 10 else "")
        problems.append(f"{len(missing)} tickets are not labelled: {shown}")

    if pass_no == 2 and not problems:
        problems += _gap_problems(rows, first_pass)
    if problems:
        raise LabelImportError("\n".join(problems))
    return sorted(rows, key=lambda r: int(str(r["convo_id"])))


def _gap_problems(
    rows: list[dict[str, object]], first_pass: list[dict[str, str]] | None
) -> list[str]:
    if first_pass is None:
        return ["import pass 1 before pass 2"]
    first = {row["convo_id"]: dt.date.fromisoformat(row["labelled_on"]) for row in first_pass}
    problems = []
    for row in rows:
        convo = str(row["convo_id"])
        if convo not in first:
            problems.append(f"conversation {convo} has no first-pass label")
            continue
        gap = (dt.date.fromisoformat(str(row["labelled_on"])) - first[convo]).days
        if gap < MIN_GAP_DAYS:
            problems.append(
                f"conversation {convo}: {gap} days after its first label "
                f"(the second pass needs at least {MIN_GAP_DAYS})"
            )
    return problems


def import_export(
    export_path: Path,
    pass_no: int,
    *,
    replace: bool = False,
    sample_path: Path = SAMPLE_PATH,
    gold_dir: Path = GOLD_DIR,
    labelling_dir: Path = LABELLING_DIR,
) -> Path:
    out = labels_path(pass_no, gold_dir)
    if out.exists() and not replace:
        raise LabelImportError(f"{out} exists; pass --replace to overwrite it with this export")
    try:
        export = json.loads(export_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise LabelImportError(f"{export_path} is not valid JSON: {error}") from error
    sample_bytes = sample_path.read_bytes()
    batch = batch_path(pass_no, labelling_dir)
    texts = (
        {item["key"]: item["text"] for item in read_batch(batch)["items"]}
        if batch.exists()
        else None
    )
    first = labels_path(1, gold_dir)
    rows = validate(
        export,
        pass_no,
        read_csv(sample_path),
        sample_bytes,
        texts=texts,
        first_pass=read_csv(first) if pass_no == 2 and first.exists() else None,
    )
    write_csv(out, LABEL_COLUMNS, rows)
    return out
