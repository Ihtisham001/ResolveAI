"""Evaluation corpora with the dataset authors' intent labels (P6-T2).

- ``d7_dev`` / ``d7_test``: ABCD dev and test tickets (the customer's opening turns, as the
  classifier sees them). Label: the scenario's subflow (60 after removing numeric suffixes);
  ``group``: its flow (10), used to report hard negatives (same flow, different subflow).
- ``banking77``: the BANKING77 test split, all 77 intents (3,080 rows). Out of domain,
  **evaluation only**: never used to fit, select or set a threshold.
- ``d7_train_texts``: ABCD train tickets, text only, to fit the TF-IDF vocabulary and IDF. No
  labels are read from it.

Each row carries ``raw`` (what an embedder sees: the backend embeds the ticket text as written)
and ``prepared`` (the classifier's normalised text, which TF-IDF uses). Exact repeats of a
prepared text within a corpus are dropped (first kept) and counted, since an identical copy is a
trivial match.
"""

import csv
from pathlib import Path
from typing import Any, TypedDict

from ..eda.text import abcd_ticket
from ..labels import d7_subflow_key
from ..preprocess.text import has_words, prepare


class Item(TypedDict):
    id: str
    raw: str
    prepared: str
    label: str
    group: str


def _deduplicate(items: list[Item]) -> tuple[list[Item], dict[str, int]]:
    kept, seen = [], set()
    for item in items:
        if item["prepared"] not in seen:
            seen.add(item["prepared"])
            kept.append(item)
    return kept, {"repeated_text": len(items) - len(kept)}


def d7_corpus(conversations: list[dict[str, Any]]) -> tuple[list[Item], dict[str, int]]:
    items: list[Item] = []
    empty = 0
    for conversation in sorted(conversations, key=lambda c: int(c["convo_id"])):
        raw = abcd_ticket(conversation)
        prepared = prepare(raw)
        if not has_words(prepared):
            empty += 1
            continue
        scenario = conversation["scenario"]
        items.append(
            {
                "id": f"d7-{int(conversation['convo_id']):05d}",
                "raw": raw,
                "prepared": prepared,
                "label": d7_subflow_key(scenario["flow"], scenario["subflow"]),
                "group": scenario["flow"],
            }
        )
    kept, counts = _deduplicate(items)
    return kept, {"conversations": len(conversations), "empty": empty, **counts}


def d7_train_texts(conversations: list[dict[str, Any]]) -> list[str]:
    texts = (prepare(abcd_ticket(c)) for c in conversations)
    return [t for t in texts if has_words(t)]


def banking_corpus(path: Path) -> tuple[list[Item], dict[str, int]]:
    items: list[Item] = []
    rows = empty = 0
    with path.open(encoding="utf-8", newline="") as handle:
        for index, record in enumerate(csv.DictReader(handle)):
            rows += 1
            prepared = prepare(record["text"])
            if not has_words(prepared):
                empty += 1
                continue
            items.append(
                {
                    "id": f"b77-{index:04d}",
                    "raw": record["text"].strip(),
                    "prepared": prepared,
                    "label": record["category"],
                    "group": "banking",
                }
            )
    kept, counts = _deduplicate(items)
    return kept, {"rows": rows, "empty": empty, **counts}
