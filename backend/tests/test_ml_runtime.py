"""ml_runtime (P5-T7): prepare() contract, checked loading, predictions, parity and metric floors.

The first groups use a tiny model built here, so they always run. The parity and floor tests need
the released models (``python -m ml_runtime.fetch``); without them they skip, unless
RESOLVEAI_REQUIRE_MODELS=1 (the CI ML-runtime job), where a missing model is a failure.
"""

import hashlib
import io
import json
import os
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pytest
import sklearn
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import f1_score
from sklearn.pipeline import Pipeline

from ml_runtime import ArtifactError, Classifier, Sentiment, artifacts, fetch, prepare
from ml_runtime.text import PREPROCESS_VERSION

REPO = Path(__file__).resolve().parents[2]
GOLDEN = REPO / "ml" / "tests" / "fixtures" / "preprocess_golden.json"
PARITY = Path(__file__).with_name("fixtures") / "ml_runtime_parity.json"
# The vectorisers compute in float32, so CPUs differ by ~1e-7 (x86 CI vs arm64 measured 1.8e-7).
# Labels must still be identical: every fixture row's top-two margin is far above this.
TOLERANCE = 1e-5


# ---------------------------------------------------------------- prepare() contract


def test_prepare_matches_the_training_golden_fixture() -> None:
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert golden["preprocess_version"] == PREPROCESS_VERSION
    for case in golden["cases"]:
        assert prepare(case["input"]) == case["expected"], case["input"]


# ---------------------------------------------------------------- a tiny model, built here

TRAIN = {
    "payment_issues": ["i was charged twice", "my card payment failed", "double charge on card"],
    "delivery_issues": ["my parcel is late", "the order never arrived", "where is my delivery"],
    "account_access": ["i cannot log in", "password reset not working", "locked out of account"],
}
VERSION = "clf-test-0"


def _build(directory: Path, **overrides: Any) -> artifacts.ModelSpec:
    texts = [prepare(t) for ts in TRAIN.values() for t in ts]
    labels = [c for c, ts in TRAIN.items() for _ in ts]
    model = Pipeline([("features", TfidfVectorizer()), ("clf", LogisticRegression(C=10.0))])
    model.fit(np.asarray(texts, dtype=object), labels)
    buffer = io.BytesIO()
    joblib.dump(model, buffer, compress=3)
    data = buffer.getvalue()
    metadata = {
        "version": VERSION,
        "classes": sorted(TRAIN),
        "preprocess_version": PREPROCESS_VERSION,
        "environment": {"scikit_learn": sklearn.__version__},
        "artifact": {"file": "model.joblib", "sha256": hashlib.sha256(data).hexdigest()},
    } | overrides
    meta = json.dumps(metadata).encode()
    target = directory / VERSION
    target.mkdir(parents=True)
    (target / "model.joblib").write_bytes(data)
    (target / "metadata.json").write_bytes(meta)
    files = {"model.joblib": data, "metadata.json": meta}
    return artifacts.ModelSpec(
        task="classification",
        name="test",
        version=VERSION,
        sha256={f: hashlib.sha256(b).hexdigest() for f, b in files.items()},
        bytes={f: len(b) for f, b in files.items()},
        url={f: f"https://example.invalid/{VERSION}.{f}" for f in files},
    )


@pytest.fixture
def tiny(tmp_path: Path) -> tuple[artifacts.ModelSpec, Path]:
    return _build(tmp_path), tmp_path


def test_classifier_predicts_label_confidence_top3_and_review_flag(
    tiny: tuple[artifacts.ModelSpec, Path],
) -> None:
    clf = Classifier(*artifacts.load(*tiny))
    pred = clf.predict("I was CHARGED twice on my card!!")
    assert pred is not None
    assert pred.label == "payment_issues"
    assert pred.top_k[0].label == pred.label
    assert len(pred.top_k) == 3
    assert [s.probability for s in pred.top_k] == sorted(
        (s.probability for s in pred.top_k), reverse=True
    )
    assert abs(sum(s.probability for s in pred.top_k) - 1.0) < 1e-9  # 3 classes: all of them
    assert pred.confidence == pred.top_k[0].probability
    assert pred.needs_review == (pred.confidence < 0.60)
    assert clf.predict("I was charged twice", threshold=1.0).needs_review  # type: ignore[union-attr]
    assert not clf.predict("I was charged twice", threshold=0.0).needs_review  # type: ignore[union-attr]
    assert clf.version == VERSION


def test_text_with_no_words_gets_no_prediction(tiny: tuple[artifacts.ModelSpec, Path]) -> None:
    clf = Classifier(*artifacts.load(*tiny))
    out = clf.predict_many(["", "   ", "<PII> 1234567890 !!", "my parcel is late"])
    assert out[:3] == [None, None, None]
    assert out[3] is not None and out[3].label == "delivery_issues"
    assert clf.predict_many([]) == []


def test_sentiment_reports_label_confidence_and_polarity(tmp_path: Path) -> None:
    texts = ["this is awful", "i hate it", "it is fine", "ok then", "i love it", "great work"]
    labels = ["negative", "negative", "neutral", "neutral", "positive", "positive"]
    model = Pipeline([("features", TfidfVectorizer()), ("clf", LogisticRegression(C=10.0))])
    model.fit(np.asarray([prepare(t) for t in texts], dtype=object), labels)
    pred = Sentiment(model, {"version": "sent-test-0"}).predict("I love it, great")
    assert pred is not None
    assert pred.label == "positive"
    assert set(pred.probabilities) == {"negative", "neutral", "positive"}
    assert pred.confidence == max(pred.probabilities.values())
    p = pred.probabilities
    assert pred.polarity == pytest.approx(p["positive"] - p["negative"])
    assert Sentiment(model, {"version": "x"}).predict("<PII>") is None


# ---------------------------------------------------------------- the loader refuses


def test_altered_model_file_is_not_loaded(tiny: tuple[artifacts.ModelSpec, Path]) -> None:
    spec, directory = tiny
    path = directory / VERSION / "model.joblib"
    path.write_bytes(path.read_bytes() + b"\0")
    with pytest.raises(ArtifactError, match="sha256 differs"):
        artifacts.load(spec, directory)


def test_altered_metadata_is_not_loaded(tiny: tuple[artifacts.ModelSpec, Path]) -> None:
    spec, directory = tiny
    path = directory / VERSION / "metadata.json"
    path.write_text(path.read_text().replace(VERSION, "other"))
    with pytest.raises(ArtifactError, match="sha256 differs"):
        artifacts.load(spec, directory)


def test_missing_model_says_how_to_fetch(tmp_path: Path) -> None:
    spec = _build(tmp_path / "elsewhere")
    with pytest.raises(ArtifactError, match=r"missing; run `python -m ml_runtime.fetch`"):
        artifacts.load(spec, tmp_path)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"preprocess_version": "0"}, r"prepare\(\) v0"),
        ({"environment": {"scikit_learn": "0.0.1"}}, "scikit-learn 0.0.1"),
        ({"classes": ["a", "b", "c"]}, "classes differ"),
        ({"artifact": {"sha256": "0" * 64}}, "different model file"),
    ],
)
def test_artifact_for_another_runtime_is_refused(
    tmp_path: Path, overrides: dict[str, Any], message: str
) -> None:
    spec = _build(tmp_path, **overrides)  # the lock matches these files: only metadata checks
    with pytest.raises(ArtifactError, match=message):
        artifacts.load(spec, tmp_path)


# ---------------------------------------------------------------- fetch


def test_fetch_copies_checked_files_and_refuses_others(
    tiny: tuple[artifacts.ModelSpec, Path], tmp_path: Path
) -> None:
    spec, source = tiny
    dest = tmp_path / "dest"
    assert fetch.fetch(spec, dest, from_dir=source) == [
        f"{VERSION}/model.joblib",
        f"{VERSION}/metadata.json",
    ]
    assert fetch.fetch(spec, dest, from_dir=source) == []  # already in place
    Classifier(*artifacts.load(spec, dest))

    (dest / VERSION / "model.joblib").write_bytes(b"replaced")
    (source / VERSION / "model.joblib").write_bytes(b"also wrong")
    with pytest.raises(ValueError, match="sha256 differs"):
        fetch.fetch(spec, dest, from_dir=source)
    assert (dest / VERSION / "model.joblib").read_bytes() == b"replaced"  # nothing moved in


def test_fetch_refuses_plain_http() -> None:
    with pytest.raises(ValueError, match="non-https"):
        fetch._download("http://example.invalid/model.joblib")


def test_lock_names_one_model_per_task_with_pinned_urls() -> None:
    specs = artifacts.read_lock()
    assert sorted(s.task for s in specs) == ["classification", "embedding", "sentiment"]
    for spec in specs:
        assert set(spec.bytes) == set(spec.sha256)
        if spec.trained_here:  # our own release
            assert set(spec.sha256) == set(artifacts.FILES)
            assert all(url.startswith("https://github.com/") for url in spec.url.values())
        else:  # the publisher's files at the pinned revision
            assert set(spec.sha256) == {artifacts.ONNX_FILE, "tokenizer.json"}
            revision = spec.config["revision"]
            assert len(revision) == 40
            assert all(
                url.startswith(
                    f"https://huggingface.co/{spec.config['source']}/resolve/{revision}/"
                )
                for url in spec.url.values()
            )


# Where each lock metrics block comes from in its report (the registry copies them into ml_models).
REPORT_SOURCES = {
    "abcd_dev_test": ("results", "R2", "abcd", "all"),
    "banking77_test_mapped": ("results", "R2", "banking77", "all"),
    "goemotions_test": ("cells", "S3", "test"),
}


def test_lock_metrics_match_the_evaluation_reports() -> None:
    for spec in artifacts.read_lock():
        assert spec.dataset_ref
        if not spec.trained_here:  # the embedder is evaluated in P6-T2
            assert spec.metrics == {}
            continue
        report = json.loads((REPO / spec.metrics["report"]).read_text(encoding="utf-8"))
        blocks = {k: v for k, v in spec.metrics.items() if k != "report"}
        assert blocks
        for name, block in blocks.items():
            source: Any = report
            for key in REPORT_SOURCES[name]:
                source = source[key]
            for field in ("n", "macro_f1", "macro_f1_ci95", "accuracy"):
                assert block[field] == source[field], (spec.version, name, field)


# ---------------------------------------------------------------- released models


def _released(task: str) -> Any:
    try:
        return (Classifier if task == "classification" else Sentiment).from_lock()
    except ArtifactError as error:
        if os.environ.get("RESOLVEAI_REQUIRE_MODELS") == "1":
            raise
        pytest.skip(f"released models not fetched ({error})")


@pytest.mark.parametrize("task", ["classification", "sentiment"])
def test_runtime_matches_offline_pipeline_and_stays_above_floor(task: str) -> None:
    fixture = json.loads(PARITY.read_text(encoding="utf-8"))
    assert fixture["preprocess_version"] == PREPROCESS_VERSION
    expected = fixture[task]
    model = _released(task)
    assert model.version == expected["version"]
    assert list(model.classes) == expected["classes"]
    for name, result in expected["sets"].items():
        rows = result["rows"]
        keep, proba = model._proba([r["text"] for r in rows])
        assert keep == list(range(len(rows))), name
        margins = [np.diff(sorted(r["proba"])[-2:])[0] for r in rows]
        assert min(margins) > 2 * TOLERANCE, f"{name}: a near-tie makes the label check unsound"
        np.testing.assert_allclose(proba, [r["proba"] for r in rows], rtol=0, atol=TOLERANCE)
        preds = model.predict_many([r["text"] for r in rows])
        labels = [r["label"] for r in rows]
        predicted = [p.label for p in preds]
        assert predicted == [expected["classes"][int(np.argmax(r["proba"]))] for r in rows]
        macro = float(f1_score(labels, predicted, labels=sorted(set(labels)), average="macro"))
        assert macro == pytest.approx(result["macro_f1"], abs=1e-12), name
        assert macro >= result["floor"], f"{task} {name}: macro-F1 {macro:.3f} below floor"
