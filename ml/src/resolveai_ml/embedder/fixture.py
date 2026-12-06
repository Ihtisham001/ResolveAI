"""Write the embedder parity fixture the backend runtime is tested against (P6-T1).

    uv run --group embedder python -m resolveai_ml.embedder.fixture

Reads the embedding entry of backend/ml_runtime/models.lock.json, downloads its files from the
publisher at the pinned revision and checks their sha256 against the lock. It then embeds the
fixed texts below with the original PyTorch weights (transformers, mean pooling + L2 norm, as
sentence-transformers does) and with the lock's ONNX file. Both must agree to ``CHECK_TOLERANCE``
before anything is written. backend/tests/test_ml_runtime_embed.py asserts that ``ml_runtime``
gives the PyTorch vectors to ``CHECK_TOLERANCE``.

The texts are written for this fixture (no dataset text). The similarity ordering recorded for
``PAIRS`` is the reference model's own, a regression guard, not an evaluation (that is P6-T2).
"""

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np
import onnxruntime as ort
import torch
from huggingface_hub import hf_hub_download
from transformers import AutoModel, AutoTokenizer

REPO = Path(__file__).resolve().parents[4]
LOCK = REPO / "backend" / "ml_runtime" / "models.lock.json"
OUT = REPO / "backend" / "tests" / "fixtures" / "embedder_parity.json"
CHECK_TOLERANCE = 1e-5  # max absolute difference per vector component
REMOTE = {"model.onnx": "onnx/model.onnx", "tokenizer.json": "tokenizer.json"}

TEXTS = [
    "I was charged twice for the same order.",
    "There is a double payment on my card for one purchase.",
    "How do I reset my password?",
    "I can't log in, the password reset email never arrives.",
    "My refund still has not arrived two weeks after I returned the jacket.",
    "Where is my parcel? Tracking has not changed since Monday.",
    "Please cancel my subscription before the next renewal.",
    "Thanks, that fixed it!",
    "The app crashes every time I open the settings page.",
    "",
    "Ünïcödé café ☕ — order #12345 arrived damaged 🙁",
    " ".join(["The invoice total is wrong and support has not replied."] * 40),  # truncated
]
# (anchor, closer, farther): indexes into TEXTS.
PAIRS = [(0, 1, 2), (2, 3, 6), (4, 5, 7)]


def _entry() -> dict[str, Any]:
    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    (entry,) = [m for m in lock["models"] if m["task"] == "embedding"]
    return entry


def _download(entry: dict[str, Any]) -> dict[str, str]:
    paths = {}
    for local, remote in REMOTE.items():
        path = hf_hub_download(
            entry["config"]["source"], remote, revision=entry["config"]["revision"]
        )
        if hashlib.sha256(Path(path).read_bytes()).hexdigest() != entry["sha256"][local]:
            raise SystemExit(f"{remote}: sha256 differs from models.lock.json")
        paths[local] = path
    return paths


def _torch_vectors(config: dict[str, Any]) -> np.ndarray:
    tokenizer = AutoTokenizer.from_pretrained(config["source"], revision=config["revision"])
    model = AutoModel.from_pretrained(config["source"], revision=config["revision"]).eval()
    batch = tokenizer(
        TEXTS,
        padding=True,
        truncation=True,
        max_length=config["max_seq_length"],
        return_tensors="pt",
    )
    with torch.no_grad():
        tokens = model(**batch).last_hidden_state
    mask = batch["attention_mask"][..., None].float()
    pooled = (tokens * mask).sum(1) / mask.sum(1).clamp(min=1e-9)
    vectors: np.ndarray = torch.nn.functional.normalize(pooled, dim=1).numpy()
    return vectors


def _onnx_vectors(path: str, config: dict[str, Any]) -> np.ndarray:
    tokenizer = AutoTokenizer.from_pretrained(config["source"], revision=config["revision"])
    batch = tokenizer(
        TEXTS,
        padding=True,
        truncation=True,
        max_length=config["max_seq_length"],
        return_tensors="np",
    )
    session = ort.InferenceSession(path, providers=["CPUExecutionProvider"])
    feeds = {i.name: batch[i.name].astype(np.int64) for i in session.get_inputs()}
    (tokens,) = session.run(None, feeds)
    mask = batch["attention_mask"][..., None].astype(np.float32)
    pooled = (tokens * mask).sum(1) / np.maximum(mask.sum(1), 1e-9)
    vectors: np.ndarray = pooled / np.linalg.norm(pooled, axis=1, keepdims=True)
    return vectors


def main() -> None:
    entry = _entry()
    config = entry["config"]
    paths = _download(entry)
    reference = _torch_vectors(config)
    onnx = _onnx_vectors(paths["model.onnx"], config)
    gap = float(np.abs(reference - onnx).max())
    if gap > CHECK_TOLERANCE:
        raise SystemExit(f"ONNX differs from the PyTorch weights by {gap:.2e}")
    pairs = []
    for anchor, closer, farther in PAIRS:
        near = float(reference[anchor] @ reference[closer])
        far = float(reference[anchor] @ reference[farther])
        if near <= far:
            raise SystemExit(f"pair {(anchor, closer, farther)} is not ordered as stated")
        pairs.append({"anchor": anchor, "closer": closer, "farther": farther})
    fixture = {
        "comment": "Written by `python -m resolveai_ml.embedder.fixture` (ml/); do not edit.",
        "version": entry["version"],
        "source": config["source"],
        "revision": config["revision"],
        "tolerance": CHECK_TOLERANCE,
        "onnx_vs_torch_max_abs_diff": gap,
        "pairs": pairs,
        "rows": [
            {"text": text, "embedding": [round(float(x), 7) for x in vector]}
            for text, vector in zip(TEXTS, reference, strict=True)
        ],
    }
    OUT.write_text(json.dumps(fixture, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {OUT.relative_to(REPO)}: {len(TEXTS)} rows, ONNX vs torch max |Δ| {gap:.2e}")


if __name__ == "__main__":
    main()
