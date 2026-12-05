"""Pretrained comparison (P5-T6): ``python -m resolveai_ml.sentiment compare``.

Runs ``cardiffnlp/twitter-roberta-base-sentiment-latest`` (CC BY 4.0) at the revision pinned in
``configs.py`` on the GoEmotions test rows, once, on CPU, with no tuning. Offline only: it needs
the optional dependency group (``uv sync --group pretrained``), which the backend never installs.
The weights file is checked against its recorded sha256 before it is loaded. Input is the raw
text with the model card's own preprocessing (user mentions → ``@user``, links → ``http``).
Writes ``ml/reports/sentiment/pretrained.json``; the report shows it next to the trained model.
"""

import hashlib
import json
import re
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import numpy as np

from ..labels import SENTIMENTS
from . import scoring
from .configs import PRETRAINED_BATCH, PRETRAINED_MAX_TOKENS, PRETRAINED_MODEL, PRETRAINED_REVISION
from .data import Row, load
from .train import REPORT_DIR, test_ids_sha256

WEIGHTS_FILE = "pytorch_model.bin"
WEIGHTS_SHA256 = "4d24a3e32a88ed1c4e5b789fc6644e2e767500554e954b27dccf52a8e762cbae"
_USER = re.compile(r"(?<!\w)@\w+")
_LINK = re.compile(r"\bhttps?://\S+")

Scorer = Callable[[list[str]], np.ndarray]  # texts → probabilities in SENTIMENTS order


def card_preprocess(text: str) -> str:
    return _LINK.sub("http", _USER.sub("@user", text))


def load_scorer() -> tuple[Scorer, dict[str, str]]:
    import torch
    import transformers
    from huggingface_hub import hf_hub_download
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    weights = hf_hub_download(PRETRAINED_MODEL, WEIGHTS_FILE, revision=PRETRAINED_REVISION)
    if hashlib.sha256(Path(weights).read_bytes()).hexdigest() != WEIGHTS_SHA256:
        raise RuntimeError(f"{PRETRAINED_MODEL}: weights do not match the recorded sha256")
    tokenizer = AutoTokenizer.from_pretrained(PRETRAINED_MODEL, revision=PRETRAINED_REVISION)
    model = AutoModelForSequenceClassification.from_pretrained(
        PRETRAINED_MODEL, revision=PRETRAINED_REVISION
    ).eval()
    labels = [model.config.id2label[i].lower() for i in range(model.config.num_labels)]
    if sorted(labels) != sorted(SENTIMENTS):
        raise RuntimeError(f"unexpected labels {labels}")
    order = [labels.index(s) for s in SENTIMENTS]

    def score(texts: list[str]) -> np.ndarray:
        out = []
        with torch.no_grad():
            for start in range(0, len(texts), PRETRAINED_BATCH):
                batch = tokenizer(
                    [card_preprocess(t) for t in texts[start : start + PRETRAINED_BATCH]],
                    padding=True,
                    truncation=True,
                    max_length=PRETRAINED_MAX_TOKENS,
                    return_tensors="pt",
                )
                out.append(torch.softmax(model(**batch).logits, dim=-1)[:, order].numpy())
        return np.concatenate(out)

    versions = {"torch": torch.__version__, "transformers": transformers.__version__}
    return score, versions


def compare(test: Sequence[Row], scorer: Scorer, versions: dict[str, str]) -> dict[str, Any]:
    started = time.perf_counter()
    proba = scorer([r["raw"] for r in test])
    seconds = time.perf_counter() - started
    labels = [r["label"] for r in test]
    pred = [SENTIMENTS[i] for i in proba.argmax(axis=1)]
    result = scoring.evaluate(labels, pred, proba)
    result["macro_f1_ci95"] = scoring.bootstrap(labels, pred)
    return {
        "task": "P5-T6",
        "model": PRETRAINED_MODEL,
        "revision": PRETRAINED_REVISION,
        "licence": "CC-BY-4.0",
        "weights_sha256": WEIGHTS_SHA256,
        "input": "raw GoEmotions text with the model card's preprocessing",
        "test_ids_sha256": test_ids_sha256(list(test)),
        "test": result,
        "runtime": {"seconds": seconds, "rows": len(test), "device": "cpu", **versions},
    }


def main(out: Path = REPORT_DIR) -> int:
    from .report import write

    test, _ = load("test")
    scorer, versions = load_scorer()
    result = compare(test, scorer, versions)
    (out / "pretrained.json").write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    stats_path = out / "stats.json"
    if stats_path.exists():
        write(json.loads(stats_path.read_text(encoding="utf-8")), out, result)
    print(f"pretrained test macro-F1 {result['test']['macro_f1']:.3f}; wrote {out}")
    return 0
