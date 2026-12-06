"""Priority evaluation (P6-T4) on small synthetic files; no dataset needed. The committed report,
when present, is checked against its results."""

import json
from pathlib import Path

import numpy as np
import pytest
from sklearn.metrics import cohen_kappa_score

from resolveai_ml.labels import D9_PRIORITY
from resolveai_ml.priority import data, evaluate, report

ISSUE_HEADER = ",".join(
    ["id", "issue_reporter", "issue_priority", "issue_created"]
)  # data.load reads only these columns


def write_d9(tmp_path: Path) -> Path:
    raw = tmp_path / "D9"
    raw.mkdir()
    (raw / "issues.csv").write_text(
        ISSUE_HEADER + "\n"
        "1,r1,High,2022-01-10 10:00:00+00:00\n"
        "2,r1,Medium,2022-01-05 10:00:00+00:00\n"  # 5 days before issue 1: a repeat contact
        "3,r1,Low,2021-12-01 10:00:00+00:00\n"  # too early
        "4,r2,unknown,2022-01-10 10:00:00+00:00\n"
        "5,r3,Blocker,2022-01-10 10:00:00+00:00\n",
        encoding="utf-8",
    )
    (raw / "sample_utterances.csv").write_text(
        "issueid,id,comment_seq,utr_seq,author,created,is_private,actionbody,author_role\n"
        "1.0,10,0,1,a,t,0.0,second part,reporter\n"
        "1.0,10,0,0,a,t,0.0,first part,reporter\n"
        "1.0,11,1,0,b,t,0.0,agent reply,assignee\n"
        "4.0,12,0,0,c,t,0.0,something,reporter\n"
        "5.0,13,0,0,d,t,1.0,private note,reporter\n"
        "5.0,14,1,0,d,t,0.0,server down,reporter\n"
        "6.0,15,0,0,e,t,0.0,only assignee,assignee\n",
        encoding="utf-8",
    )
    return tmp_path


def test_load_builds_text_labels_and_repeat_contacts(tmp_path: Path) -> None:
    tickets, counts = data.load(write_d9(tmp_path))
    by_id = {t["id"]: t for t in tickets}
    assert set(by_id) == {"1", "5"}
    assert by_id["1"]["text"] == "first part second part"  # reporter's first comment, in order
    assert by_id["5"]["text"] == "server down"  # the private comment is skipped
    assert (by_id["1"]["label"], by_id["5"]["label"]) == ("high", "critical")
    assert by_id["1"]["repeat_contacts_7d"] == 1
    assert counts == {"sampled_issues": 4, "no_reporter_text": 1, "not_in_issues": 0,
                      "unknown_priority": 1, "tickets": 2}  # fmt: skip


def test_label_map_covers_the_scale_and_split_is_fixed() -> None:
    assert set(v for v in D9_PRIORITY.values() if v) == {"low", "medium", "high", "critical"}
    assert data.split_of("1004298") == data.split_of("1004298")
    assert {data.split_of(str(i)) for i in range(50)} == {"dev", "test"}
    assert data.issue_id("1004298.0") == data.issue_id("1004298") == "1004298"


def test_quadratic_kappa_matches_sklearn() -> None:
    rng = np.random.default_rng(3)
    truth, predicted = rng.integers(0, 4, 200), rng.integers(0, 4, 200)
    expected = cohen_kappa_score(truth, predicted, weights="quadratic", labels=[0, 1, 2, 3])
    assert evaluate.quadratic_kappa(truth, predicted) == pytest.approx(expected)


def test_metrics_on_a_hand_made_case() -> None:
    result = evaluate.score_metrics(
        ["low", "medium", "high", "critical"],
        ["low", "medium", "medium", "low"],
        [0, 30, 40, 10],
        50,
    )
    assert result["agreement"] == 0.5
    assert result["within_one"] == 0.75
    assert result["confusion"][3][0] == 1
    assert result["ci95"]["agreement"][0] <= 0.5 <= result["ci95"]["agreement"][1]


def test_the_backend_scorer_is_loaded_from_its_file() -> None:
    scorer = evaluate.load_scorer()
    assert scorer.RULES_VERSION == "priority-rules-v1"
    result = scorer.recommend(scorer.Signals(text="hacked, urgent", category="account_access"))
    assert result.score == 30 + 40 + 15


RESULTS = evaluate.REPORT_DIR / "results.json"


@pytest.mark.skipif(not RESULTS.exists(), reason="no committed results")
def test_committed_report_matches_results_and_states_its_limits() -> None:
    result = json.loads(RESULTS.read_text(encoding="utf-8"))
    text = (RESULTS.parent / "PRIORITY_REPORT.md").read_text(encoding="utf-8")
    assert text == report.render(result)
    assert "agreement with those priorities, not accuracy" in text.replace("**", "")
    assert "Nothing was tuned" in text
    assert result["rules_version"] == evaluate.load_scorer().RULES_VERSION
