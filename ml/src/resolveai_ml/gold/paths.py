"""Where the gold-set files live, and how the committed sample is read."""

import csv
import hashlib
import io
from pathlib import Path

from ..data.sources import DATA_DIR, ML_ROOT

GOLD_DIR = DATA_DIR / "gold"  # committed: ids and labels, never ticket text
SAMPLE_PATH = GOLD_DIR / "sample.csv"
LABELLING_DIR = ML_ROOT / "labelling"  # the page and guide are committed; batches are not
GUIDE_PATH = LABELLING_DIR / "GUIDE.md"
REPORT_DIR = ML_ROOT / "reports" / "gold"

SAMPLE_COLUMNS = ("convo_id", "split", "stratum", "pass1_key", "pass2_key")
LABEL_COLUMNS = ("convo_id", "category", "sentiment", "note", "labelled_on")
PASSES = (1, 2)


def labels_path(pass_no: int, gold_dir: Path = GOLD_DIR) -> Path:
    return gold_dir / f"labels-pass{pass_no}.csv"


def batch_path(pass_no: int, labelling_dir: Path = LABELLING_DIR) -> Path:
    return labelling_dir / f"batch-pass{pass_no}.js"


def batch_id(sample_bytes: bytes, pass_no: int) -> str:
    """Ties an export to the exact sample it was labelled from."""
    return f"{hashlib.sha256(sample_bytes).hexdigest()[:12]}-p{pass_no}"


def progress_path(pass_no: int, labelling_dir: Path = LABELLING_DIR) -> Path:
    """Saved by ``gold label`` after every label; export format, no ticket text; git-ignored."""
    return labelling_dir / f"progress-pass{pass_no}.json"


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def csv_bytes(columns: tuple[str, ...], rows: list[dict[str, object]]) -> bytes:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue().encode("utf-8")


def write_csv(path: Path, columns: tuple[str, ...], rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(csv_bytes(columns, rows))
