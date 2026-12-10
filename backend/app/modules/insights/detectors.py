"""Statistical detectors over daily ticket metrics (P10-T2; FR-9.2, AI_ML_STRATEGY.md §3.6).

Deterministic and explainable: each detector compares the **current window** (the 7 local days
ending on the day examined) with the **baseline** (the 28 days before it) and returns a
``Finding`` with the numbers, the test and its thresholds. Thresholds were fixed from §3.6 before
the planted-anomaly evaluation (``evaluation.py``) and are not tuned on it (D-P10T2-1).

* **Volume spike** (``tickets_created``): the current 7-day count against the four baseline weekly
  counts (7-day sums handle day-of-week seasonality). ``z = (current - mean) / noise`` where noise
  is the larger of the weekly standard deviation, the Poisson noise ``sqrt(mean)`` and 1, so a flat
  or tiny baseline cannot produce a huge z. Flagged when z >= 3 and the rise is at least 10 tickets
  and 50 % (an absolute and a relative minimum: no "100 % increase from 1 to 2").
* **Sentiment shift** (``negative_share``): share of analysed tickets created in the window whose
  sentiment is negative; two-proportion z-test against the baseline (D-P10T2-2: the outcome is
  binary, so a proportion test rather than Mann-Whitney). Flagged when z >= 3, the share rose by at
  least 10 points and there are at least 20 current and 40 baseline analysed tickets.
* **Resolution time increase** (``median_resolution_seconds``): the daily medians of the window
  against those of the baseline, one-sided Mann-Whitney U test. Flagged when p < 0.01 and the
  median of the daily medians rose by at least 25 %, with at least 4 current and 14 baseline days
  that had resolutions.

No detector runs unless the organisation's history covers the whole baseline (a new organisation
has nothing to compare with). Days without a metrics row had no activity (counts 0, no median).
"""

import math
import statistics
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Final

from scipy.stats import mannwhitneyu

DETECTOR_VERSION: Final = "p10-stat-1"
CURRENT_DAYS: Final = 7
BASELINE_WEEKS: Final = 4
BASELINE_DAYS: Final = CURRENT_DAYS * BASELINE_WEEKS

VOLUME_Z: Final = 3.0
VOLUME_MIN_RISE: Final = 10
VOLUME_MIN_RATIO: Final = 1.5

SENTIMENT_Z: Final = 3.0
SENTIMENT_MIN_RISE: Final = 0.10
SENTIMENT_MIN_CURRENT: Final = 20
SENTIMENT_MIN_BASELINE: Final = 40

RESOLUTION_P: Final = 0.01
RESOLUTION_MIN_RATIO: Final = 1.25
RESOLUTION_MIN_CURRENT_DAYS: Final = 4
RESOLUTION_MIN_BASELINE_DAYS: Final = 14


@dataclass(frozen=True)
class DayValues:
    """One scope's metrics for one local day."""

    created: int = 0
    resolved: int = 0
    median_resolution_seconds: float | None = None
    analysed: int = 0
    negative: int = 0


Series = Mapping[date, DayValues]
_NO_ACTIVITY: Final = DayValues()


@dataclass(frozen=True)
class Windows:
    current_start: date
    current_end: date
    baseline_start: date
    baseline_end: date

    @classmethod
    def ending(cls, day: date) -> "Windows":
        current_start = day - timedelta(days=CURRENT_DAYS - 1)
        baseline_end = current_start - timedelta(days=1)
        return cls(
            current_start=current_start,
            current_end=day,
            baseline_start=baseline_end - timedelta(days=BASELINE_DAYS - 1),
            baseline_end=baseline_end,
        )

    def current_days(self) -> list[date]:
        return _days(self.current_start, self.current_end)

    def baseline_days(self) -> list[date]:
        return _days(self.baseline_start, self.baseline_end)


@dataclass(frozen=True)
class Finding:
    insight_type: str
    metric: str
    windows: Windows
    current_value: float
    baseline_value: float
    score: float
    evidence: dict[str, Any] = field(default_factory=dict)

    @property
    def change_pct(self) -> float | None:
        if self.baseline_value == 0:
            return None
        return (self.current_value - self.baseline_value) / self.baseline_value * 100


def _days(first: date, last: date) -> list[date]:
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


def _get(series: Series, day: date) -> DayValues:
    return series.get(day, _NO_ACTIVITY)


def volume_spike(series: Series, windows: Windows) -> Finding | None:
    current = sum(_get(series, d).created for d in windows.current_days())
    baseline_days = windows.baseline_days()
    weekly = [
        sum(_get(series, d).created for d in baseline_days[i : i + CURRENT_DAYS])
        for i in range(0, BASELINE_DAYS, CURRENT_DAYS)
    ]
    mean = sum(weekly) / len(weekly)
    sd = statistics.stdev(weekly)
    noise = max(sd, math.sqrt(mean), 1.0)
    z = (current - mean) / noise
    if not (
        z >= VOLUME_Z and current - mean >= VOLUME_MIN_RISE and current >= VOLUME_MIN_RATIO * mean
    ):
        return None
    return Finding(
        "volume_spike",
        "tickets_created",
        windows,
        current_value=float(current),
        baseline_value=mean,
        score=z,
        evidence={
            "test": "weekly z-score",
            "baseline_weekly_counts": weekly,
            "baseline_weekly_mean": mean,
            "baseline_weekly_sd": sd,
            "noise": noise,
            "z": z,
            "ratio": current / mean if mean else None,
            "thresholds": {
                "z": VOLUME_Z,
                "min_rise": VOLUME_MIN_RISE,
                "min_ratio": VOLUME_MIN_RATIO,
            },
            "daily": {
                d.isoformat(): _get(series, d).created
                for d in _days(windows.baseline_start, windows.current_end)
            },
        },
    )


def sentiment_shift(series: Series, windows: Windows) -> Finding | None:
    cn = sum(_get(series, d).negative for d in windows.current_days())
    ca = sum(_get(series, d).analysed for d in windows.current_days())
    bn = sum(_get(series, d).negative for d in windows.baseline_days())
    ba = sum(_get(series, d).analysed for d in windows.baseline_days())
    if ca < SENTIMENT_MIN_CURRENT or ba < SENTIMENT_MIN_BASELINE:
        return None
    p1, p0 = cn / ca, bn / ba
    pooled = (cn + bn) / (ca + ba)
    se = math.sqrt(pooled * (1 - pooled) * (1 / ca + 1 / ba))
    if se == 0:
        return None
    z = (p1 - p0) / se
    if not (z >= SENTIMENT_Z and p1 - p0 >= SENTIMENT_MIN_RISE):
        return None
    return Finding(
        "sentiment_shift",
        "negative_share",
        windows,
        current_value=p1,
        baseline_value=p0,
        score=z,
        evidence={
            "test": "two-proportion z-test",
            "current_negative": cn,
            "current_analysed": ca,
            "baseline_negative": bn,
            "baseline_analysed": ba,
            "z": z,
            "thresholds": {
                "z": SENTIMENT_Z,
                "min_rise": SENTIMENT_MIN_RISE,
                "min_current": SENTIMENT_MIN_CURRENT,
                "min_baseline": SENTIMENT_MIN_BASELINE,
            },
        },
    )


def resolution_time_increase(series: Series, windows: Windows) -> Finding | None:
    def medians(days: list[date]) -> list[float]:
        values = (_get(series, d).median_resolution_seconds for d in days)
        return [v for v in values if v is not None]

    current, baseline = medians(windows.current_days()), medians(windows.baseline_days())
    if len(current) < RESOLUTION_MIN_CURRENT_DAYS or len(baseline) < RESOLUTION_MIN_BASELINE_DAYS:
        return None
    mc, mb = statistics.median(current), statistics.median(baseline)
    if mb <= 0 or mc < RESOLUTION_MIN_RATIO * mb:
        return None
    result = mannwhitneyu(current, baseline, alternative="greater", method="auto")
    u, p = float(result.statistic), float(result.pvalue)
    if not p < RESOLUTION_P:
        return None
    n1, n2 = len(current), len(baseline)
    z = (u - n1 * n2 / 2) / math.sqrt(n1 * n2 * (n1 + n2 + 1) / 12)
    return Finding(
        "resolution_time_increase",
        "median_resolution_seconds",
        windows,
        current_value=mc,
        baseline_value=mb,
        score=z,
        evidence={
            "test": "one-sided Mann-Whitney U on daily medians",
            "u": u,
            "p_value": p,
            "z": z,
            "current_days": n1,
            "baseline_days": n2,
            "thresholds": {
                "p": RESOLUTION_P,
                "min_ratio": RESOLUTION_MIN_RATIO,
                "min_current_days": RESOLUTION_MIN_CURRENT_DAYS,
                "min_baseline_days": RESOLUTION_MIN_BASELINE_DAYS,
            },
            "daily": {
                d.isoformat(): _get(series, d).median_resolution_seconds
                for d in _days(windows.baseline_start, windows.current_end)
            },
        },
    )


DETECTORS: Final = (volume_spike, sentiment_shift, resolution_time_increase)


def detect(series: Series, day: date, *, history_start: date | None) -> list[Finding]:
    """Every finding for the window ending on ``day``; none without a full baseline of history."""
    windows = Windows.ending(day)
    if history_start is None or history_start > windows.baseline_start:
        return []
    return [finding for detector in DETECTORS if (finding := detector(series, windows))]
