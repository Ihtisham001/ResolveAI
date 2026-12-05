"""Datasets this project acquires, pinned to an exact upstream revision (P5-T1).

Only datasets approved for use are listed here. The licence findings for every candidate,
including those not acquired (D2-D6), are recorded in ml/data/LICENSES.md.

Expected checksums are not kept here: they live in ml/data/manifest.json, written once with
``--pin`` from the downloaded file and committed, so every later download is verified against it.
"""

from dataclasses import dataclass
from pathlib import Path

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
    expected_columns: tuple[str, ...]


_BITEXT_REPO = "bitext/Bitext-customer-support-llm-chatbot-training-dataset"
_BITEXT_REVISION = "430d1a89bd93bd1fa23c16f29dd53e73f0087443"
_BITEXT_FILE = "Bitext_Sample_Customer_Support_Training_Dataset_27K_responses-v11.csv"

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
}
