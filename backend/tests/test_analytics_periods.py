"""Analytics periods and buckets (P8-T1): pure date arithmetic, no database."""

from datetime import UTC, date, datetime, timedelta

import pytest

from app.modules.analytics.metrics import Csat, Period, Rate, _buckets, period_for_dates


def test_previous_period_has_equal_length_and_ends_at_the_start() -> None:
    period = Period(datetime(2026, 3, 1, tzinfo=UTC), datetime(2026, 3, 11, tzinfo=UTC))
    assert period.previous() == Period(datetime(2026, 2, 19, tzinfo=UTC), period.start)


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (datetime(2026, 3, 1), datetime(2026, 3, 2, tzinfo=UTC)),  # naive start
        (datetime(2026, 3, 2, tzinfo=UTC), datetime(2026, 3, 2, tzinfo=UTC)),  # empty
    ],
)
def test_invalid_periods_are_refused(start: datetime, end: datetime) -> None:
    with pytest.raises(ValueError):
        Period(start, end)


def test_local_days_become_utc_bounds() -> None:
    period = period_for_dates(date(2026, 3, 1), date(2026, 3, 31), "Asia/Kolkata")
    assert period.start == datetime(2026, 2, 28, 18, 30, tzinfo=UTC)
    assert period.end == datetime(2026, 3, 31, 18, 30, tzinfo=UTC)


def test_a_daylight_saving_day_is_23_hours() -> None:
    # Europe/London moves the clocks forward on 29 March 2026.
    period = period_for_dates(date(2026, 3, 29), date(2026, 3, 29), "Europe/London")
    assert period.length == timedelta(hours=23)
    with pytest.raises(ValueError):
        period_for_dates(date(2026, 3, 2), date(2026, 3, 1), "UTC")


def test_buckets_cover_every_local_day_and_month() -> None:
    period = period_for_dates(date(2026, 1, 30), date(2026, 3, 2), "Asia/Kolkata")
    days = _buckets(period, "day", "Asia/Kolkata")
    assert days[0] == date(2026, 1, 30) and days[-1] == date(2026, 3, 2) and len(days) == 32
    assert _buckets(period, "month", "Asia/Kolkata") == [
        date(2026, 1, 1), date(2026, 2, 1), date(2026, 3, 1)
    ]  # fmt: skip


def test_rates_over_nothing_are_none_not_zero() -> None:
    assert Rate(0, 0).value is None and Rate(1, 4).value == 0.25
    assert Csat(0, 0, None).satisfied_rate is None and Csat(4, 3, 4.0).satisfied_rate == 0.75
