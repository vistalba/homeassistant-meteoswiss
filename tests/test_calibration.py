"""Tests of the comparison of production and measured radiation (no Home Assistant)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.meteoswiss.calibration import (
    COMPARISON_DAYS,
    MIN_EXPECTED,
    SNOW_CLEAR_SHARE,
    SNOW_MAX_DAYS,
    DashboardAccuracy,
    Plant,
    PlantComparison,
    dashboard_accuracy,
    day_factor,
    energy_error,
    expected_energy,
    learning_samples,
    plant_comparison,
    produced_total,
    snow_days,
)
from custom_components.meteoswiss.const import DEFAULT_SNOW_CLEAR_POWER
from custom_components.meteoswiss.correction import (
    ERROR_DAYS,
    FOG,
    MIXED,
    MORNING,
    PRODUCTION,
    STATION,
    DashboardForecast,
    DayForecast,
    DayRecord,
    RunRecord,
)
from custom_components.meteoswiss.solar import (
    MIN_ELEVATION,
    PVPlane,
    diffuse_share,
    sun_position,
)

# Solothurn.
LATITUDE, LONGITUDE = 47.2088, 7.5323
TODAY = date(2026, 6, 21)
PLANE = PVPlane(peak_power=10.0, tilt=30.0, azimuth=180.0, performance_ratio=0.8)


def day_record(day: date, produced_share: float, values: int = 6) -> DayRecord:
    """A day measuring 600 W/m² from 08 to 15 UTC, producing a share of it."""
    hours = [
        datetime(day.year, day.month, day.day, h, tzinfo=UTC) for h in range(8, 16)
    ]
    return DayRecord(
        day,
        "GRE",
        measured={h: [600.0 * values, float(values)] for h in hours},
        production={
            h: produced_share * expected_energy([PLANE], 600.0, h, LATITUDE, LONGITUDE)
            for h in hours
        },
    )


def test_diffuse_share() -> None:
    # With the sun low or no radiation, all is diffuse.
    assert diffuse_share(300.0, MIN_ELEVATION - 0.1, 172) == 1.0
    assert diffuse_share(0.0, 60.0, 172) == 1.0
    # Overcast: little light, nearly all diffuse.
    assert diffuse_share(50.0, 60.0, 172) == pytest.approx(0.99, abs=0.01)
    # Clear: the share of a clear sky.
    assert diffuse_share(1000.0, 60.0, 172) == 0.165
    # The pieces meet.
    outside = 1361.0 * (1 + 0.033 * -0.999) * 0.8660
    low = diffuse_share(0.2199 * outside, 60.0, 182)
    high = diffuse_share(0.2201 * outside, 60.0, 182)
    assert low == pytest.approx(high, abs=0.01)


def test_expected_energy() -> None:
    noon = datetime(2026, 6, 21, 11, tzinfo=UTC)
    energy = expected_energy([PLANE], 800.0, noon, LATITUDE, LONGITUDE)
    # A south roof of 30° at noon in June: about the global radiation.
    assert 10 * 800 * 0.8 * 0.85 < energy < 10 * 800 * 0.8 * 1.15
    # Two planes, twice; without temperatures of the past, no loss of
    # hot cells.
    hot = PVPlane(
        peak_power=10.0,
        tilt=30.0,
        azimuth=180.0,
        performance_ratio=0.8,
        temperature_correction=True,
    )
    assert expected_energy(
        [PLANE, hot], 800.0, noon, LATITUDE, LONGITUDE
    ) == pytest.approx(2 * energy)
    # At night nothing.
    night = datetime(2026, 6, 21, 23, tzinfo=UTC)
    assert sun_position(night, LATITUDE, LONGITUDE)[0] < 0
    assert expected_energy([PLANE], 0.0, night, LATITUDE, LONGITUDE) == 0


def test_plant_factor() -> None:
    records = [
        day_record(TODAY - timedelta(days=back), 0.8)
        for back in range(1, COMPARISON_DAYS + 1)
    ]
    comparison = plant_comparison(records, {"roof": PLANE}, LATITUDE, LONGITUDE, TODAY)
    assert comparison.days == COMPARISON_DAYS
    assert comparison.hours == COMPARISON_DAYS * 8
    assert comparison.factor == pytest.approx(0.8, abs=0.001)


def test_plant_factor_leaves_out_what_is_not_known() -> None:
    complete = day_record(TODAY - timedelta(days=1), 0.5)
    # A day too old, and the day in progress.
    old = day_record(TODAY - timedelta(days=COMPARISON_DAYS + 1), 2.0)
    today = day_record(TODAY, 2.0)
    # Hours with too few measurements, or without production.
    few = day_record(TODAY - timedelta(days=2), 2.0, values=1)
    unproduced = day_record(TODAY - timedelta(days=3), 2.0)
    unproduced.production = {}
    comparison = plant_comparison(
        [complete, old, today, few, unproduced],
        [PLANE],
        LATITUDE,
        LONGITUDE,
        TODAY,
    )
    assert comparison.days == 1
    assert comparison.hours == 8
    assert comparison.factor == pytest.approx(0.5, abs=0.001)


def test_no_factor_with_little_expected() -> None:
    assert PlantComparison(0, 0, 0.0, 0.0).factor is None
    assert PlantComparison(1, 2, 500.0, MIN_EXPECTED - 1).factor is None
    assert PlantComparison(1, 2, 500.0, MIN_EXPECTED).factor == 0.5
    records = [day_record(TODAY - timedelta(days=1), 0.8)]
    assert plant_comparison(records, [], LATITUDE, LONGITUDE, TODAY).hours == 0
    assert plant_comparison([], [PLANE], LATITUDE, LONGITUDE, TODAY).factor is None


ZURICH = ZoneInfo("Europe/Zurich")
DECEMBER = date(2026, 12, 10)


def energy_record(
    day: date, produced: float, runs: dict[datetime, RunRecord]
) -> DayRecord:
    """A day with sun from 08 to 15 UTC, producing in sum produced (Wh)."""
    hours = [
        datetime(day.year, day.month, day.day, h, tzinfo=UTC) for h in range(8, 16)
    ]
    return DayRecord(
        day,
        "GRE",
        runs=runs,
        sunny=set(hours),
        production=dict.fromkeys(hours, produced / len(hours)),
    )


def morning_run(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, 5, tzinfo=UTC)


def test_produced_total() -> None:
    day = energy_record(DECEMBER, 8000.0, {})
    assert produced_total(day) == pytest.approx(8000.0)
    # An hour with sun without its production.
    del day.production[min(day.production)]
    assert produced_total(day) is None
    # No hour with sun forecast: nothing to compare.
    assert produced_total(DayRecord(DECEMBER)) is None


def test_energy_error() -> None:
    fog = DayForecast(2000.0, 0.9, 1.0, FOG)
    records = []
    for back in (1, 2):
        day = DECEMBER - timedelta(days=back)
        records.append(
            energy_record(
                day,
                4000.0,
                {
                    # Forecast 10 kWh, corrected to 5 kWh; produced 4 kWh.
                    morning_run(day): RunRecord(fog, 0.5, 10000.0),
                    # Another lead, and a run without energy.
                    morning_run(day) - timedelta(hours=12): RunRecord(fog, 1.0, 1.0),
                    morning_run(day) + timedelta(hours=1): RunRecord(fog, 0.5, None),
                },
            )
        )
    # Out of the last 30 days, and the day in progress.
    for day in (DECEMBER - timedelta(days=ERROR_DAYS + 1), DECEMBER):
        records.append(
            energy_record(day, 1.0, {morning_run(day): RunRecord(fog, 1.0, 9000.0)})
        )
    # A day whose production is not complete.
    incomplete = DECEMBER - timedelta(days=3)
    record = energy_record(
        incomplete, 1.0, {morning_run(incomplete): RunRecord(fog, 1.0, 9000.0)}
    )
    record.production.clear()
    records.append(record)
    error = energy_error(records, ZURICH, DECEMBER, MORNING)
    assert error.days == 2
    assert error.raw_error == pytest.approx(150.0)
    assert error.corrected_error == pytest.approx(25.0)
    assert error.reached == 0.0


def test_energy_error_of_compacted_days() -> None:
    day = DECEMBER - timedelta(days=1)
    record = energy_record(
        day,
        5000.0,
        {
            morning_run(day): RunRecord(
                DayForecast(2000.0, None, None, MIXED), 1.0, 4000.0
            )
        },
    )
    before = energy_error([record], ZURICH, DECEMBER)
    record.compact(ZURICH)
    assert energy_error([record], ZURICH, DECEMBER) == before
    assert before.corrected_error == pytest.approx(20.0)
    assert before.reached == 100.0


def test_no_energy_error_without_records() -> None:
    error = energy_error([], ZURICH, DECEMBER)
    assert (error.days, error.corrected_error) == (0, None)


PLANT = Plant((PLANE,), LATITUDE, LONGITUDE)
ZURICH = ZoneInfo("Europe/Zurich")


def learning_record(
    day: date, energy: float | None = 20000.0, produced_share: float = 0.5
) -> DayRecord:
    """A day measuring what its run forecast; producing half its energy."""
    record = day_record(day, produced_share)
    record.sunny = set(record.production)
    run = datetime(day.year, day.month, day.day, 5, tzinfo=UTC)
    total = round(sum(v[0] / v[1] for v in record.measured.values()), 1)
    record.runs = {run: RunRecord(DayForecast(total, None, None, MIXED), 1.0, energy)}
    record.production = {
        h: produced_share * (energy or 20000.0) / len(record.production)
        for h in record.production
    }
    return record


def test_learning_samples_without_plant() -> None:
    records = [learning_record(TODAY - timedelta(days=d)) for d in range(1, 4)]
    station = learning_samples(records, ZURICH)
    assert len(station) == 3
    assert {s.source for s in station} == {STATION}
    assert {s.ratio for s in station} == {1.0}
    # A plant without planes cannot compare.
    assert learning_samples(records, ZURICH, Plant((), LATITUDE, LONGITUDE)) == (
        station
    )


def test_learning_samples_of_the_production() -> None:
    day = TODAY - timedelta(days=1)
    (sample,) = learning_samples([learning_record(day)], ZURICH, PLANT)
    assert sample.source == PRODUCTION
    assert sample.forecast == 20000.0
    assert sample.measured == pytest.approx(10000.0)
    assert sample.ratio == pytest.approx(0.5)
    assert (sample.lead, sample.day_class, sample.share) == (MORNING, MIXED, 1.0)


def test_learning_samples_fall_back_to_the_station() -> None:
    day = TODAY - timedelta(days=1)
    # A run without energy (recorded before 1.7.0b5, or of zero energy).
    for energy in (None, 0.0):
        (sample,) = learning_samples([learning_record(day, energy)], ZURICH, PLANT)
        assert sample.source == STATION
        assert sample.ratio == 1.0
    # A sunny hour without production.
    record = learning_record(day)
    del record.production[min(record.production)]
    (sample,) = learning_samples([record], ZURICH, PLANT)
    assert sample.source == STATION
    # Neither production nor measurement of every sunny hour.
    del record.measured[min(record.measured)]
    assert learning_samples([record], ZURICH, PLANT) == []
    # Production without measurement is enough.
    record = learning_record(day)
    record.measured = {}
    (sample,) = learning_samples([record], ZURICH, PLANT)
    assert sample.source == PRODUCTION


def snow_record(
    back: int,
    produced_share: float,
    snowfall: float | None = None,
    snow_forecast: int | None = None,
) -> DayRecord:
    record = day_record(TODAY - timedelta(days=back), produced_share)
    record.snowfall = snowfall
    record.snow_forecast = snow_forecast
    return record


def test_day_factor() -> None:
    record = snow_record(1, 0.4)
    assert day_factor(record, PLANT) == pytest.approx(0.4)
    record.measured = {}
    assert day_factor(record, PLANT) is None


def test_snow_days() -> None:
    records = [
        snow_record(10, 1.0),  # The usual factor: 1.
        snow_record(9, 0.1, snowfall=5.0),  # Snow measured, modules covered.
        snow_record(8, 0.3),  # Still covered.
        snow_record(7, SNOW_CLEAR_SHARE - 0.01),  # Still covered.
        snow_record(6, SNOW_CLEAR_SHARE),  # Free again.
        snow_record(5, 0.3),  # Low without snow: the local weather.
        snow_record(4, 0.9, snow_forecast=6),  # Snow in the evening.
        snow_record(3, 0.2),  # Covered the day after: usual now 0.5.
        snow_record(2, 1.0),
        snow_record(1, 0.2, snowfall=0.9, snow_forecast=1),  # Not enough.
    ]
    expected = {TODAY - timedelta(days=back) for back in (9, 8, 7, 3)}
    assert snow_days(records, PLANT) == expected
    # In any order.
    assert snow_days(reversed(records), PLANT) == expected


def test_snow_days_relative_to_the_usual_factor() -> None:
    """A system that usually gives 40 % is free at 20 %."""
    snowy = [
        snow_record(4, 0.1, snowfall=2.0),
        snow_record(3, 0.19),
        snow_record(2, 0.2),
        snow_record(1, 0.1),
    ]
    records = [snow_record(back, 0.4) for back in range(31, 4, -1)] + snowy
    assert snow_days(records, PLANT) == {
        TODAY - timedelta(days=back) for back in (4, 3)
    }
    # Only the last 30 days count: older days of 1.0 do not raise the limit.
    records += [snow_record(back, 1.0) for back in range(60, 32, -1)]
    assert snow_days(records, PLANT) == {
        TODAY - timedelta(days=back) for back in (4, 3)
    }
    # Without days to compare, the limit is SNOW_CLEAR_SHARE.
    assert snow_days(snowy, PLANT) == {
        TODAY - timedelta(days=back) for back in (4, 3, 2, 1)
    }


def test_snow_days_end_with_an_hour_of_high_power() -> None:
    """The snow slid off in an hour of 20 % of the peak power (default)."""
    assert PLANT.snow_clear_power == DEFAULT_SNOW_CLEAR_POWER / 100
    peak = PLANT.snow_clear_power * PLANE.peak_power * 1000
    records = [
        snow_record(4, 0.1, snowfall=2.0),
        snow_record(3, 0.2),
        snow_record(2, 0.2),
        snow_record(1, 0.2),
    ]
    noon = max(records[1].production)
    records[1].production[noon] = peak - 1
    assert snow_days(records, PLANT) == {
        TODAY - timedelta(days=back) for back in (4, 3, 2, 1)
    }
    # The day itself still counts as covered; the days after are free.
    records[1].production[noon] = peak
    assert snow_days(records, PLANT) == {
        TODAY - timedelta(days=back) for back in (4, 3)
    }
    # The power is a setting: at 30 %, 20 % is not enough.
    plant = Plant((PLANE,), LATITUDE, LONGITUDE, 0.3)
    assert snow_days(records, plant) == {
        TODAY - timedelta(days=back) for back in (4, 3, 2, 1)
    }


def test_snow_days_end_after_the_last_snow() -> None:
    """Without a plant factor, a cover ends SNOW_MAX_DAYS after the snow."""
    records = [snow_record(back, 0.0) for back in range(30, 0, -1)]
    for record in records:
        record.measured = {}
    records[0].snowfall = 2.0
    first = records[0].day
    assert snow_days(records, PLANT) == {
        first + timedelta(days=d) for d in range(SNOW_MAX_DAYS + 1)
    }
    # New snow starts a new cover.
    records[10].snow_forecast = 5
    assert snow_days(records, PLANT) == {
        first + timedelta(days=d) for d in range(10 + SNOW_MAX_DAYS + 1)
    }


def test_snow_days_across_missing_days() -> None:
    """Days count by the date, not by the records."""
    records = [snow_record(5, 0.2, snowfall=2.0), snow_record(3, 0.2)]
    records[0].production = {h: 0.0 for h in records[0].production}
    assert snow_days(records, PLANT) == {
        TODAY - timedelta(days=5),
        TODAY - timedelta(days=3),
    }
    # A free day of snow in the evening covers the next day, not one later.
    records = [snow_record(5, 1.0, snowfall=2.0), snow_record(3, 0.2)]
    assert snow_days(records, PLANT) == set()


def test_snow_days_without_measurement() -> None:
    """Without a plant factor, the modules count as covered."""
    records = [snow_record(3, 1.0, snowfall=2.0), snow_record(2, 1.0)]
    records[0].measured = {}
    records[1].measured = {}
    assert snow_days(records, PLANT) == {
        TODAY - timedelta(days=3),
        TODAY - timedelta(days=2),
    }
    assert snow_days([snow_record(1, 1.0, snowfall=2.0)], PLANT) == set()


def test_snow_days_learn_from_the_station() -> None:
    day = TODAY - timedelta(days=1)
    record = learning_record(day)
    record.snowfall = 3.0
    record.production = {h: 0.0 for h in record.production}
    (sample,) = learning_samples([record], ZURICH, PLANT)
    assert sample.source == STATION
    assert sample.ratio == 1.0
    # Without snow, the low production is learned.
    record.snowfall = 0.0
    (sample,) = learning_samples([record], ZURICH, PLANT)
    assert sample.source == PRODUCTION
    assert sample.ratio == 0.0


def accuracy_record(
    day: date, forecast: float, produced: float | None, hours: int = 4
) -> DayRecord:
    """A day with the dashboard forecast and the production split over hours."""
    starts = [
        datetime(day.year, day.month, day.day, 9 + h, tzinfo=UTC) for h in range(hours)
    ]
    taken = datetime.combine(day - timedelta(days=1), datetime.min.time(), UTC)
    return DayRecord(
        day,
        "GRE",
        sunny=set(starts),
        production={} if produced is None else dict.fromkeys(starts, produced / hours),
        dashboard=DashboardForecast(
            taken, taken, dict.fromkeys(starts, forecast / hours)
        ),
    )


def test_dashboard_accuracy() -> None:
    records = [
        # Too high by 2 kWh, then too low by 1 kWh.
        accuracy_record(TODAY - timedelta(days=1), 12000.0, 10000.0),
        accuracy_record(TODAY - timedelta(days=2), 9000.0, 10000.0),
    ]
    accuracy = dashboard_accuracy(records, TODAY, 7, set())
    assert accuracy == DashboardAccuracy(
        days=2, forecast=21000.0, produced=20000.0, bias=5.0, error=15.0
    )


def test_dashboard_accuracy_leaves_out_what_is_not_known() -> None:
    day = TODAY - timedelta(days=1)
    complete = accuracy_record(day, 12000.0, 10000.0)
    # Today is not over; the day 7 days ago is out of the window.
    today = accuracy_record(TODAY, 1.0, 5000.0)
    old = accuracy_record(TODAY - timedelta(days=8), 1.0, 5000.0)
    in_window = accuracy_record(TODAY - timedelta(days=7), 10000.0, 10000.0)
    # A day without its production, one missing an hour of sun, one
    # without dashboard forecast and one with snow.
    no_production = accuracy_record(TODAY - timedelta(days=2), 1.0, None)
    missing_hour = accuracy_record(TODAY - timedelta(days=3), 1.0, 5000.0)
    missing_hour.production.popitem()
    no_dashboard = accuracy_record(TODAY - timedelta(days=4), 1.0, 5000.0)
    no_dashboard.dashboard = None
    snow = accuracy_record(TODAY - timedelta(days=5), 8000.0, 0.0)
    records = [
        complete,
        today,
        old,
        in_window,
        no_production,
        missing_hour,
        no_dashboard,
        snow,
    ]
    accuracy = dashboard_accuracy(records, TODAY, 7, {snow.day})
    assert accuracy.days == 2
    assert accuracy.bias == 10.0
    assert accuracy.error == 10.0
    # Over 30 days the old day counts too.
    assert dashboard_accuracy(records, TODAY, 30, {snow.day}).days == 3


def test_no_dashboard_accuracy_without_production() -> None:
    assert dashboard_accuracy([], TODAY, 7, set()) == DashboardAccuracy(
        0, 0.0, 0.0, None, None
    )
    # Nothing produced, without snow: no percentage of nothing.
    dark = accuracy_record(TODAY - timedelta(days=1), 500.0, 0.0)
    accuracy = dashboard_accuracy([dark], TODAY, 7, set())
    assert accuracy.days == 1
    assert accuracy.bias is None
    assert accuracy.error is None
