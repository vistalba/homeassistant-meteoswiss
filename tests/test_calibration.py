"""Tests of the comparison of production and measured radiation (no Home Assistant)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.meteoswiss.calibration import (
    COMPARISON_DAYS,
    MIN_EXPECTED,
    PlantComparison,
    energy_error,
    expected_energy,
    plant_comparison,
    produced_total,
)
from custom_components.meteoswiss.correction import (
    ERROR_DAYS,
    FOG,
    MIXED,
    MORNING,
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
    # Two planes, twice; a learned correction is not applied.
    corrected = PVPlane(
        peak_power=10.0, tilt=30.0, azimuth=180.0, performance_ratio=0.8, correction=0.5
    )
    assert expected_energy(
        [PLANE, corrected], 800.0, noon, LATITUDE, LONGITUDE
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
