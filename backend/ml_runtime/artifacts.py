"""Model artifacts: the committed lock, local layout and the checked loader.

``models.lock.json`` (committed, reviewed) names each model version, the release it is published
in, and the sha256 of its two files. Model files are pickles, and loading a pickle runs code, so
``load`` hashes the bytes it is about to unpickle and refuses anything that differs from the
lock. It also refuses an artifact built for another ``prepare`` version or another
scikit-learn version, or whose classes differ from its metadata.

Local layout (same as ml/artifacts/, git-ignored): ``<models_dir>/<version>/model.joblib`` and
``metadata.json``. ``python -m ml_runtime.fetch`` fills it.

A pretrained model used as published (the embedder, P6-T1) has no ``metadata.json``: its lock
entry names its own files, fetched from the publisher at a pinned revision (``urls``), and says
how it is used in ``config``. Its files are hashed just the same.
"""

import hashlib
import io
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import joblib
import sklearn

from .text import PREPROCESS_VERSION

LOCK_PATH = Path(__file__).with_name("models.lock.json")
REPO_ROOT = Path(__file__).resolve().parents[2]
MODEL_FILE = "model.joblib"
METADATA_FILE = "metadata.json"
FILES = (MODEL_FILE, METADATA_FILE)  # a model trained here
ONNX_FILE = "model.onnx"  # a pretrained model used as published


class ArtifactError(ValueError):
    """An artifact is missing, altered, or built for a different runtime."""


@dataclass(frozen=True)
class ModelSpec:
    task: str  # ml_models.task: classification | sentiment
    name: str
    version: str
    sha256: dict[str, str]  # file name -> sha256
    bytes: dict[str, int]  # file name -> size
    url: dict[str, str]  # file name -> release asset URL
    dataset_ref: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)  # copied from the evaluation report
    config: dict[str, Any] = field(default_factory=dict)  # how a pretrained model is used

    @property
    def files(self) -> tuple[str, ...]:
        return tuple(self.sha256)

    @property
    def model_file(self) -> str:
        """The file the registry row's ``artifact_uri`` and ``sha256`` describe."""
        return MODEL_FILE if MODEL_FILE in self.sha256 else ONNX_FILE

    @property
    def trained_here(self) -> bool:
        return METADATA_FILE in self.sha256


def default_models_dir() -> Path:
    return Path(os.environ.get("RESOLVEAI_MODELS_DIR", REPO_ROOT / "models"))


def read_lock(path: Path = LOCK_PATH) -> list[ModelSpec]:
    lock = json.loads(path.read_text(encoding="utf-8"))
    base = lock["base_url"].rstrip("/")
    return [
        ModelSpec(
            task=entry["task"],
            name=entry["name"],
            version=entry["version"],
            sha256=entry["sha256"],
            bytes=entry["bytes"],
            url=entry.get("urls") or {f: f"{base}/{entry['version']}.{f}" for f in entry["sha256"]},
            dataset_ref=entry["dataset_ref"],
            metrics=entry["metrics"],
            config=entry.get("config", {}),
        )
        for entry in lock["models"]
    ]


def spec_for(task: str, path: Path = LOCK_PATH) -> ModelSpec:
    matches = [spec for spec in read_lock(path) if spec.task == task]
    if len(matches) != 1:
        raise ArtifactError(f"models.lock.json: expected one {task} model, found {len(matches)}")
    return matches[0]


def spec_for_version(version: str, path: Path = LOCK_PATH) -> ModelSpec:
    """The lock entry of one version: only versions in the lock can be loaded."""
    for spec in read_lock(path):
        if spec.version == version:
            return spec
    raise ArtifactError(f"{version} is not in models.lock.json, so it cannot be loaded")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_checked(spec: ModelSpec, models_dir: Path, file: str) -> bytes:
    path = models_dir / spec.version / file
    if not path.is_file():
        raise ArtifactError(f"{path} is missing; run `python -m ml_runtime.fetch`")
    data = path.read_bytes()
    if sha256(data) != spec.sha256[file]:
        raise ArtifactError(f"{path}: sha256 differs from models.lock.json; not loaded")
    return data


def checked_path(spec: ModelSpec, models_dir: Path, file: str) -> Path:
    """The file's path, after checking its sha256 while streaming it (nothing kept in memory).

    For loaders that read the file themselves (ONNX Runtime): loading a large model from a Python
    bytes object leaves the buffer's memory with the process (P13: +83 MiB for the embedder).
    """
    path = models_dir / spec.version / file
    if not path.is_file():
        raise ArtifactError(f"{path} is missing; run `python -m ml_runtime.fetch`")
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    if digest.hexdigest() != spec.sha256[file]:
        raise ArtifactError(f"{path}: sha256 differs from models.lock.json; not loaded")
    return path


def read_metadata(spec: ModelSpec, models_dir: Path) -> dict[str, Any]:
    metadata: dict[str, Any] = json.loads(read_checked(spec, models_dir, METADATA_FILE))
    return metadata


def check_files(spec: ModelSpec, models_dir: Path) -> dict[str, Any]:
    """Hash every file of one version; returns its metadata (empty for a pretrained model)."""
    if spec.trained_here:
        return read_metadata(spec, models_dir)
    for file in spec.files:
        read_checked(spec, models_dir, file)
    return {}


def load(spec: ModelSpec, models_dir: Path) -> tuple[Any, dict[str, Any]]:
    """The model and its metadata, after every check; the checked bytes are what is unpickled."""
    metadata = read_metadata(spec, models_dir)
    if metadata["artifact"]["sha256"] != spec.sha256[MODEL_FILE]:
        raise ArtifactError(f"{spec.version}: metadata.json describes a different model file")
    if metadata["preprocess_version"] != PREPROCESS_VERSION:
        raise ArtifactError(
            f"{spec.version}: trained with prepare() v{metadata['preprocess_version']}, "
            f"runtime has v{PREPROCESS_VERSION}"
        )
    trained_with = metadata["environment"]["scikit_learn"]
    if trained_with != sklearn.__version__:
        raise ArtifactError(
            f"{spec.version}: built with scikit-learn {trained_with}, "
            f"runtime has {sklearn.__version__}"
        )
    data = read_checked(spec, models_dir, MODEL_FILE)
    model = joblib.load(io.BytesIO(data))
    if sorted(map(str, model.classes_)) != sorted(metadata["classes"]):
        raise ArtifactError(f"{spec.version}: model classes differ from metadata.json")
    return model, metadata
