"""Sentence embeddings with the pinned ONNX embedder (P6-T1, AI_ML_STRATEGY §3.4, D-06).

``sentence-transformers/all-MiniLM-L6-v2`` (Apache-2.0) at the revision in the lock, run with
onnxruntime and the standalone ``tokenizers`` library: no torch in the backend. Both files are
read through the lock's sha256 check, and the model's input and output shapes are checked
against the lock's ``config`` before anything is embedded.

The vectors are the model's mean-pooled, L2-normalised token embeddings, the same as
sentence-transformers gives (parity: tests/test_ml_runtime_embed.py). Text longer than
``max_seq_length`` tokens is truncated, as there.
"""

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# onnxruntime has a telemetry component that starts on import; ticket text never leaves the host,
# and neither should usage events. The image sets this too (backend/Dockerfile).
os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

from . import artifacts

ort.disable_telemetry_events()

TOKENIZER_FILE = "tokenizer.json"
INPUTS = ("input_ids", "attention_mask", "token_type_ids")
BATCH = 32
PAD = "[PAD]"  # the BERT padding token, not a secret
THREADS = 2  # the worker shares a small host with the API and the database


@dataclass(frozen=True)
class EmbedderInfo:
    version: str
    dimension: int
    max_seq_length: int


class Embedder:
    task = "embedding"

    def __init__(self, session: ort.InferenceSession, tokenizer: Tokenizer, info: EmbedderInfo):
        self._session = session
        self._tokenizer = tokenizer
        self.info = info

    @classmethod
    def load(cls, models_dir: Path | None = None, lock: Path = artifacts.LOCK_PATH) -> "Embedder":
        return cls.from_spec(artifacts.spec_for(cls.task, lock), models_dir)

    @classmethod
    def from_spec(cls, spec: artifacts.ModelSpec, models_dir: Path | None = None) -> "Embedder":
        models_dir = models_dir or artifacts.default_models_dir()
        config: dict[str, Any] = spec.config
        if config.get("pooling") != "mean" or config.get("normalize") is not True:
            raise artifacts.ArtifactError(
                f"{spec.version}: only mean pooling + L2 norm is supported"
            )
        info = EmbedderInfo(spec.version, int(config["dimension"]), int(config["max_seq_length"]))

        tokenizer = Tokenizer.from_str(
            artifacts.read_checked(spec, models_dir, TOKENIZER_FILE).decode("utf-8")
        )
        tokenizer.enable_truncation(info.max_seq_length)
        tokenizer.enable_padding(pad_id=tokenizer.token_to_id(PAD), pad_token=PAD)

        options = ort.SessionOptions()
        options.intra_op_num_threads = THREADS
        options.inter_op_num_threads = 1
        # Memory, not results (P13: the hosted API has 512 MB): without the CPU arena and the
        # memory-pattern planner, inference no longer keeps ~40 MiB of buffers it reserved once.
        options.enable_cpu_mem_arena = False
        options.enable_mem_pattern = False
        session = ort.InferenceSession(
            # From the checked path, not from bytes: the bytes buffer would stay with the process.
            str(artifacts.checked_path(spec, models_dir, artifacts.ONNX_FILE)),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
        names = tuple(i.name for i in session.get_inputs())
        outputs = session.get_outputs()
        if names != INPUTS or len(outputs) != 1 or outputs[0].shape[-1] != info.dimension:
            raise artifacts.ArtifactError(
                f"{spec.version}: ONNX graph differs from the lock config"
            )
        return cls(session, tokenizer, info)

    def count_tokens(self, text: str) -> int:
        """Tokens the model reads for ``text`` (with [CLS] and [SEP]; capped at the maximum)."""
        return len(self._tokenizer.encode(text).ids)

    def embed(self, texts: list[str]) -> np.ndarray:
        """One unit-length float32 row of ``dimension`` values per text."""
        if not texts:
            return np.zeros((0, self.info.dimension), dtype=np.float32)
        return np.concatenate(
            [self._batch(texts[i : i + BATCH]) for i in range(0, len(texts), BATCH)]
        )

    def _batch(self, texts: list[str]) -> np.ndarray:
        encoded = self._tokenizer.encode_batch(texts)
        ids = np.array([e.ids for e in encoded], dtype=np.int64)
        mask = np.array([e.attention_mask for e in encoded], dtype=np.int64)
        (tokens,) = self._session.run(
            None, {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)}
        )
        weights = mask[..., None].astype(np.float32)
        pooled = (tokens * weights).sum(axis=1) / np.maximum(weights.sum(axis=1), 1e-9)
        norms = np.linalg.norm(pooled, axis=1, keepdims=True)
        vectors: np.ndarray = (pooled / np.maximum(norms, 1e-12)).astype(np.float32)
        return vectors
