"""Deterministic gold-set sampler (GOLD_SET.md) and the labelling batches built from it.

Sample: D7 test + dev conversations with a non-empty ticket and a mapped provisional category.
Per category, in ``CATEGORIES`` order, candidates sorted by (split, convo_id) are shuffled with
one ``random.Random(42)`` and the first 75 whose normalised ticket is not already chosen are
taken (600 in all).

Second pass (15%, 90 tickets): with ``random.Random(SECOND_PASS_SEED)``, each category's 75
chosen tickets (sorted by convo_id) are shuffled and the first 11 taken (88); then two categories
are drawn from ``CATEGORIES`` and each gives its 12th ticket (90).

Display order: the 600 are shuffled with ``PASS1_ORDER_SEED`` and keyed p1-001…p1-600; the 90
with ``PASS2_ORDER_SEED`` and keyed p2-001…p2-090. Keys are positions, so they reveal nothing
about the stratum, flow or conversation.
"""

import json
import random
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..data.sources import RAW_DIR
from ..eda.report import OPEN, d7_category, load_d7
from ..eda.text import abcd_ticket, normalise
from ..labels import CATEGORIES
from .paths import (
    GUIDE_PATH,
    LABELLING_DIR,
    SAMPLE_COLUMNS,
    SAMPLE_PATH,
    batch_id,
    batch_path,
    csv_bytes,
)

SEED = 42
PER_CATEGORY = 75
SECOND_PASS_SEED = 4202
SECOND_PASS_PER_CATEGORY = 11
SECOND_PASS_SIZE = 90
PASS1_ORDER_SEED = 4201
PASS2_ORDER_SEED = 4203
SPLITS = ("dev", "test")
SENTIMENTS = ("negative", "neutral", "positive")

Candidate = dict[str, Any]  # convo_id (int), split, stratum, ticket


def candidates(data: dict[str, list[dict[str, Any]]]) -> list[Candidate]:
    """The gold pool: dev + test conversations with a ticket and a mapped category."""
    pool = []
    for split in SPLITS:
        for conversation in data[split]:
            ticket = abcd_ticket(conversation)
            stratum = d7_category(conversation)
            if ticket and stratum != OPEN:
                pool.append(
                    {
                        "convo_id": int(conversation["convo_id"]),
                        "split": split,
                        "stratum": stratum,
                        "ticket": ticket,
                    }
                )
    return sorted(pool, key=lambda c: (c["split"], c["convo_id"]))


def draw(
    pool: list[Candidate],
    per_category: int = PER_CATEGORY,
    second_pass_per_category: int = SECOND_PASS_PER_CATEGORY,
    second_pass_size: int = SECOND_PASS_SIZE,
) -> tuple[list[Candidate], list[Candidate]]:
    """The sample and its second-pass subset, both deterministic for a given pool."""
    rng = random.Random(SEED)  # noqa: S311 (reproducible sampling, not security)
    chosen: list[Candidate] = []
    seen: set[str] = set()
    for category in CATEGORIES:
        stratum = [c for c in pool if c["stratum"] == category]
        rng.shuffle(stratum)
        taken = 0
        for candidate in stratum:
            if taken == per_category:
                break
            key = normalise(candidate["ticket"])
            if key in seen:
                continue
            seen.add(key)
            chosen.append(candidate)
            taken += 1
        if taken < per_category:
            raise ValueError(f"{category}: only {taken} distinct tickets, {per_category} needed")

    rng2 = random.Random(SECOND_PASS_SEED)  # noqa: S311
    shuffled: dict[str, list[Candidate]] = {}
    for category in CATEGORIES:
        members = sorted((c for c in chosen if c["stratum"] == category), key=_id)
        rng2.shuffle(members)
        shuffled[category] = members
    second = [c for cat in CATEGORIES for c in shuffled[cat][:second_pass_per_category]]
    extra = second_pass_size - len(second)
    for category in rng2.sample(CATEGORIES, extra):
        second.append(shuffled[category][second_pass_per_category])
    return chosen, second


def _id(candidate: Candidate) -> int:
    return int(candidate["convo_id"])


def keyed(items: list[Candidate], seed: int, prefix: str) -> list[tuple[str, Candidate]]:
    order = sorted(items, key=_id)
    random.Random(seed).shuffle(order)  # noqa: S311
    return [(f"{prefix}-{i:03d}", c) for i, c in enumerate(order, start=1)]


def sample_rows(
    pass1: list[tuple[str, Candidate]], pass2: list[tuple[str, Candidate]]
) -> list[dict[str, object]]:
    second = {c["convo_id"]: key for key, c in pass2}
    rows = [
        {
            "convo_id": c["convo_id"],
            "split": c["split"],
            "stratum": c["stratum"],
            "pass1_key": key,
            "pass2_key": second.get(c["convo_id"], ""),
        }
        for key, c in pass1
    ]
    return sorted(rows, key=lambda r: int(str(r["convo_id"])))


def batch_script(
    sample_bytes: bytes, pass_no: int, items: list[tuple[str, Candidate]], guide: str
) -> str:
    """The git-ignored file the labelling page loads: only keys and ticket text."""
    batch = {
        "batch_id": batch_id(sample_bytes, pass_no),
        "pass": pass_no,
        "guide": guide,
        "categories": list(CATEGORIES),
        "sentiments": list(SENTIMENTS),
        "items": [{"key": key, "text": c["ticket"]} for key, c in items],
    }
    payload = json.dumps(batch, ensure_ascii=False, indent=1)
    # "</" cannot end a script element early when the file is inlined or viewed.
    return f"window.GOLD_BATCH = {payload.replace('</', '<\\/')};\n"


def build(
    data: dict[str, list[dict[str, Any]]],
    sample_path: Path = SAMPLE_PATH,
    labelling_dir: Path = LABELLING_DIR,
    guide_path: Path = GUIDE_PATH,
    log: Callable[[str], None] = print,
) -> None:
    chosen, second = draw(candidates(data))
    pass1 = keyed(chosen, PASS1_ORDER_SEED, "p1")
    pass2 = keyed(second, PASS2_ORDER_SEED, "p2")
    rows = sample_rows(pass1, pass2)

    new = csv_bytes(SAMPLE_COLUMNS, rows)
    if sample_path.exists() and sample_path.read_bytes() != new:
        raise RuntimeError(
            f"{sample_path} differs from a fresh draw: the data or the code changed. "
            "The gold sample is fixed once committed; investigate before overwriting."
        )
    sample_path.parent.mkdir(parents=True, exist_ok=True)
    sample_path.write_bytes(new)

    guide = guide_path.read_text(encoding="utf-8")
    for pass_no, items in ((1, pass1), (2, pass2)):
        path = batch_path(pass_no, labelling_dir)
        path.write_text(batch_script(new, pass_no, items, guide), encoding="utf-8")
        log(f"wrote {path} ({len(items)} tickets)")
    log(f"sample: {sample_path} ({len(rows)} conversations, {len(pass2)} in the second pass)")


def main(raw_dir: Path = RAW_DIR) -> int:
    build(load_d7(raw_dir))
    return 0
