"""Insight detectors (P10-T2): hand-computed cases, guards and the planted-anomaly floors."""

from datetime import date, timedelta

import pytest

from app.modules.insights.detectors import DayValues, Windows, detect
from app.modules.insights.evaluation import evaluate
from app.modules.insights.narratives import narrative

DAY = date(2026, 12, 9)
W = Windows.ending(DAY)


def test_windows_are_seven_days_after_twenty_eight() -> None:
    assert (W.current_start, W.current_end) == (date(2026, 12, 3), DAY)
    assert (W.baseline_start, W.baseline_end) == (date(2026, 11, 5), date(2026, 12, 2))
    assert len(W.baseline_days()) == 28


def flat(created: int = 0, **extra: int) -> dict[date, DayValues]:
    return {d: DayValues(created=created, **extra) for d in W.baseline_days()}


def test_volume_spike_with_hand_computed_z_and_narrative() -> None:
    # Baseline weeks 28, 28, 28, 32 (4/day, then one busier week); current week 84.
    data = flat(4)
    for d in W.baseline_days()[21:]:
        data[d] = DayValues(created=4 + (1 if d.weekday() < 4 else 0))
    for d in W.current_days():
        data[d] = DayValues(created=12)
    [finding] = detect(data, DAY, history_start=W.baseline_start)
    weekly = finding.evidence["baseline_weekly_counts"]
    assert weekly == [28, 28, 28, 32] and finding.baseline_value == 29
    # sd of the weeks is 2; Poisson noise sqrt(29) = 5.385 is larger: z = (84 - 29) / 5.385.
    assert finding.score == pytest.approx(55 / 29**0.5)
    assert finding.change_pct == pytest.approx(55 / 29 * 100)
    assert narrative(finding, "Payment Issues") == (
        "Payment Issues tickets rose to 84 in the 7 days to 2026-12-09, 2.9 times the previous "
        "28-day weekly average of 29.0 (z = 10.2)."
    )


def test_small_rises_and_missing_history_are_not_flagged() -> None:
    data = flat(0)
    for d in W.current_days():
        data[d] = DayValues(created=1)  # 0 -> 7: z = 7, but fewer than 10 more tickets
    assert detect(data, DAY, history_start=W.baseline_start) == []
    busy = flat(4) | {d: DayValues(created=12) for d in W.current_days()}
    assert detect(busy, DAY, history_start=None) == []  # no history at all
    assert detect(busy, DAY, history_start=W.baseline_start + timedelta(days=1)) == []


def test_sentiment_shift_two_proportion_z() -> None:
    data = flat(analysed=10, negative=2)  # 56 of 280 = 20 %
    for d in W.current_days():
        data[d] = DayValues(analysed=10, negative=5)  # 35 of 70 = 50 %
    [finding] = detect(data, DAY, history_start=W.baseline_start)
    assert (finding.insight_type, finding.current_value, finding.baseline_value) == (
        "sentiment_shift",
        0.5,
        0.2,
    )
    pooled = 91 / 350
    assert finding.score == pytest.approx(0.3 / (pooled * (1 - pooled) * (1 / 70 + 1 / 280)) ** 0.5)
    assert narrative(finding, None).startswith(
        "Negative sentiment rose to 50% in the 7 days to 2026-12-09 (35 of 70 analysed), from 20%"
    )
    few = {d: DayValues(analysed=2, negative=2) for d in W.current_days()}
    assert detect(flat(analysed=10, negative=2) | few, DAY, history_start=W.baseline_start) == []


def test_resolution_time_increase_mann_whitney() -> None:
    hours = 3600.0
    data = {
        d: DayValues(resolved=3, median_resolution_seconds=(8 + i % 3) * hours)
        for i, d in enumerate(W.baseline_days())
    }
    for d in W.current_days():
        data[d] = DayValues(resolved=3, median_resolution_seconds=20 * hours)
    [finding] = detect(data, DAY, history_start=W.baseline_start)
    assert finding.insight_type == "resolution_time_increase"
    assert (finding.current_value, finding.baseline_value) == (20 * hours, 9 * hours)
    assert finding.evidence["u"] == 7 * 28  # every current day is slower than every baseline day
    assert finding.evidence["p_value"] < 1e-4  # normal approximation (ties in the baseline)
    assert "took a median 20.0 hours to resolve" in narrative(finding, "Delivery Issues")
    # Too few resolution days in the window: nothing.
    for d in W.current_days()[3:]:
        data[d] = DayValues()
    assert detect(data, DAY, history_start=W.baseline_start) == []


@pytest.mark.parametrize("kind", ["volume", "sentiment", "resolution"])
def test_planted_anomaly_floors(kind: str) -> None:
    """Floors under the recorded evaluation (docs/MODEL_EVALUATION.md); seeded, so exact."""
    result = evaluate(kind)
    assert result.false_positive_rate == 0.0
    strongest = max(result.recall)
    assert result.recall[strongest] >= {"volume": 1.0, "sentiment": 0.85, "resolution": 1.0}[kind]
    assert result.recall[2.0] >= {"volume": 0.95, "sentiment": 0.7, "resolution": 0.95}[kind]
