"""The three methods compared in P6-T2. Settings are fixed here, before any run; none is tuned.

- ``tfidf``: word 1-2 grams, sublinear TF, min_df 2, fit on ABCD **train** ticket text (no
  labels), cosine similarity. Input: the classifier's prepared text.
- ``minilm``: sentence-transformers/all-MiniLM-L6-v2, the embedder the backend ships (P6-T1),
  the same files and revision as backend/ml_runtime/models.lock.json; mean pooling + L2 norm.
- ``bge-small``: BAAI/bge-small-en-v1.5 at a pinned revision, the repository's own ONNX export;
  CLS pooling + L2 norm as its sentence-transformers config says. No query instruction: BGE adds
  one only for short-query-to-passage retrieval, and ticket-to-ticket matching is symmetric.

Embedders run with onnxruntime (CPU) and ``tokenizers``, as the backend does, on the raw ticket
text. Downloaded files are checked against the sha256 below. Optional parity check against the
PyTorch weights: ``parity``.
"""

import hashlib
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer

os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")

REPO = Path(__file__).resolve().parents[4]
LOCK = REPO / "backend" / "ml_runtime" / "models.lock.json"
BATCH = 32
THREADS = 4
PAD = "[PAD]"  # the BERT padding token, not a secret

TFIDF = {"ngram_range": (1, 2), "sublinear_tf": True, "min_df": 2}


@dataclass(frozen=True)
class OnnxSpec:
    name: str
    source: str
    revision: str
    licence: str
    pooling: str  # "mean" or "cls"
    max_seq_length: int
    sha256: dict[str, str]  # model.onnx, tokenizer.json


def _minilm() -> OnnxSpec:
    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    (entry,) = [m for m in lock["models"] if m["task"] == "embedding"]
    config = entry["config"]
    return OnnxSpec(
        "minilm",
        config["source"],
        config["revision"],
        config["licence"],
        config["pooling"],
        int(config["max_seq_length"]),
        dict(entry["sha256"]),
    )


BGE_SMALL = OnnxSpec(
    "bge-small",
    "BAAI/bge-small-en-v1.5",
    "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a",
    "MIT",
    "cls",
    512,
    {
        "model.onnx": "828e1496d7fabb79cfa4dcd84fa38625c0d3d21da474a00f08db0f559940cf35",
        "tokenizer.json": "d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66",
    },
)
REMOTE = {"model.onnx": "onnx/model.onnx", "tokenizer.json": "tokenizer.json"}


def specs() -> list[OnnxSpec]:
    return [_minilm(), BGE_SMALL]


class Tfidf:
    name = "tfidf"

    def __init__(self, train_texts: list[str]):
        self.vectorizer = TfidfVectorizer(**TFIDF).fit(train_texts)  # type: ignore[arg-type]
        self.info = {
            "fit_on": "ABCD train ticket text (no labels)",
            "fit_rows": len(train_texts),
            "vocabulary": len(self.vectorizer.vocabulary_),
            "settings": {k: list(v) if isinstance(v, tuple) else v for k, v in TFIDF.items()},
        }

    def similarity(self, prepared: list[str], raw: list[str]) -> np.ndarray:
        x = self.vectorizer.transform(prepared)
        return np.asarray((x @ x.T).todense(), dtype=np.float32)


def _download(spec: OnnxSpec) -> dict[str, str]:
    from huggingface_hub import hf_hub_download

    paths = {}
    for local, remote in REMOTE.items():
        path = hf_hub_download(spec.source, remote, revision=spec.revision)
        if hashlib.sha256(Path(path).read_bytes()).hexdigest() != spec.sha256[local]:
            raise SystemExit(f"{spec.source} {remote}: sha256 differs from the pinned value")
        paths[local] = path
    return paths


class Onnx:
    def __init__(self, spec: OnnxSpec):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.spec = spec
        self.name = spec.name
        paths = _download(spec)
        self.tokenizer = Tokenizer.from_file(paths["tokenizer.json"])
        self.tokenizer.enable_truncation(spec.max_seq_length)
        self.tokenizer.enable_padding(pad_id=self.tokenizer.token_to_id(PAD), pad_token=PAD)
        options = ort.SessionOptions()
        options.intra_op_num_threads = THREADS
        self.session = ort.InferenceSession(
            paths["model.onnx"], sess_options=options, providers=["CPUExecutionProvider"]
        )
        self.info: dict[str, Any] = {
            "source": spec.source,
            "revision": spec.revision,
            "licence": spec.licence,
            "pooling": spec.pooling,
            "max_seq_length": spec.max_seq_length,
            "sha256": spec.sha256,
            "onnx_bytes": Path(paths["model.onnx"]).stat().st_size,
        }

    def embed(self, texts: list[str]) -> np.ndarray:
        return np.concatenate(
            [self._batch(texts[i : i + BATCH]) for i in range(0, len(texts), BATCH)]
        )

    def _batch(self, texts: list[str]) -> np.ndarray:
        encoded = self.tokenizer.encode_batch(texts)
        ids = np.array([e.ids for e in encoded], dtype=np.int64)
        mask = np.array([e.attention_mask for e in encoded], dtype=np.int64)
        (tokens,) = self.session.run(
            None, {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)}
        )
        return pool(tokens, mask, self.spec.pooling)

    def similarity(self, prepared: list[str], raw: list[str]) -> np.ndarray:
        start = time.perf_counter()
        vectors = self.embed(raw)
        self.info.setdefault("ms_per_text", {})[str(len(raw))] = round(
            1000 * (time.perf_counter() - start) / len(raw), 2
        )
        return vectors @ vectors.T


def pool(tokens: np.ndarray, mask: np.ndarray, pooling: str) -> np.ndarray:
    if pooling == "cls":
        pooled = tokens[:, 0, :]
    else:
        weights = mask[..., None].astype(np.float32)
        pooled = (tokens * weights).sum(axis=1) / np.maximum(weights.sum(axis=1), 1e-9)
    norms = np.linalg.norm(pooled, axis=1, keepdims=True)
    return (pooled / np.maximum(norms, 1e-12)).astype(np.float32)


def parity(encoder: Onnx, texts: list[str]) -> float:
    """Max |ONNX - PyTorch| over ``texts`` (needs the ``embedder`` dependency group)."""
    import torch
    from transformers import AutoModel, AutoTokenizer

    spec = encoder.spec
    tokenizer = AutoTokenizer.from_pretrained(spec.source, revision=spec.revision)
    model = AutoModel.from_pretrained(spec.source, revision=spec.revision).eval()
    batch = tokenizer(
        texts, padding=True, truncation=True, max_length=spec.max_seq_length, return_tensors="pt"
    )
    with torch.no_grad():
        tokens = model(**batch).last_hidden_state.numpy()
    reference = pool(tokens, batch["attention_mask"].numpy(), spec.pooling)
    return float(np.abs(reference - encoder.embed(texts)).max())
