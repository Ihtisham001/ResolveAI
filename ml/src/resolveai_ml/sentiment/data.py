"""GoEmotions rows for sentiment (P5-T6).

Each usable row: ``id``, ``raw`` (the original text, for the pretrained model), ``text``
(``prepare``d, for the trained models; the authors' ``[NAME]`` mask becomes ``<PII>`` first, so
it turns into the same entity token as ticket scrubbing), ``label`` (one sentiment) and
``group`` (the prepared text: identical texts stay on one side of a CV fold). Rows whose emotions
are ambiguous or disagree, and rows with no words left, are counted and left out.
"""

from pathlib import Path
from typing import Any

from ..data.goemotions import read_examples
from ..data.sources import RAW_DIR
from ..labels import GOEMOTIONS_EMOTIONS, goemotions_sentiment
from ..preprocess.text import has_words, prepare

Row = dict[str, Any]
SPLITS = ("train", "test")


def to_model_text(raw: str) -> str:
    return prepare(raw.replace("[NAME]", "<PII>"))


def load(split: str, raw_dir: Path = RAW_DIR) -> tuple[list[Row], dict[str, int]]:
    if split not in SPLITS:
        raise ValueError(split)
    rows: list[Row] = []
    counts = {"rows": 0, "no_single_sentiment": 0, "empty": 0}
    for example in read_examples(raw_dir / "D8" / f"{split}.tsv"):
        counts["rows"] += 1
        label = goemotions_sentiment([GOEMOTIONS_EMOTIONS[i] for i in example.labels])
        text = to_model_text(example.text)
        if label is None:
            counts["no_single_sentiment"] += 1
        elif not has_words(text):
            counts["empty"] += 1
        else:
            rows.append(
                {"id": example.id, "raw": example.text, "text": text, "label": label, "group": text}
            )
    return rows, counts
