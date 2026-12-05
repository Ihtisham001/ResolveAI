"""Reading D8 GoEmotions files (P5-T6): ``train.tsv`` / ``test.tsv`` and ``emotions.txt``.

The TSV files have no header; each line is ``text<TAB>label ids<TAB>comment id``, the ids
comma-separated indexes into ``emotions.txt`` (one emotion per line). Only examples on which at
least two raters agreed are in these files (the dataset's README).
"""

import csv
from pathlib import Path
from typing import NamedTuple


class Example(NamedTuple):
    text: str
    labels: tuple[int, ...]
    id: str


def read_emotions(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").split()


def read_examples(path: Path) -> list[Example]:
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.reader(handle, delimiter="\t"))
    out = []
    for number, row in enumerate(rows, start=1):
        if len(row) != 3:
            raise ValueError(f"{path.name} line {number}: expected 3 fields, got {len(row)}")
        out.append(Example(row[0], tuple(int(i) for i in row[1].split(",")), row[2]))
    return out
