"""Planted-anomaly evaluation of the detectors (P10-T2 DoD; AI_ML_STRATEGY.md §3.6 point 5).

Synthetic, seeded and documented as such: no real ticket history is available until the Phase 11
import. Each trial builds 63 days of one scope's metrics with weekday seasonality (weekends at
60 %), and either leaves it clean or plants an anomaly in the last 7 days:

* volume: daily ticket counts ~ Poisson(rate x weekday factor x multiplier);
* sentiment: each day's analysed tickets ~ Poisson(rate), negatives ~ Binomial(analysed, share);
* resolution: each day's median resolution time ~ lognormal around 8 hours (sigma 0.35), times
  the multiplier.

The detector examines the window ending on the last day. A flag on a clean trial is a false
positive; recall is reported per planted strength. ``delay`` runs the detector every day from the
anomaly's first day and reports how many days it took to flag. Thresholds are the ones in
``detectors.py``, fixed before this evaluation ran (D-P10T2-1).

Run ``uv run python -m app.modules.insights.evaluation`` to print the report.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np

from app.modules.insights.detectors import (
    DayValues,
    Finding,
    Series,
    Windows,
    resolution_time_increase,
    sentiment_shift,
    volume_spike,
)

DAYS = 63
LAST = date(2026, 11, 29)  # a Sunday: the window ends on a weekend, the hardest case for volume
FIRST = LAST - timedelta(days=DAYS - 1)
ANOMALY_DAYS = 7
RATES = (4, 10, 25, 60)
SEED = 20261210


@dataclass(frozen=True)
class Plan:
    kind: str  # volume, sentiment or resolution
    strength: float  # 1.0 = clean


def _weekday(day: date) -> float:
    return 0.6 if day.weekday() >= 5 else 1.0


def series(plan: Plan, rate: int, rng: np.random.Generator, *, anomaly_start: date) -> Series:
    out: dict[date, DayValues] = {}
    for i in range(DAYS):
        day = FIRST + timedelta(days=i)
        boost = plan.strength if day >= anomaly_start else 1.0
        if plan.kind == "volume":
            out[day] = DayValues(created=int(rng.poisson(rate * _weekday(day) * boost)))
        elif plan.kind == "sentiment":
            analysed = int(rng.poisson(rate * _weekday(day)))
            share = min(0.2 * boost, 0.95)
            out[day] = DayValues(analysed=analysed, negative=int(rng.binomial(analysed, share)))
        elif plan.kind == "resolution":
            median = float(rng.lognormal(np.log(8 * 3600), 0.35)) * boost
            out[day] = DayValues(resolved=1, median_resolution_seconds=median)
        else:
            raise ValueError(plan.kind)
    return out


DETECTOR: dict[str, Callable[[Series, Windows], Finding | None]] = {
    "volume": volume_spike,
    "sentiment": sentiment_shift,
    "resolution": resolution_time_increase,
}
STRENGTHS = {"volume": (1.5, 2.0, 3.0), "sentiment": (1.5, 2.0, 2.5), "resolution": (1.5, 2.0, 3.0)}


@dataclass(frozen=True)
class Result:
    kind: str
    trials_per_strength: int
    false_positive_rate: float
    recall: dict[float, float]
    precision: dict[float, float]  # with as many clean as planted trials
    median_delay_days: dict[float, float | None]


def evaluate(kind: str, *, trials_per_rate: int = 50, seed: int = SEED) -> Result:
    rng = np.random.default_rng(seed)
    detector = DETECTOR[kind]
    final = Windows.ending(LAST)
    anomaly_start = LAST - timedelta(days=ANOMALY_DAYS - 1)
    n = trials_per_rate * len(RATES)

    clean_flags = sum(
        detector(series(Plan(kind, 1.0), rate, rng, anomaly_start=anomaly_start), final) is not None
        for rate in RATES
        for _ in range(trials_per_rate)
    )
    fp_rate = clean_flags / n
    recall, precision, delay = {}, {}, {}
    for strength in STRENGTHS[kind]:
        hits, delays = 0, []
        for rate in RATES:
            for _ in range(trials_per_rate):
                data = series(Plan(kind, strength), rate, rng, anomaly_start=anomaly_start)
                if detector(data, final) is not None:
                    hits += 1
                for lag in range(ANOMALY_DAYS):
                    if detector(data, Windows.ending(anomaly_start + timedelta(days=lag))):
                        delays.append(lag)
                        break
        recall[strength] = hits / n
        precision[strength] = hits / (hits + clean_flags) if hits + clean_flags else 1.0
        delay[strength] = float(np.median(delays)) if delays else None
    return Result(kind, n, fp_rate, recall, precision, delay)


def main() -> None:
    print(f"Planted-anomaly evaluation (synthetic, seed {SEED}, rates {RATES})")
    for kind in DETECTOR:
        r = evaluate(kind)
        print(
            f"\n{kind}: {r.trials_per_strength} clean trials, "
            f"false-positive rate {r.false_positive_rate:.3f}"
        )
        for s in STRENGTHS[kind]:
            d = r.median_delay_days[s]
            print(
                f"  x{s}: recall {r.recall[s]:.3f}, precision {r.precision[s]:.3f}, "
                f"median delay {'-' if d is None else f'{d:.0f}'} days"
            )


if __name__ == "__main__":
    main()
