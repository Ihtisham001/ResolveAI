"""Tests of the sentiment baseline (P5-T6) on small synthetic data; no dataset needed.

The last section checks the committed reports and a locally trained artifact (skipped without
one, as in CI).
"""

import json
import random
from pathlib import Path

import numpy as np
import pytest

from resolveai_ml.classifier import artifact
from resolveai_ml.labels import SENTIMENTS
from resolveai_ml.sentiment import configs, data, pretrained, report, scoring, train

WORDS = {
    "negative": "awful terrible hate annoyed angry worst disappointed",
    "neutral": "order address tuesday invoice question number store",
    "positive": "great love thanks wonderful happy amazing brilliant",
}
CASES = json.loads(train.FIXTURE.read_text(encoding="utf-8"))["cases"]


def synthetic(n: int, seed: int) -> list[data.Row]:
    rng = random.Random(seed)  # noqa: S311 - test data
    rows = []
    for i in range(n):
        label = SENTIMENTS[i % 3]
        words = WORDS[label].split() + WORDS["neutral"].split()[:3]
        text = " ".join(rng.choice(words) for _ in range(6))
        rows.append(
            {"id": f"x{seed}-{i}", "raw": text, "text": text, "label": label, "group": text}
        )
    return rows


@pytest.fixture(scope="module")
def trained(tmp_path_factory: pytest.TempPathFactory) -> dict:
    out = tmp_path_factory.mktemp("sent")
    train_rows, test_rows = synthetic(150, 1), synthetic(60, 2)
    counts = {s: {"rows": 70, "no_single_sentiment": 9, "empty": 1} for s in ("train", "test")}
    stats, model = train.run(train_rows, test_rows, counts, CASES, n_jobs=1, folds_n=3)
    report.write(stats, out)
    return {"stats": stats, "model": model, "out": out, "test": test_rows}


def test_selection_keeps_lr_unless_nb_is_more_than_a_point_better() -> None:
    assert configs.select({"S1": 0.70, "S2": 0.69, "S3": 0.695})["selected"] == "S3"
    assert configs.select({"S1": 0.705, "S2": 0.69, "S3": 0.695})["selected"] == "S3"  # = 1 pt
    assert configs.select({"S1": 0.7051, "S2": 0.69, "S3": 0.695})["selected"] == "S1"
    assert configs.select({"S1": 0.5, "S2": 0.7, "S3": 0.7})["selected"] == "S2"  # tie: smaller


def test_rows_mask_names_and_drop_mixed_or_ambiguous(tmp_path: Path) -> None:
    raw = tmp_path / "D8"
    raw.mkdir()
    (raw / "train.tsv").write_text(
        "[NAME] you are amazing\t17\ta\nugh fine whatever\t3,17\tb\nhmm really\t6\tc\n"
        "ok then\t27\td\n[NAME]\t27\te\n",
        encoding="utf-8",
    )  # 17 joy, 3 annoyance, 6 confusion, 27 neutral
    rows, counts = data.load("train", tmp_path)
    assert counts == {"rows": 5, "no_single_sentiment": 2, "empty": 1}
    assert [(r["label"], r["text"]) for r in rows] == [
        ("positive", "__ent__ you are amazing"),
        ("neutral", "ok then"),
    ]
    assert rows[0]["raw"] == "[NAME] you are amazing"


def test_folds_keep_identical_texts_together() -> None:
    rows = synthetic(90, 3)
    for train_idx, val_idx in train.folds(rows, n=3):
        assert not {rows[i]["group"] for i in train_idx} & {rows[i]["group"] for i in val_idx}


def test_scoring_matches_a_hand_computed_case() -> None:
    result = scoring.evaluate(
        ["negative", "negative", "neutral", "positive"],
        ["negative", "neutral", "neutral", "positive"],
    )
    assert result["accuracy"] == 0.75
    # F1: negative 2/3, neutral 2/3, positive 1
    assert result["macro_f1"] == pytest.approx((2 / 3 + 2 / 3 + 1) / 3)
    assert result["confusion"] == [[1, 1, 0], [0, 1, 0], [0, 0, 1]]


def test_run_tunes_every_config_selects_and_scores_test(trained: dict) -> None:
    stats = trained["stats"]
    assert set(stats["cells"]) == set(configs.CONFIGS)
    assert stats["selection"]["selected"] in ("S1", "S2", "S3")
    for cell in stats["cells"].values():
        assert cell["test"]["n"] == 60 and len(cell["test"]["macro_f1_ci95"]) == 2
    sel = stats["selection"]["selected"]
    assert stats["cells"][sel]["test"]["macro_f1"] > stats["cells"]["S0"]["test"]["macro_f1"]
    assert stats["diagnostics"]["behaviour"]["cases"] == len(CASES) == 30


def test_artifact_round_trip(trained: dict, tmp_path: Path) -> None:
    stats = dict(trained["stats"], code={"commit": "abc1234", "dirty": False})
    entry = train.save_artifact(trained["model"], stats, tmp_path)
    model, metadata = artifact.load(tmp_path / entry["version"])
    assert metadata["classes"] == list(SENTIMENTS) and metadata["role"] == "sentiment"
    x = [r["text"] for r in trained["test"][:5]]
    assert np.array_equal(train.proba(model, x), train.proba(trained["model"], x))
    assert entry["bench"]["single_ms_p50"] > 0


def test_pretrained_results_render_only_for_the_same_rows(trained: dict, tmp_path: Path) -> None:
    def fake(texts: list[str]) -> np.ndarray:  # stands in for the transformer
        return np.tile([0.2, 0.5, 0.3], (len(texts), 1))

    result = pretrained.compare(trained["test"], fake, {"torch": "x", "transformers": "y"})
    assert result["test"]["n"] == 60 and result["revision"] == configs.PRETRAINED_REVISION
    report.write(trained["stats"], tmp_path / "ok", result)
    text = (tmp_path / "ok" / "SENTIMENT_REPORT.md").read_text(encoding="utf-8")
    assert "P1 pretrained RoBERTa (comparison only)" in text and "out of domain" in text
    result["test_ids_sha256"] = "0" * 64
    report.write(trained["stats"], tmp_path / "stale", result)
    stale = (tmp_path / "stale" / "SENTIMENT_REPORT.md").read_text(encoding="utf-8")
    assert "Pretrained comparison pending" in stale


def test_card_preprocessing_follows_the_model_card() -> None:
    assert pretrained.card_preprocess("@bob see https://x.y/z") == "@user see http"


def test_sentiment_code_never_reads_ticket_datasets_or_gold_labels() -> None:
    for path in Path(train.__file__).parent.glob("*.py"):
        code = path.read_text(encoding="utf-8")
        for name in ('"D1"', '"D6"', '"D7"', "labels-pass"):
            assert name not in code, (path.name, name)


# --- committed reports and the local artifact ----------------------------------------------

STATS = train.REPORT_DIR / "stats.json"
needs_report = pytest.mark.skipif(not STATS.exists(), reason="no committed sentiment report")


@needs_report
def test_committed_report_and_summary_agree() -> None:
    stats = json.loads(STATS.read_text(encoding="utf-8"))
    sel = stats["selection"]["selected"]
    test = stats["cells"][sel]["test"]
    low, high = test["macro_f1_ci95"]
    line = f"**{test['macro_f1']:.3f}** [{low:.3f}–{high:.3f}]"
    assert line in (train.REPORT_DIR / "MODEL_CARD.md").read_text(encoding="utf-8")
    summary = (train.REPORT_DIR.parents[2] / "docs" / "MODEL_EVALUATION.md").read_text("utf-8")
    assert line in summary
    saved = train.REPORT_DIR / "pretrained.json"
    if saved.exists():
        p = json.loads(saved.read_text(encoding="utf-8"))
        assert report.current_pretrained(stats, p) is p
        assert f"{p['test']['macro_f1']:.3f}" in summary


def _local() -> Path | None:
    if not STATS.exists():
        return None
    directory = artifact.ARTIFACTS_DIR / json.loads(STATS.read_text())["artifact"]["version"]
    return directory if (directory / artifact.MODEL_FILE).exists() else None


@pytest.mark.skipif(_local() is None, reason="no locally trained sentiment artifact")
def test_local_artifact_matches_the_report_and_behaviour_counts() -> None:
    directory = _local()
    assert directory is not None
    model, metadata = artifact.load(directory)
    stats = json.loads(STATS.read_text(encoding="utf-8"))
    assert metadata["artifact"]["sha256"] == stats["artifact"]["sha256"]
    assert train.behaviour(model, CASES)["correct"] == metadata["behaviour"]["correct"]
