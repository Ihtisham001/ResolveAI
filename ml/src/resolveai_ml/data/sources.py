"""Datasets this project acquires, pinned to an exact upstream revision (P5-T1).

Only datasets approved for use are listed here. The licence findings for every candidate,
including those not acquired (D2-D5), are recorded in ml/data/LICENSES.md. D6 is evaluation
only: it is never read by preprocessing or training. D8 is for sentiment (P5-T6) only.

Expected checksums are not kept here: they live in ml/data/manifest.json, written once with
``--pin`` from the downloaded file and committed, so every later download is verified against it.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

ML_ROOT = Path(__file__).resolve().parents[3]
DATA_DIR = ML_ROOT / "data"
RAW_DIR = DATA_DIR / "raw"  # git-ignored (/ml/data/* in the repository's .gitignore)
MANIFEST_PATH = DATA_DIR / "manifest.json"


@dataclass(frozen=True)
class SourceFile:
    name: str
    url: str
    max_bytes: int  # refuse anything larger: a guard against a wrong or hostile response


@dataclass(frozen=True)
class Source:
    id: str
    title: str
    homepage: str
    revision: str  # the upstream commit the URLs are pinned to
    licence: str  # SPDX identifier
    licence_url: str
    files: tuple[SourceFile, ...]
    # How the files are measured: a CSV with these exact columns, or ABCD's gzipped JSON.
    format: Literal["csv", "abcd-json-gz", "goemotions"] = "csv"
    expected_columns: tuple[str, ...] = ()


_BITEXT_REPO = "bitext/Bitext-customer-support-llm-chatbot-training-dataset"
_BITEXT_REVISION = "430d1a89bd93bd1fa23c16f29dd53e73f0087443"
_BITEXT_FILE = "Bitext_Sample_Customer_Support_Training_Dataset_27K_responses-v11.csv"

_ABCD_REVISION = "6b8700ce67c6b37b062dd7a60abc76d7ef832a97"

_GOEMOTIONS_REVISION = "7951440944924ac61b6e2f9a2a3c715834005c40"  # google-research/google-research
_GOEMOTIONS_RAW = (
    "https://raw.githubusercontent.com/google-research/google-research/"
    f"{_GOEMOTIONS_REVISION}/goemotions/data"
)

# The authors' own CSV (the Hugging Face mirror is Parquet, which would need a new dependency).
_BANKING77_REVISION = "57ec275d8078af65b7731c2a98be812d844a6d6b"
_BANKING77_RAW = (
    f"https://raw.githubusercontent.com/PolyAI-LDN/task-specific-datasets/{_BANKING77_REVISION}"
)

SOURCES: dict[str, Source] = {
    "D1": Source(
        id="D1",
        title="Bitext - Customer Service Tagged Training Dataset for LLM-based Virtual Assistants",
        homepage=f"https://huggingface.co/datasets/{_BITEXT_REPO}",
        revision=_BITEXT_REVISION,
        licence="CDLA-Sharing-1.0",
        licence_url="https://cdla.dev/sharing-1-0/",
        files=(
            SourceFile(
                name=_BITEXT_FILE,
                url=(
                    f"https://huggingface.co/datasets/{_BITEXT_REPO}/resolve/"
                    f"{_BITEXT_REVISION}/{_BITEXT_FILE}"
                ),
                max_bytes=100 * 1024 * 1024,
            ),
        ),
        expected_columns=("flags", "instruction", "category", "intent", "response"),
    ),
    "D7": Source(
        id="D7",
        title="Action-Based Conversations Dataset (ABCD) v1.1",
        homepage="https://github.com/asappresearch/abcd",
        revision=_ABCD_REVISION,
        licence="MIT",
        licence_url=f"https://github.com/asappresearch/abcd/blob/{_ABCD_REVISION}/LICENSE",
        files=(
            SourceFile(
                name="abcd_v1.1.json.gz",
                url=(
                    "https://raw.githubusercontent.com/asappresearch/abcd/"
                    f"{_ABCD_REVISION}/data/abcd_v1.1.json.gz"
                ),
                max_bytes=100 * 1024 * 1024,
            ),
        ),
        format="abcd-json-gz",
    ),
    "D6": Source(
        id="D6",
        title="BANKING77 (test split)",
        homepage="https://github.com/PolyAI-LDN/task-specific-datasets",
        revision=_BANKING77_REVISION,
        licence="CC-BY-4.0",
        licence_url=(
            "https://github.com/PolyAI-LDN/task-specific-datasets/blob/"
            f"{_BANKING77_REVISION}/LICENSE"
        ),
        files=(
            SourceFile(
                name="test.csv",
                url=f"{_BANKING77_RAW}/banking_data/test.csv",
                max_bytes=10 * 1024 * 1024,
            ),
        ),
        expected_columns=("text", "category"),
    ),
    "D8": Source(
        id="D8",
        title="GoEmotions (train and test splits)",
        homepage="https://github.com/google-research/google-research/tree/master/goemotions",
        revision=_GOEMOTIONS_REVISION,
        licence="Apache-2.0",
        licence_url=(
            "https://github.com/google-research/google-research/blob/"
            f"{_GOEMOTIONS_REVISION}/LICENSE"
        ),
        files=tuple(
            SourceFile(name=name, url=f"{_GOEMOTIONS_RAW}/{name}", max_bytes=20 * 1024 * 1024)
            for name in ("emotions.txt", "train.tsv", "test.tsv")
        ),
        format="goemotions",
    ),
}
