"""Tests of the correction model by the weather situation (no Home Assistant)."""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.meteoswiss.correction import (
    AHEAD,
    CORRECTION_CAUTIOUS,
    CORRECTION_EXPECTED,
    CORRECTION_OFF,
    CORRECTION_PESSIMISTIC,
    ERROR_DAYS,
    FOG,
    MAX_FACTOR,
    MIN_FACTOR,
    MIN_FORECAST,
    MIXED,
    MORNING,
    OVERCAST,
    SHRINK_DAYS,
    SUNNY,
    DayRecord,
    Sample,
    Snapshot,
    classify,
    clear_sky,
    correction_factor,
    due_lead,
    forecast_error,
    lead_of,
    measurement_hour,
    samples,
    weight,
    weighted_quantile,
)
from custom_components.meteoswiss.solar import Radiation, sun_position

ZURICH = ZoneInfo("Europe/Zurich")
# Solothurn.
LATITUDE, LONGITUDE = 47.2088, 7.5323
DAY = date(2026, 12, 5)
# Daylight hours of the day (UTC): 07 to 15.
HOURS = [datetime(2026, 12, 5, hour, tzinfo=UTC) for hour in range(7, 16)]


def clear_day(share: float) -> dict[datetime, Radiation]:
    """Return a forecast of the day with share of the clear-sky radiation."""
    return {
        start: Radiation(
            share
            * clear_sky(
                sun_position(start + timedelta(minutes=30), LATITUDE, LONGITUDE)[0]
            ),
            None,
            None,
        )
        for start in HOURS
    }


def snapshot(
    hours: dict[datetime, float], factor: float = 1.0, day_class: str = FOG
) -> Snapshot:
    return Snapshot(
        taken_at=datetime(2026, 12, 4, 17, tzinfo=UTC),
        run=datetime(2026, 12, 4, 15, tzinfo=UTC),
        icon=28,
        day_class=day_class,
        factor=factor,
        hours=hours,
    )


def record(
    forecast: float = 100.0, measured: float = 30.0, values: int = 6
) -> DayRecord:
    """A day with the same forecast and measurement in every daylight hour."""
    return DayRecord(
        day=DAY,
        station="GRE",
        snapshots={
            AHEAD: snapshot(dict.fromkeys(HOURS, forecast)),
            MORNING: snapshot(dict.fromkeys(HOURS, forecast * 0.9)),
        },
        measured={start: [measured * values, values] for start in HOURS},
    )


def sample(
    day: date,
    ratio: float,
    lead: str = MORNING,
    day_class: str = FOG,
    factor: float = 1.0,
) -> Sample:
    return Sample(day, lead, day_class, 1000.0, 1000.0 * ratio, factor)


def test_clear_sky() -> None:
    assert clear_sky(0) == 0
    assert clear_sky(-10) == 0
    assert clear_sky(90) == pytest.approx(1098 * math.exp(-0.057))
    assert 0 < clear_sky(10) < clear_sky(30) < clear_sky(60)


@pytest.mark.parametrize(
    ("icon", "share", "expected"),
    [
        (28, 1.0, FOG),  # Fog is fog, whatever the radiation forecast says.
        (27, 0.2, FOG),  # Low stratus.
        (128, 0.5, FOG),  # Night symbol of fog.
        (1, 1.0, SUNNY),
        (None, 0.65, SUNNY),  # At the limit.
        (None, 0.64, MIXED),  # Just below.
        (2, 0.5, MIXED),
        (None, 0.35, MIXED),  # At the limit.
        (None, 0.34, OVERCAST),  # Just below.
        (5, 0.0, OVERCAST),
    ],
)
def test_classify(icon: int | None, share: float, expected: str) -> None:
    assert classify(icon, clear_day(share), LATITUDE, LONGITUDE) == expected


def test_classify_without_daylight() -> None:
    night = {datetime(2026, 12, 5, 1, tzinfo=UTC): Radiation(0.0, 0.0, 0.0)}
    assert classify(None, night, LATITUDE, LONGITUDE) == MIXED
    assert classify(None, {}, LATITUDE, LONGITUDE) == MIXED


def test_classify_with_missing_values() -> None:
    hours = dict.fromkeys(HOURS, Radiation(None, None, None))
    assert classify(None, hours, LATITUDE, LONGITUDE) == OVERCAST


def test_measured_total() -> None:
    assert record(measured=30).measured_total() == pytest.approx(30 * len(HOURS))
    # No forecast taken: nothing to compare with.
    assert DayRecord(DAY, measured={HOURS[0]: [60.0, 6.0]}).measured_total() is None


def test_measured_total_needs_every_sunny_hour() -> None:
    day = record()
    del day.measured[HOURS[3]]
    assert day.measured_total() is None


@pytest.mark.parametrize(("values", "complete"), [(1, False), (2, True), (6, True)])
def test_measured_total_needs_values_in_each_hour(values: int, complete: bool) -> None:
    assert (record(values=values).measured_total() is not None) is complete


def test_measured_total_skips_dark_hours() -> None:
    """Hours the forecasts expect no sun in may be missing."""
    day = record()
    dark = datetime(2026, 12, 5, 20, tzinfo=UTC)
    for taken in day.snapshots.values():
        taken.hours[dark] = 0.0
    assert day.measured_total() == pytest.approx(30 * len(HOURS))
    # Measured light before sunrise counts.
    day.measured[datetime(2026, 12, 5, 6, tzinfo=UTC)] = [12.0, 6.0]
    assert day.measured_total() == pytest.approx(30 * len(HOURS) + 2)


def test_record_round_trip() -> None:
    day = record()
    day.production = {HOURS[2]: 1234.5}
    day.snapshots[AHEAD].icon = None
    assert DayRecord.from_dict(day.as_dict()) == day


def test_record_from_minimal_data() -> None:
    day = DayRecord.from_dict({"day": "2026-12-05"})
    assert day == DayRecord(DAY)


@pytest.mark.parametrize(
    "data",
    [{}, {"day": "5.12.2026"}, {"day": "2026-12-05", "measured": {"x": [1, 1]}}],
)
def test_record_from_invalid_data(data: dict[str, object]) -> None:
    with pytest.raises((KeyError, ValueError)):
        DayRecord.from_dict(data)


def test_samples() -> None:
    found = samples([record(forecast=100, measured=30)])
    assert {s.lead for s in found} == {AHEAD, MORNING}
    ahead = next(s for s in found if s.lead == AHEAD)
    assert ahead.ratio == pytest.approx(0.3)
    assert ahead.forecast == pytest.approx(900)
    assert ahead.day_class == FOG
    morning = next(s for s in found if s.lead == MORNING)
    assert morning.ratio == pytest.approx(30 / 90)


def test_samples_skip_incomplete_and_tiny_days() -> None:
    incomplete = record(values=1)
    tiny = record(forecast=(MIN_FORECAST - 1) / len(HOURS))
    assert samples([incomplete, tiny]) == []
    at_limit = record(forecast=MIN_FORECAST / len(HOURS))
    assert [s.lead for s in samples([at_limit])] == [AHEAD]  # Morning: 0.9 ×.


def test_weight() -> None:
    today = date(2026, 12, 6)
    assert weight(DAY, DAY, today) == pytest.approx(1, abs=0.01)
    # Thirty days apart: one standard deviation.
    assert weight(date(2026, 11, 5), DAY, date(2026, 11, 5)) == pytest.approx(
        math.exp(-0.5), rel=0.02
    )
    # Half a year apart: nothing.
    assert weight(date(2026, 6, 5), DAY, today) < 1e-5


def test_weight_across_new_year() -> None:
    today = date(2027, 1, 2)
    assert weight(date(2026, 12, 31), date(2027, 1, 1), today) == pytest.approx(
        1, abs=0.01
    )


def test_weight_halves_every_two_and_a_half_years() -> None:
    today = date(2026, 12, 5)
    recent = weight(date(2026, 12, 5), DAY, today)
    old = weight(date(2024, 6, 6), date(2026, 6, 5), today)  # 913 days.
    assert old / recent == pytest.approx(0.5, rel=0.01)
    # A sample of the future does not count more.
    assert weight(DAY + timedelta(days=1), DAY, today) <= 1


def test_weighted_quantile() -> None:
    assert weighted_quantile([3, 1, 2], [1, 1, 1], 0.5) == 2
    assert weighted_quantile([1, 2, 3], [1, 1, 1], 0) == 1
    assert weighted_quantile([1, 2, 3], [1, 1, 1], 1) == 3
    assert weighted_quantile([1, 2], [1, 1], 0.5) == pytest.approx(1.5)
    assert weighted_quantile([5], [2], 0.3) == 5
    # Heavy weights pull the quantile.
    assert weighted_quantile([1, 2, 3], [10, 1, 1], 0.4) == 1
    assert weighted_quantile([1, 2, 3], [10, 1, 1], 0.5) < 1.5
    # Values without weight do not count.
    assert weighted_quantile([1, 100], [1, 0], 0.9) == 1
    with pytest.raises(ValueError, match="no weights"):
        weighted_quantile([1, 2], [0, 0], 0.5)
    with pytest.raises(ValueError, match="no weights"):
        weighted_quantile([], [], 0.5)


def test_factor_without_samples() -> None:
    factor = correction_factor([], DAY, DAY, FOG, MORNING, CORRECTION_CAUTIOUS)
    assert factor.value == 1
    assert factor.quantiles == {
        CORRECTION_EXPECTED: 1,
        CORRECTION_CAUTIOUS: 1,
        CORRECTION_PESSIMISTIC: 1,
    }
    assert factor.effective_days == 0
    assert factor.days == 0
    assert (factor.day_class, factor.lead) == (FOG, MORNING)


def test_factor_of_fog_days() -> None:
    today = date(2026, 12, 6)
    fog = [sample(DAY - timedelta(days=n), 0.2 + n * 0.01) for n in range(40)]
    factor = correction_factor(fog, today, today, FOG, MORNING, CORRECTION_CAUTIOUS)
    quantiles = factor.quantiles
    assert (
        quantiles[CORRECTION_PESSIMISTIC]
        < quantiles[CORRECTION_CAUTIOUS]
        < quantiles[CORRECTION_EXPECTED]
        < 0.6
    )
    assert factor.value == quantiles[CORRECTION_CAUTIOUS]
    assert factor.days == 40
    assert 15 < factor.effective_days < 40
    # Pessimistic and expected choose the other quantiles.
    for setting in (CORRECTION_PESSIMISTIC, CORRECTION_EXPECTED):
        assert (
            correction_factor(fog, today, today, FOG, MORNING, setting).value
            == quantiles[setting]
        )
    # Off: the factors are still computed, but not applied.
    off = correction_factor(fog, today, today, FOG, MORNING, CORRECTION_OFF)
    assert off.value == 1
    assert off.quantiles == quantiles


def test_factor_uses_only_its_class_and_lead() -> None:
    today = date(2026, 12, 6)
    others = [
        sample(DAY, 0.2, lead=AHEAD),
        sample(DAY, 0.2, day_class=SUNNY),
    ]
    factor = correction_factor(others, today, today, FOG, MORNING, CORRECTION_EXPECTED)
    assert factor.days == 0
    assert factor.value == 1


def test_factor_ignores_today_and_later() -> None:
    """The day to forecast is not measured yet."""
    future = [sample(DAY, 0.2), sample(DAY + timedelta(days=1), 0.2)]
    factor = correction_factor(future, DAY, DAY, FOG, MORNING, CORRECTION_EXPECTED)
    assert factor.days == 0


def test_factor_is_drawn_to_one_with_few_days() -> None:
    today = date(2026, 12, 6)
    one = [sample(DAY, 0.2)]
    factor = correction_factor(one, today, today, FOG, MORNING, CORRECTION_EXPECTED)
    effective = factor.effective_days
    assert effective == pytest.approx(1)
    share = effective / (effective + SHRINK_DAYS)
    assert factor.value == pytest.approx(1 + share * (0.2 - 1), abs=0.001)


@pytest.mark.parametrize(("ratio", "limit"), [(0.0, MIN_FACTOR), (9.0, MAX_FACTOR)])
def test_factor_limits(ratio: float, limit: float) -> None:
    today = date(2026, 12, 6)
    many = [sample(DAY - timedelta(days=n % 3), ratio) for n in range(500)]
    factor = correction_factor(many, today, today, FOG, MORNING, CORRECTION_EXPECTED)
    assert factor.value == limit


def test_factor_of_a_season_without_samples() -> None:
    """Samples of summer do not correct a day in winter."""
    today = date(2027, 12, 6)
    summer = [sample(date(2027, 6, 1) + timedelta(days=n), 0.2) for n in range(60)]
    factor = correction_factor(summer, today, today, FOG, MORNING, CORRECTION_EXPECTED)
    assert factor.days == 60
    assert factor.value == pytest.approx(1, abs=0.01)


def test_forecast_error() -> None:
    today = date(2026, 12, 10)
    found = [
        # Forecast 1000, measured 500, corrected 1000 × 0.5: hit.
        sample(date(2026, 12, 8), 0.5, factor=0.5),
        # Forecast 1000, measured 1000, corrected 800: reached.
        sample(date(2026, 12, 9), 1.0, factor=0.8),
        # Too old, other lead, today: not counted.
        sample(today - timedelta(days=ERROR_DAYS + 1), 0.1),
        sample(date(2026, 12, 9), 0.1, lead=AHEAD),
        sample(today, 0.1),
    ]
    error = forecast_error(found, today)
    assert error.days == 2
    assert error.raw_error == pytest.approx(100 * 500 / 1500, abs=0.1)
    assert error.corrected_error == pytest.approx(100 * 200 / 1500, abs=0.1)
    assert error.reached == 100
    ahead = forecast_error(found, today, AHEAD)
    assert ahead.days == 1
    assert ahead.reached == 0


def test_forecast_error_without_days() -> None:
    error = forecast_error([], DAY)
    assert (error.days, error.raw_error, error.corrected_error, error.reached) == (
        0,
        None,
        None,
        None,
    )
    dark = [Sample(DAY - timedelta(days=1), MORNING, FOG, 1000.0, 0.0, 1.0)]
    assert forecast_error(dark, DAY).raw_error is None


@pytest.mark.parametrize(
    ("now", "day", "lead"),
    [
        ("2026-12-04T17:59", DAY, None),
        ("2026-12-04T18:00", DAY, AHEAD),
        ("2026-12-04T23:59", DAY, AHEAD),
        ("2026-12-04T18:00", DAY + timedelta(days=1), None),
        ("2026-12-05T00:00", DAY, None),
        ("2026-12-05T06:59", DAY, None),
        ("2026-12-05T07:00", DAY, MORNING),
        ("2026-12-05T08:59", DAY, MORNING),
        ("2026-12-05T09:00", DAY, None),
        ("2026-12-05T07:00", DAY + timedelta(days=1), None),
    ],
)
def test_due_lead(now: str, day: date, lead: str | None) -> None:
    local = datetime.fromisoformat(now).replace(tzinfo=ZURICH)
    assert due_lead(day, local) == lead


@pytest.mark.parametrize(
    ("now", "day", "lead"),
    [
        ("2026-12-05T06:59", DAY, AHEAD),
        ("2026-12-05T07:00", DAY, MORNING),
        ("2026-12-05T23:00", DAY, MORNING),
        ("2026-12-05T23:00", DAY + timedelta(days=1), AHEAD),
        ("2026-12-06T01:00", DAY, MORNING),
    ],
)
def test_lead_of(now: str, day: date, lead: str) -> None:
    local = datetime.fromisoformat(now).replace(tzinfo=ZURICH)
    assert lead_of(day, local) == lead


@pytest.mark.parametrize(
    ("measured", "hour"),
    [
        ("2026-12-05T10:10", "2026-12-05T10:00"),
        ("2026-12-05T10:50", "2026-12-05T10:00"),
        ("2026-12-05T11:00", "2026-12-05T10:00"),
        ("2026-12-06T00:00", "2026-12-05T23:00"),
    ],
)
def test_measurement_hour(measured: str, hour: str) -> None:
    assert measurement_hour(
        datetime.fromisoformat(measured).replace(tzinfo=UTC)
    ) == datetime.fromisoformat(hour).replace(tzinfo=UTC)
