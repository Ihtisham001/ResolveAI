"""Tests of classifier training (P5-T5) on small synthetic data; no dataset needed.

The last section checks a locally trained artifact and is skipped when there is none (CI).
"""

import hashlib
import json
import random
from pathlib import Path

import numpy as np
import pytest

from resolveai_ml.classifier import artifact, configs, cv, data, metrics, models, report, train
from resolveai_ml.gold.paths import SAMPLE_PATH, read_csv
from resolveai_ml.labels import CATEGORIES, TRAINING_D1, TRAINING_D7
from resolveai_ml.preprocess.text import PREPROCESS_VERSION, prepare

FIXTURES = Path(__file__).parent / "fixtures"
BEHAVIOUR = json.loads((FIXTURES / "classifier_behaviour.json").read_text(encoding="utf-8"))
SRC = Path(data.__file__).parent

WORDS = {
    "payment_issues": "charged card invoice bill payment",
    "delivery_issues": "package tracking courier shipping arrive",
    "refund_requests": "refund money back returned reimburse",
    "account_access": "password login username account locked",
    "subscription_issues": "membership plan renew subscription premium",
    "general_enquiries": "hours question information enquiry opening",
    "technical_problems": "website crash error search slow",
    "product_complaints": "stain torn colour size faulty",
}
FILLER = ["hi", "please", "help", "me", "with", "this", "today", "thanks", "i", "need"]


def _source_label(source: str, category: str) -> str | None:
    table = TRAINING_D1 if source == "d1" else TRAINING_D7
    return next((k for k, v in table.items() if v == category), None)


def synthetic_rows(per_class: int = 24, seed: int = 0) -> list[data.Row]:
    rng = random.Random(seed)  # noqa: S311 - test data, not security
    rows: list[data.Row] = []
    for source in ("d1", "d7"):
        for category in CATEGORIES:
            label = _source_label(source, category)
            if label is None:  # D1 has no technical/product rows
                continue
            for i in range(per_class):
                words = WORDS[category].split()
                text = " ".join(rng.sample(words, 2) + rng.sample(FILLER, 3))
                n = len(rows)
                rows.append(
                    {
                        "id": f"{source}-{90000 + n:05d}",
                        "source": source,
                        "source_label": label,
                        "label": category,
                        "group": f"g{n // 2:05d}",  # pairs share a group
                        "split": "test" if source == "d1" and i % 5 == 0 else "train",
                        "text": text,
                    }
                )
    return rows


@pytest.fixture(scope="module")
def rows() -> list[data.Row]:
    return synthetic_rows()


@pytest.fixture(scope="module")
def trained(rows: list[data.Row], tmp_path_factory: pytest.TempPathFactory) -> dict:
    out = tmp_path_factory.mktemp("run")
    stats, fitted = train.run(
        rows,
        "0" * 64,
        BEHAVIOUR["cases"],
        n_jobs=1,
        folds_n=3,
        artifacts_dir=out / "art",
        measure=False,
    )
    report.write(stats, out / "report")
    return {"stats": stats, "models": fitted, "out": out}


# --- frozen rule -----------------------------------------------------------------------------


def test_selection_keeps_lr_within_margin() -> None:
    assert configs.select({"C2": 0.90, "C3": 0.91, "C4": 0.919})["selected"] == "C3"
    assert configs.select({"C2": 0.90, "C3": 0.91, "C4": 0.92})["selected"] == "C3"  # = margin


def test_selection_takes_svm_beyond_margin_and_calibrates() -> None:
    result = configs.select({"C2": 0.90, "C3": 0.91, "C4": 0.9201})
    assert result["selected"] == "C4"
    assert result["calibrated"] is True


def test_selection_tie_between_lrs_keeps_smaller_model() -> None:
    assert configs.select({"C2": 0.9, "C3": 0.9, "C4": 0.5})["selected"] == "C2"


def test_matrix_is_the_approved_one() -> None:
    assert list(configs.CONFIGS) == ["C0", "C1", "C2", "C3", "C4"]
    assert configs.ELIGIBLE == ("C2", "C3", "C4")
    assert configs.LR_MARGIN == 0.01
    assert configs.REGIMES == {"R1": ("d1",), "R2": ("d1", "d7")}
    assert len(list(configs.CONFIGS["C3"].points())) == 8
    assert list(configs.CONFIGS["C4"].points()) == [{"C": c} for c in (0.1, 0.3, 1.0, 3.0)]


# --- data boundaries -------------------------------------------------------------------------


def test_regimes_never_contain_d1_heldout(rows: list[data.Row]) -> None:
    held = {r["id"] for r in data.d1_heldout(rows)}
    assert held
    for regime in configs.REGIMES:
        assert not held & {r["id"] for r in data.regime_rows(rows, regime)}
    assert {r["source"] for r in data.regime_rows(rows, "R1")} == {"d1"}


def test_gold_conversation_is_rejected(rows: list[data.Row]) -> None:
    gold = data.gold_ids()
    assert len(gold) == 600
    bad = [*rows, {**rows[-1], "id": sorted(gold)[0]}]
    with pytest.raises(data.DataError, match="gold"):
        data.check_rows(bad, gold)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"split": "test", "source": "d7"}, "ABCD train"),
        ({"label": "refund_requests"}, "training map"),
        ({"label": "nonsense"}, "unknown category"),
        ({"source": "d9"}, "unknown source"),
    ],
)
def test_rows_breaking_a_boundary_are_rejected(
    rows: list[data.Row], change: dict, message: str
) -> None:
    d7_row = next(r for r in rows if r["source"] == "d7" and r["label"] == "payment_issues")
    with pytest.raises(data.DataError, match=message):
        data.check_rows([{**d7_row, **change}], set())


def test_duplicate_ids_are_rejected(rows: list[data.Row]) -> None:
    with pytest.raises(data.DataError, match="duplicate"):
        data.check_rows([rows[0], rows[0]], set())


def _write_inputs(tmp_path: Path, rows: list[data.Row], version: str = PREPROCESS_VERSION):
    blob = "".join(json.dumps(r) + "\n" for r in rows).encode()
    (tmp_path / "train.jsonl").write_bytes(blob)
    stats = {"preprocess_version": version, "output": {"sha256": hashlib.sha256(blob).hexdigest()}}
    (tmp_path / "stats.json").write_text(json.dumps(stats))
    return tmp_path / "train.jsonl", tmp_path / "stats.json"


def test_load_rows_verifies_hash_and_version(tmp_path: Path, rows: list[data.Row]) -> None:
    path, stats = _write_inputs(tmp_path, rows)
    loaded, sha = data.load_rows(path, stats)
    assert loaded == rows and len(sha) == 64
    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(data.DataError, match="does not match"):
        data.load_rows(path, stats)
    path, stats = _write_inputs(tmp_path, rows, version="0")
    with pytest.raises(data.DataError, match="prepare"):
        data.load_rows(path, stats)


def test_training_code_never_reads_gold_labels() -> None:
    """PR 1 must not read gold labels: no module refers to the label files."""
    for module in SRC.glob("*.py"):
        text = module.read_text(encoding="utf-8")
        for forbidden in ("labels_path", "labels-pass", "LABEL_COLUMNS", "pass1", "pass2"):
            assert forbidden not in text, f"{module.name} mentions {forbidden}"
    assert set(read_csv(SAMPLE_PATH)[0]) == {
        "convo_id",
        "split",
        "stratum",
        "pass1_key",
        "pass2_key",
    }  # ids and keys only: no labels


# --- cross-validation ------------------------------------------------------------------------


def test_folds_are_grouped_and_cover_every_row(rows: list[data.Row]) -> None:
    train_rows = data.regime_rows(rows, "R2")
    splits = cv.folds(train_rows, n=3)
    seen = np.concatenate([val for _, val in splits])
    assert sorted(seen.tolist()) == list(range(len(train_rows)))
    for tr, val in splits:
        assert not {train_rows[i]["group"] for i in tr} & {train_rows[i]["group"] for i in val}


def test_grid_is_deterministic(rows: list[data.Row]) -> None:
    train_rows = data.regime_rows(rows, "R2")
    splits = cv.folds(train_rows, n=3)
    a = cv.grid_oof(configs.CONFIGS["C2"], train_rows, splits, n_jobs=1)
    b = cv.grid_oof(configs.CONFIGS["C2"], train_rows, splits, n_jobs=2)
    assert a["points"] == b["points"]
    assert np.array_equal(a["proba"], b["proba"])


def test_calibrated_svm_uses_group_folds_and_gives_probabilities(rows: list[data.Row]) -> None:
    train_rows = data.regime_rows(rows, "R2")
    splits = cv.folds(train_rows, n=3)
    config = configs.CONFIGS["C4"]
    model = models.fit(
        config,
        {"C": 1.0},
        [r["text"] for r in train_rows],
        [r["label"] for r in train_rows],
        splits,
    )
    proba = model.predict_proba(np.asarray(["website crash error please"], dtype=object))
    assert proba.shape == (1, 8) and abs(proba.sum() - 1) < 1e-9
    assert len(model.calibrated_classifiers_) == 1  # ensemble=False: one pipeline
    oof = cv.calibrated_oof(config, {"C": 1.0}, train_rows, splits)
    assert oof.shape == (len(train_rows), 8)
    assert np.allclose(oof.sum(axis=1), 1)


# --- metrics ---------------------------------------------------------------------------------


def test_metrics_match_hand_computed_values() -> None:
    y_true = ["payment_issues"] * 4 + ["refund_requests"] * 2
    y_pred = ["payment_issues"] * 3 + ["refund_requests"] * 3
    result = metrics.evaluate(y_true, y_pred)
    pay, ref = result["per_class"]["payment_issues"], result["per_class"]["refund_requests"]
    assert (pay["precision"], pay["recall"]) == (1.0, 0.75)
    assert ref["precision"] == pytest.approx(2 / 3) and ref["recall"] == 1.0
    f1_pay, f1_ref = 2 * 0.75 / 1.75, 2 * (2 / 3) / (5 / 3)
    assert result["macro_f1"] == pytest.approx((f1_pay + f1_ref) / 2)  # absent classes ignored
    assert result["accuracy"] == pytest.approx(5 / 6)


def test_category_the_model_cannot_predict_counts_as_zero() -> None:
    y_true = ["payment_issues", "technical_problems"]
    y_pred = ["payment_issues", "payment_issues"]
    result = metrics.evaluate(y_true, y_pred)
    assert result["per_class"]["technical_problems"]["f1"] == 0.0
    assert result["macro_f1"] == pytest.approx((2 / 3 + 0) / 2)
    assert result["macro_f1_shared"] == pytest.approx(2 / 3)


def test_coverage_reliability_and_bootstrap() -> None:
    y = ["payment_issues", "refund_requests", "payment_issues", "refund_requests"]
    p = ["payment_issues", "payment_issues", "payment_issues", "refund_requests"]
    conf = np.array([0.9, 0.55, 0.65, 0.95])
    cov = {c["threshold"]: c for c in metrics.coverage(y, p, conf)}
    assert cov[0.6] == {"threshold": 0.6, "coverage": 0.75, "accuracy": 1.0}
    rel = metrics.reliability(y, p, conf)
    assert rel["ece"] == pytest.approx((0.55 + 0.35 + 0.1 + 0.05) / 4)
    ci = metrics.bootstrap_macro_f1(y * 10, p * 10, n=200)
    assert ci == metrics.bootstrap_macro_f1(y * 10, p * 10, n=200) and ci[0] <= ci[1]


# --- end-to-end run on synthetic data --------------------------------------------------------


def test_run_records_selection_before_heldout_and_reports_both_sources(trained: dict) -> None:
    stats = trained["stats"]
    assert stats["selection"]["selected"] in configs.ELIGIBLE
    for key in configs.CONFIGS:
        r2 = stats["cells"][key]["R2"]
        assert {"all", "d1", "d7"} <= set(r2["oof"])
        assert "d1_heldout" in r2 and "d7_probe" in stats["cells"][key]["R1"]
    assert stats["diagnostics"]["refit_identical_probabilities"] is True
    assert stats["data"]["rows"]["d1_heldout"] == len(data.d1_heldout(synthetic_rows()))


def test_r1_cannot_predict_d7_only_categories(trained: dict) -> None:
    assert set(trained["models"]["R1"].classes_) == set(metrics.SHARED)
    assert set(trained["models"]["R2"].classes_) == set(CATEGORIES)


def test_artifact_round_trip_and_tamper_check(trained: dict) -> None:
    entry = trained["stats"]["artifacts"]["R2"]
    directory = trained["out"] / "art" / entry["version"]
    model, metadata = artifact.load(directory)
    assert metadata["selected_before_gold"] is True
    assert metadata["preprocess_version"] == PREPROCESS_VERSION
    assert metadata["classes"] == sorted(CATEGORIES)
    x = np.asarray([prepare("My card was charged twice")], dtype=object)
    assert np.array_equal(model.predict_proba(x), trained["models"]["R2"].predict_proba(x))
    (directory / "model.joblib").write_bytes((directory / "model.joblib").read_bytes() + b"x")
    with pytest.raises(artifact.ArtifactError):
        artifact.load(directory)


def test_report_and_model_card_are_written(trained: dict) -> None:
    out = trained["out"] / "report"
    text = (out / "EVAL_REPORT.md").read_text(encoding="utf-8")
    assert "optimistic" in text and "role-play" in text and "pending" in text.lower()
    assert (out / "MODEL_CARD.md").exists() and (out / "figures" / "confidence.png").exists()
    assert json.loads((out / "stats.json").read_text())["task"] == "P5-T5"


# --- the locally trained artifact (skipped without one) --------------------------------------


def _local_artifact() -> Path | None:
    stats_path = train.REPORT_DIR / "stats.json"
    if not stats_path.exists():
        return None
    version = json.loads(stats_path.read_text())["artifacts"]["R2"]["version"]
    directory = artifact.ARTIFACTS_DIR / version
    return directory if (directory / artifact.MODEL_FILE).exists() else None


LOCAL = _local_artifact()
needs_artifact = pytest.mark.skipif(LOCAL is None, reason="no locally trained artifact")


@needs_artifact
def test_local_artifact_passes_golden_inputs_and_behaviour_counts() -> None:
    assert LOCAL is not None
    model, metadata = artifact.load(LOCAL)
    golden = json.loads((FIXTURES / "preprocess_golden.json").read_text(encoding="utf-8"))
    pred = model.predict(np.asarray([prepare(c["input"]) for c in golden["cases"]], dtype=object))
    assert set(pred) <= set(CATEGORIES)
    result = train.behaviour(model, BEHAVIOUR["cases"])
    assert (result["top1"], result["top2"]) == (
        metadata["behaviour"]["top1"],
        metadata["behaviour"]["top2"],
    )
