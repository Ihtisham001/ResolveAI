"""D9 tickets for the priority evaluation (P6-T4). Rules fixed before any run:

* **Ticket text:** the reporter's first public comment (all its utterances, in order), the
  nearest D9 has to a ticket description. Issues without one are counted and left out. D9's
  masking placeholders (``ph_name`` and the like) are kept as they are.
* **Label:** ``issue_priority`` mapped by ``labels.D9_PRIORITY``; ``unknown`` is left out.
* **Repeat contacts:** the reporter's other issues (all 66,691 issues, any project) created in
  the 7 days before this one, the same definition as the backend.
* **Duplicate cluster:** not computable (other tickets have no text), so ``None``: the scorer adds
  nothing and notes it, exactly as for a ticket that is not embedded yet.
* **Split:** dev or test half by the parity of the first byte of sha256(issue id): fixed, and
  independent of labels and text. Both halves are reported; nothing is tuned on either.
"""

import csv
import hashlib
from bisect import bisect_left
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, TypedDict

from ..labels import D9_PRIORITY

REPEAT_WINDOW = timedelta(days=7)


class Ticket(TypedDict):
    id: str
    text: str
    label: str
    source_label: str
    split: str
    repeat_contacts_7d: int


def issue_id(value: str) -> str:
    """D9 writes ids as floats in one file ("1004298.0") and integers in the other."""
    return str(int(float(value)))


def split_of(identifier: str) -> str:
    return "dev" if hashlib.sha256(identifier.encode()).digest()[0] % 2 == 0 else "test"


def _created(value: str) -> datetime:
    return datetime.fromisoformat(value)


def ticket_texts(path: Path) -> tuple[dict[str, str], int]:
    """The reporter's first public comment per issue, and how many issues have none."""
    utterances: dict[str, list[dict[str, str]]] = defaultdict(list)
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            utterances[issue_id(row["issueid"])].append(row)
    texts: dict[str, str] = {}
    for issue, rows in utterances.items():
        own = [
            r for r in rows if r["author_role"] == "reporter" and float(r["is_private"] or 0) == 0
        ]
        if not own:
            continue
        first = min(float(r["comment_seq"]) for r in own)
        parts = sorted(
            (float(r["utr_seq"]), r["actionbody"]) for r in own if float(r["comment_seq"]) == first
        )
        texts[issue] = " ".join(text.strip() for _, text in parts if text.strip())
    return texts, len(utterances) - len(texts)


def load(raw_dir: Path) -> tuple[list[Ticket], dict[str, Any]]:
    texts, no_text = ticket_texts(raw_dir / "D9" / "sample_utterances.csv")
    issues: dict[str, dict[str, str]] = {}
    by_reporter: dict[str, list[datetime]] = defaultdict(list)
    with (raw_dir / "D9" / "issues.csv").open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            issues[issue_id(row["id"])] = row
            by_reporter[row["issue_reporter"]].append(_created(row["issue_created"]))
    for times in by_reporter.values():
        times.sort()

    tickets: list[Ticket] = []
    counts = {"sampled_issues": len(texts) + no_text, "no_reporter_text": no_text,
              "not_in_issues": 0, "unknown_priority": 0}  # fmt: skip
    for issue, text in sorted(texts.items(), key=lambda item: int(item[0])):
        row = issues.get(issue)
        if row is None:
            counts["not_in_issues"] += 1
            continue
        label = D9_PRIORITY[row["issue_priority"]]
        if label is None:
            counts["unknown_priority"] += 1
            continue
        created = _created(row["issue_created"])
        times = by_reporter[row["issue_reporter"]]
        repeat = bisect_left(times, created) - bisect_left(times, created - REPEAT_WINDOW)
        tickets.append(
            {
                "id": issue,
                "text": text,
                "label": label,
                "source_label": row["issue_priority"],
                "split": split_of(issue),
                "repeat_contacts_7d": repeat,
            }
        )
    counts["tickets"] = len(tickets)
    return tickets, counts
