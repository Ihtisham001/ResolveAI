"""Model artifacts: joblib pipeline + metadata.json, and CPU deployment measurements.

Artifacts go to ml/artifacts/<version>/ (git-ignored). ``load`` checks the sha256 recorded in
metadata.json before unpickling: joblib files run code when loaded, so only an artifact whose
hash matches its metadata (and that we built) may be loaded. P5-T7 must do the same.
"""

import hashlib
import json
import platform
import resource
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import scipy
import sklearn

from ..data.sources import ML_ROOT
from ..preprocess.text import prepare

ARTIFACTS_DIR = ML_ROOT / "artifacts"
FIXTURES = ML_ROOT / "tests" / "fixtures"
MODEL_FILE = "model.joblib"
METADATA_FILE = "metadata.json"


class ArtifactError(ValueError):
    pass


def environment() -> dict[str, str]:
    return {
        "python": platform.python_version(),
        "scikit_learn": sklearn.__version__,
        "numpy": np.__version__,
        "scipy": scipy.__version__,
        "joblib": joblib.__version__,
        "platform": platform.platform(),
        "machine": platform.machine(),
    }


def save(model: Any, metadata: dict[str, Any], directory: Path) -> dict[str, Any]:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / MODEL_FILE
    joblib.dump(model, path, compress=3)
    data = path.read_bytes()
    metadata = metadata | {
        "artifact": {
            "file": MODEL_FILE,
            "sha256": hashlib.sha256(data).hexdigest(),
            "bytes": len(data),
        }
    }
    (directory / METADATA_FILE).write_text(
        json.dumps(metadata, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return metadata


def read_metadata(directory: Path) -> dict[str, Any]:
    return json.loads((directory / METADATA_FILE).read_text(encoding="utf-8"))


def load(directory: Path) -> tuple[Any, dict[str, Any]]:
    metadata = read_metadata(directory)
    data = (directory / MODEL_FILE).read_bytes()
    if hashlib.sha256(data).hexdigest() != metadata["artifact"]["sha256"]:
        raise ArtifactError(f"{directory}: model.joblib does not match its metadata")
    return joblib.load(directory / MODEL_FILE), metadata


def bench_texts() -> list[str]:
    """Raw inputs for latency: the committed fixtures (our own text; no dataset needed)."""
    golden = json.loads((FIXTURES / "preprocess_golden.json").read_text(encoding="utf-8"))
    behaviour = json.loads((FIXTURES / "classifier_behaviour.json").read_text(encoding="utf-8"))
    return [c["input"] for c in golden["cases"]] + [c["text"] for c in behaviour["cases"]]


def _rss_bytes() -> int:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak if sys.platform == "darwin" else peak * 1024  # Linux reports KiB


def bench(directory: Path, calls: int = 1000) -> dict[str, Any]:
    """Run in a fresh process (see ``bench_in_subprocess``) so memory figures are its own."""
    before = _rss_bytes()
    start = time.perf_counter()
    model, _ = load(directory)
    load_s = time.perf_counter() - start
    texts = bench_texts()
    for text in texts[:20]:  # warm-up
        model.predict_proba([prepare(text)])
    timings = []
    for i in range(calls):
        text = texts[i % len(texts)]
        t0 = time.perf_counter()
        model.predict_proba([prepare(text)])
        timings.append((time.perf_counter() - t0) * 1000)
    timings.sort()
    batch = [prepare(t) for t in texts] * 10
    t0 = time.perf_counter()
    model.predict_proba(batch)
    batch_ms = (time.perf_counter() - t0) * 1000
    return {
        "load_s": load_s,
        "single_ms_p50": statistics.median(timings),
        "single_ms_p95": timings[int(0.95 * len(timings)) - 1],
        "single_ms_max": timings[-1],
        "calls": calls,
        "batch_tickets": len(batch),
        "batch_ms_per_ticket": batch_ms / len(batch),
        "peak_rss_mb_before_load": before / 2**20,
        "peak_rss_mb": _rss_bytes() / 2**20,
        "measures": "prepare() + predict_proba, one ticket per call, one CPU thread",
    }


def bench_in_subprocess(directory: Path) -> dict[str, Any]:
    out = subprocess.run(  # noqa: S603 - our own module, fixed arguments
        [sys.executable, "-m", "resolveai_ml.classifier", "bench", str(directory)],
        check=True,
        capture_output=True,
        text=True,
        env={"OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "PATH": "/usr/bin:/bin"},
    )
    return json.loads(out.stdout)
