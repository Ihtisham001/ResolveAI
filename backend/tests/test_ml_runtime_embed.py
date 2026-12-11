"""Embedder runtime (P6-T1): checked loading and parity with the PyTorch reference.

The parity test needs the fetched embedder (``python -m ml_runtime.fetch``); without it it skips,
unless RESOLVEAI_REQUIRE_MODELS=1 (CI), where a missing model is a failure. The fixture is
written by ``python -m resolveai_ml.embedder.fixture`` (ml/).
"""

import json
import os
import shutil
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from ml_runtime import ArtifactError, artifacts
from ml_runtime.embed import TOKENIZER_FILE, Embedder

PARITY = Path(__file__).parent / "fixtures" / "embedder_parity.json"
SPEC = artifacts.spec_for("embedding")


def _released() -> Embedder:
    try:
        return Embedder.load()
    except ArtifactError as error:
        if os.environ.get("RESOLVEAI_REQUIRE_MODELS") == "1":
            raise
        pytest.skip(f"embedder not fetched ({error})")


def test_embeddings_match_the_pytorch_reference() -> None:
    fixture = json.loads(PARITY.read_text(encoding="utf-8"))
    assert fixture["version"] == SPEC.version
    assert fixture["revision"] == SPEC.config["revision"]
    embedder = _released()
    rows = fixture["rows"]
    vectors = embedder.embed([r["text"] for r in rows])
    assert vectors.shape == (len(rows), SPEC.config["dimension"])
    assert vectors.dtype == np.float32
    np.testing.assert_allclose(np.linalg.norm(vectors, axis=1), 1.0, atol=1e-5)
    np.testing.assert_allclose(
        vectors, [r["embedding"] for r in rows], rtol=0, atol=fixture["tolerance"]
    )
    for pair in fixture["pairs"]:
        anchor = vectors[pair["anchor"]]
        assert anchor @ vectors[pair["closer"]] > anchor @ vectors[pair["farther"]], pair


def test_batches_give_the_same_vectors_as_one_call() -> None:
    embedder = _released()
    texts = [r["text"] for r in json.loads(PARITY.read_text(encoding="utf-8"))["rows"]]
    together = embedder.embed(texts)
    alone = np.concatenate([embedder.embed([t]) for t in texts])  # no padding effects
    np.testing.assert_allclose(together, alone, rtol=0, atol=1e-5)
    assert embedder.embed([]).shape == (0, SPEC.config["dimension"])


def _copy(tmp_path: Path) -> Path:
    source = artifacts.default_models_dir() / SPEC.version
    if not all((source / f).is_file() for f in SPEC.files):
        if os.environ.get("RESOLVEAI_REQUIRE_MODELS") == "1":
            raise AssertionError(f"{source} is missing")
        pytest.skip("embedder not fetched")
    shutil.copytree(source, tmp_path / SPEC.version)
    return tmp_path


def test_altered_tokenizer_is_not_loaded(tmp_path: Path) -> None:
    directory = _copy(tmp_path)
    path = directory / SPEC.version / TOKENIZER_FILE
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(ArtifactError, match="sha256 differs"):
        Embedder.from_spec(SPEC, directory)


def test_altered_onnx_graph_is_not_loaded(tmp_path: Path) -> None:
    # The graph is loaded from its path (P13, memory) after a streamed sha256 check.
    directory = _copy(tmp_path)
    path = directory / SPEC.version / artifacts.ONNX_FILE
    path.write_bytes(path.read_bytes() + b"\0")
    with pytest.raises(ArtifactError, match="sha256 differs"):
        Embedder.from_spec(SPEC, directory)


def test_one_embedder_per_version_is_shared_in_a_process(tmp_path: Path) -> None:
    """The API's query embedder and the inline jobs share one ~125 MiB instance (P13)."""
    from types import SimpleNamespace

    from app.modules.similarity.service import load_embedder

    directory = _copy(tmp_path)
    row = SimpleNamespace(version=SPEC.version, task=SPEC.task, sha256=SPEC.sha256[SPEC.model_file])
    first = load_embedder(row, directory)  # type: ignore[arg-type]
    assert load_embedder(row, directory) is first  # type: ignore[arg-type]
    vector = first.embed(["refund my order"])[0]
    assert len(vector) == first.info.dimension


def test_missing_embedder_says_how_to_fetch(tmp_path: Path) -> None:
    with pytest.raises(ArtifactError, match=r"ml_runtime\.fetch"):
        Embedder.from_spec(SPEC, tmp_path)


def test_config_the_runtime_cannot_honour_is_refused(tmp_path: Path) -> None:
    for config in ({**SPEC.config, "pooling": "cls"}, {**SPEC.config, "normalize": False}):
        with pytest.raises(ArtifactError, match="mean pooling"):
            Embedder.from_spec(replace(SPEC, config=config), tmp_path)


def test_graph_of_another_dimension_is_refused(tmp_path: Path) -> None:
    directory = _copy(tmp_path)
    with pytest.raises(ArtifactError, match="ONNX graph differs"):
        Embedder.from_spec(replace(SPEC, config={**SPEC.config, "dimension": 768}), directory)
