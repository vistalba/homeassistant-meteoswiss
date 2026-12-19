"""Tests of the correction model by the weather situation (no Home Assistant)."""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.meteoswiss.calibration import learning_samples
from custom_components.meteoswiss.correction import (
    CORRECTION_CAUTIOUS,
    CORRECTION_EXPECTED,
    CORRECTION_OFF,
    CORRECTION_PESSIMISTIC,
    DAY_BEFORE,
    DAYS_AHEAD,
    ERROR_DAYS,
    FOG,
    INTRADAY,
    MAX_FACTOR,
    MIN_FACTOR,
    MIN_FORECAST,
    MIXED,
    MORNING,
    OVERCAST,
    PROFILE_EVENING,
    PROFILE_MORNING,
    SHRINK_DAYS,
    SNOW_ICONS,
    SNOW_MIN_HOURS,
    SNOW_MIN_PRECIPITATION,
    SUNNY,
    DashboardForecast,
    DayForecast,
    DayRecord,
    LeadForecast,
    RunRecord,
    Sample,
    Snapshot,
    clear_sky,
    correction_factor,
    dashboard_due,
    day_forecast,
    day_start,
    due_profile,
    forecast_error,
    lead_forecasts,
    lead_of,
    measurement_hour,
    snow_hours,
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
# Runs: 2026-12-03 23 UTC is 24 hours before the day (CET).
RUN_DAYS_AHEAD = datetime(2026, 12, 3, 23, tzinfo=UTC)
RUN_DAY_BEFORE = datetime(2026, 12, 4, 17, tzinfo=UTC)
RUN_MORNING = datetime(2026, 12, 5, 5, tzinfo=UTC)
RUN_INTRADAY = datetime(2026, 12, 5, 11, tzinfo=UTC)


def clear_day(
    share: float, low_cloud: float | None = None, symbol: int | None = None
) -> dict[datetime, Radiation]:
    """Return a forecast of the day with share of the clear-sky radiation."""
    return {
        start: Radiation(
            share
            * clear_sky(
                sun_position(start + timedelta(minutes=30), LATITUDE, LONGITUDE)[0]
            ),
            None,
            None,
            low_cloud,
            symbol,
        )
        for start in HOURS
    }


def run(total: float, day_class: str = FOG, factor: float = 1.0) -> RunRecord:
    return RunRecord(DayForecast(total, 0.8, 0.0, day_class), factor)


def record(
    forecast: float = 900.0,
    measured: float = 30.0,
    values: int = 6,
    runs: dict[datetime, RunRecord] | None = None,
) -> DayRecord:
    """A day measured with the same radiation in every daylight hour."""
    return DayRecord(
        day=DAY,
        station="GRE",
        runs={RUN_MORNING: run(forecast)} if runs is None else runs,
        sunny=set(HOURS),
        measured={start: [measured * values, values] for start in HOURS},
    )


def sample(
    day: date,
    ratio: float,
    lead: str = MORNING,
    day_class: str = FOG,
    factor: float = 1.0,
    share: float = 1.0,
) -> Sample:
    return Sample(day, lead, day_class, 1000.0, 1000.0 * ratio, factor, share)


def test_clear_sky() -> None:
    assert clear_sky(0) == 0
    assert clear_sky(-10) == 0
    assert clear_sky(90) == pytest.approx(1098 * math.exp(-0.057))
    assert 0 < clear_sky(10) < clear_sky(30) < clear_sky(60)


@pytest.mark.parametrize(
    ("share", "low_cloud", "symbol", "icon", "expected"),
    [
        # Without clouds and symbols of the point: the symbol of the app.
        (1.0, None, None, 28, FOG),
        (0.2, None, None, 27, FOG),
        (0.5, None, None, 128, FOG),
        (1.0, None, None, 1, SUNNY),
        (0.65, None, None, None, SUNNY),  # At the limit.
        (0.64, None, None, None, MIXED),  # Just below.
        (0.35, None, None, None, MIXED),  # At the limit.
        (0.34, None, None, None, OVERCAST),  # Just below.
        (0.0, None, None, 5, OVERCAST),
        # Low clouds with sun forecast: fog; the app is not asked then.
        (0.7, 0.6, 2, None, FOG),  # At the limit.
        (0.7, 0.59, 2, 28, SUNNY),  # Just below.
        (0.5, 0.9, 5, None, FOG),
        # Low clouds without sun forecast: overcast (rain, thick stratus).
        (0.2, 0.9, 5, None, OVERCAST),
        # Fog symbols of the point: fog, even overcast.
        (0.2, 0.1, 28, None, FOG),
        (0.9, None, 127, None, FOG),
        (0.9, 0.0, 1, None, SUNNY),
    ],
)
def test_day_forecast_class(
    share: float,
    low_cloud: float | None,
    symbol: int | None,
    icon: int | None,
    expected: str,
) -> None:
    forecast = day_forecast(
        clear_day(share, low_cloud, symbol), LATITUDE, LONGITUDE, icon
    )
    assert forecast.day_class == expected


def test_day_forecast_values() -> None:
    hours = clear_day(0.5, 0.25, 2)
    night = datetime(2026, 12, 5, 2, tzinfo=UTC)
    # At night: no sun, clouds and symbols do not count.
    hours[night] = Radiation(0.0, 0.0, 0.0, 1.0, 28)
    forecast = day_forecast(hours, LATITUDE, LONGITUDE)
    assert forecast.total == pytest.approx(
        sum(h.global_radiation or 0 for h in hours.values()), abs=0.1
    )
    assert forecast.low_cloud == 0.25
    assert forecast.fog_symbols == 0
    # Half the sunny hours with fog symbols: fog.
    for start in HOURS[::2]:
        hours[start] = Radiation(100.0, None, None, None, 28)
    assert day_forecast(hours, LATITUDE, LONGITUDE).fog_symbols == pytest.approx(
        5 / 9, abs=0.01
    )
    assert day_forecast(hours, LATITUDE, LONGITUDE).day_class == FOG


def test_day_forecast_without_daylight() -> None:
    night = {datetime(2026, 12, 5, 1, tzinfo=UTC): Radiation(0.0, 0.0, 0.0, 1.0, 28)}
    forecast = day_forecast(night, LATITUDE, LONGITUDE)
    assert forecast == DayForecast(0.0, None, None, MIXED)
    assert day_forecast({}, LATITUDE, LONGITUDE).day_class == MIXED


def test_day_forecast_with_missing_values() -> None:
    hours = dict.fromkeys(HOURS, Radiation(None, None, None))
    assert day_forecast(hours, LATITUDE, LONGITUDE).day_class == OVERCAST


@pytest.mark.parametrize(
    ("run_time", "day", "lead"),
    [
        (RUN_DAYS_AHEAD, DAY, DAYS_AHEAD),  # Exactly 24 hours.
        (datetime(2026, 12, 3, 23, 1, tzinfo=UTC), DAY, DAY_BEFORE),
        (datetime(2026, 12, 2, 23, 0, tzinfo=UTC), DAY, DAYS_AHEAD),
        (RUN_DAY_BEFORE, DAY, DAY_BEFORE),
        (datetime(2026, 12, 4, 22, 59, tzinfo=UTC), DAY, DAY_BEFORE),
        (datetime(2026, 12, 4, 23, 0, tzinfo=UTC), DAY, MORNING),  # Midnight.
        (RUN_MORNING, DAY, MORNING),
        (datetime(2026, 12, 5, 8, 59, tzinfo=UTC), DAY, MORNING),  # 09:59.
        (datetime(2026, 12, 5, 9, 0, tzinfo=UTC), DAY, INTRADAY),  # 10:00.
        (RUN_INTRADAY, DAY, INTRADAY),
        # Summer time: midnight is 22 UTC.
        (datetime(2026, 7, 4, 22, 0, tzinfo=UTC), date(2026, 7, 5), MORNING),
        (datetime(2026, 7, 4, 21, 0, tzinfo=UTC), date(2026, 7, 5), DAY_BEFORE),
        (datetime(2026, 7, 5, 8, 0, tzinfo=UTC), date(2026, 7, 5), INTRADAY),
    ],
)
def test_lead_of(run_time: datetime, day: date, lead: str) -> None:
    assert lead_of(day, run_time, ZURICH) == lead


def test_day_start() -> None:
    assert day_start(DAY, ZURICH) == datetime(2026, 12, 4, 23, tzinfo=UTC)
    assert day_start(date(2026, 3, 29), ZURICH) == datetime(2026, 3, 28, 23, tzinfo=UTC)
    assert day_start(date(2026, 3, 30), ZURICH) == datetime(2026, 3, 29, 22, tzinfo=UTC)


def test_measured_total() -> None:
    assert record(measured=30).measured_total() == pytest.approx(30 * len(HOURS))
    # No forecast with sun: nothing to compare with.
    no_sun = record()
    no_sun.sunny = set()
    assert no_sun.measured_total() is None


def test_measured_total_needs_every_sunny_hour() -> None:
    day = record()
    del day.measured[HOURS[3]]
    assert day.measured_total() is None


@pytest.mark.parametrize(("values", "complete"), [(1, False), (2, True), (6, True)])
def test_measured_total_needs_values_in_each_hour(values: int, complete: bool) -> None:
    assert (record(values=values).measured_total() is not None) is complete


def test_measured_total_counts_measured_light_outside_sunny_hours() -> None:
    day = record()
    day.measured[datetime(2026, 12, 5, 6, tzinfo=UTC)] = [12.0, 6.0]
    assert day.measured_total() == pytest.approx(30 * len(HOURS) + 2)


def test_record_round_trip() -> None:
    day = record(
        runs={
            RUN_MORNING: run(900.0, FOG, 0.5),
            RUN_DAY_BEFORE: RunRecord(DayForecast(800.0, None, None, SUNNY), 1.0),
        }
    )
    day.production = {HOURS[2]: 1234.5}
    day.snowfall = 1.5
    day.snow_forecast = 3
    day.profiles = {
        PROFILE_MORNING: Snapshot(
            taken_at=RUN_MORNING + timedelta(hours=2),
            run=RUN_MORNING,
            icon=None,
            day_class=FOG,
            factor=0.5,
            hours=dict.fromkeys(HOURS, 100.0),
            low_cloud=dict.fromkeys(HOURS, 0.9),
        )
    }
    day.dashboard = DashboardForecast(
        taken_at=RUN_DAY_BEFORE + timedelta(hours=1),
        run=RUN_DAY_BEFORE,
        energy=dict.fromkeys(HOURS, 2500.0),
    )
    assert DayRecord.from_dict(day.as_dict()) == day


def test_stored_record() -> None:
    """Values by the hour are stored as series from the first hour."""
    day = DayRecord(
        DAY,
        "GRE",
        runs={RUN_MORNING: RunRecord(DayForecast(900.0, 0.8, None, FOG), 0.5)},
        sunny={HOURS[0], HOURS[1]},
        profiles={
            PROFILE_MORNING: Snapshot(
                taken_at=RUN_MORNING,
                run=RUN_MORNING,
                icon=27,
                day_class=FOG,
                factor=0.5,
                hours={HOURS[0]: 12.0, HOURS[1]: 101.25},
                low_cloud={HOURS[1]: 0.875},
            )
        },
        measured={
            datetime(2026, 12, 5, 6, tzinfo=UTC): [0.0, 6.0],
            HOURS[1]: [612.34, 5.0],
        },
        production={HOURS[0]: 1500.0},
    )
    assert day.as_dict() == {
        "day": "2026-12-05",
        "station": "GRE",
        "first": "2026-12-05T06:00:00+00:00",
        "runs": {"2026-12-05T05:00:00+00:00": "900 0.8 - fog 0.5 -"},
        "leads": [],
        "sunny": "- 1 1",
        "profiles": {
            PROFILE_MORNING: {
                "taken_at": "2026-12-05T05:00:00+00:00",
                "run": "2026-12-05T05:00:00+00:00",
                "icon": 27,
                "class": FOG,
                "factor": 0.5,
                "radiation": "- 12 101.2",
                "low_cloud": "- - 0.88",
            }
        },
        "measured": "0 - 612.3",
        "measured_count": "6 - 5",
        "production": "- 1500",
        "snowfall": None,
        "snow_forecast": None,
    }
    restored = DayRecord.from_dict(day.as_dict())
    assert restored.measured[HOURS[1]] == [612.3, 5.0]
    assert restored.profiles[PROFILE_MORNING].low_cloud == {HOURS[1]: 0.88}
    # No dashboard forecast: nothing stored for it.
    assert restored.dashboard is None


def test_stored_dashboard_forecast() -> None:
    """The energy shown, in whole Wh, as a series of the record."""
    day = DayRecord(
        DAY,
        dashboard=DashboardForecast(
            taken_at=RUN_DAY_BEFORE + timedelta(minutes=5),
            run=RUN_DAY_BEFORE,
            energy={HOURS[0]: 250.4, HOURS[1]: 2101.5},
        ),
    )
    data = day.as_dict()
    assert data["first"] == HOURS[0].isoformat()
    assert data["dashboard"] == {
        "taken_at": (RUN_DAY_BEFORE + timedelta(minutes=5)).isoformat(),
        "run": RUN_DAY_BEFORE.isoformat(),
        "energy": "250 2102",
    }
    restored = DayRecord.from_dict(data)
    assert restored.dashboard is not None
    assert restored.dashboard.energy == {HOURS[0]: 250.0, HOURS[1]: 2102.0}


def test_dashboard_forecast_of_the_test_build_1_7_0b9() -> None:
    """1.7.0b9 stored the energy in the profile of the evening."""
    day = DayRecord(
        DAY,
        profiles={
            PROFILE_EVENING: Snapshot(
                taken_at=RUN_DAY_BEFORE,
                run=RUN_DAY_BEFORE,
                icon=None,
                day_class=FOG,
                factor=1.0,
                hours={HOURS[0]: 12.0, HOURS[1]: 100.0},
            )
        },
    )
    data = day.as_dict()
    data["profiles"][PROFILE_EVENING]["energy"] = "300 2000"
    restored = DayRecord.from_dict(data)
    assert restored.dashboard == DashboardForecast(
        taken_at=RUN_DAY_BEFORE,
        run=RUN_DAY_BEFORE,
        energy={HOURS[0]: 300.0, HOURS[1]: 2000.0},
    )
    # Stored again, it moves to its own place.
    again = restored.as_dict()
    assert "energy" not in again["profiles"][PROFILE_EVENING]
    assert DayRecord.from_dict(again) == restored


@pytest.mark.parametrize(
    ("local_now", "day_before", "due"),
    [
        # The day before, from 18:00 on.
        ("2026-12-04T17:59", True, False),
        ("2026-12-04T18:00", True, True),
        ("2026-12-04T23:59", True, True),
        # Not on the day itself, nor two days before.
        ("2026-12-05T18:00", True, False),
        ("2026-12-03T18:00", True, False),
        # The day itself.
        ("2026-12-05T17:59", False, False),
        ("2026-12-05T18:00", False, True),
        ("2026-12-04T18:00", False, False),
    ],
)
def test_dashboard_due(local_now: str, day_before: bool, due: bool) -> None:
    now = datetime.fromisoformat(local_now).replace(tzinfo=ZoneInfo("Europe/Zurich"))
    assert dashboard_due(DAY, now, day_before, time(18, 0)) is due


def test_run_with_energy() -> None:
    run_record = RunRecord(DayForecast(900.0, None, 0.5, FOG), 0.8, 12345.6)
    assert run_record.as_text() == "900 - 0.5 fog 0.8 12345.6"
    assert RunRecord.from_text(run_record.as_text()) == run_record
    # Runs of 1.7.0b3 have no energy.
    assert RunRecord.from_text("900 - 0.5 fog 0.8").energy is None
    lead = LeadForecast(MORNING, DayForecast(900.0, None, 0.5, FOG), 0.8, 0.5, 100.0)
    assert lead.as_text() == "morning 900 - 0.5 fog 0.8 100 0.5"
    assert LeadForecast.from_text(lead.as_text()) == lead
    assert LeadForecast.from_text("morning 900 - 0.5 fog 0.8 0.5").energy is None


def test_compacted_energy_is_the_median() -> None:
    forecast = DayForecast(900.0, None, None, FOG)
    day = record(
        runs={
            RUN_MORNING: RunRecord(forecast, 1.0, 3000.0),
            RUN_MORNING + timedelta(hours=1): RunRecord(forecast, 1.0, 5000.0),
            RUN_MORNING + timedelta(hours=2): RunRecord(forecast, 1.0, None),
            RUN_DAY_BEFORE: RunRecord(forecast, 1.0, None),
        }
    )
    day.compact(ZURICH)
    energies = {lead.lead: lead.energy for lead in day.leads}
    assert energies == {MORNING: 4000.0, DAY_BEFORE: None}


def test_stored_empty_record() -> None:
    day = DayRecord(DAY)
    data = day.as_dict()
    assert data["first"] is None
    assert data["measured"] == ""
    assert DayRecord.from_dict(data) == day


def test_stored_day_of_25_hours() -> None:
    """The last Sunday of October has 25 hours (CEST to CET)."""
    start = day_start(date(2026, 10, 25), ZURICH)
    hours = [start + timedelta(hours=i) for i in range(25)]
    day = DayRecord(
        date(2026, 10, 25), measured={h: [float(i), 6.0] for i, h in enumerate(hours)}
    )
    assert DayRecord.from_dict(day.as_dict()) == day


@pytest.mark.parametrize(
    "change",
    [
        {"measured": "1 2"},  # Counts of one hour, sums of two.
        {"first": None},  # Series without their first hour.
        {"measured": " ".join(["1"] * 26), "measured_count": " ".join(["6"] * 26)},
        {"production": "1 x"},
        {"sunny": "1,1"},
        {"leads": ["morning 900 - - fog 1"]},
        {"leads": ["soon 900 - - fog 1 1"]},
        {"leads": [["morning", 900]]},
        {"runs": {"2026-12-05T05:00:00+00:00": "1 2"}},
        {"runs": {"2026-12-05T05:00:00+00:00": "900 - - rain 1"}},
        {"runs": {"2026-12-05T05:00:00+00:00": [900, None, None, "fog", 1]}},
        {"snowfall": "much"},
        {"snow_forecast": "x"},
    ],
)
def test_stored_record_invalid(change: dict[str, object]) -> None:
    data = {
        **DayRecord(DAY, measured={HOURS[0]: [6.0, 6.0]}).as_dict(),
        "production": "1",
        **change,
    }
    with pytest.raises((KeyError, ValueError)):
        DayRecord.from_dict(data)


def test_record_of_the_first_beta() -> None:
    """Records of 1.7.0b2 have profiles only: runs and sunny hours follow."""
    old = {
        "day": "2026-12-05",
        "station": "GRE",
        "snapshots": {
            "ahead": {
                "taken_at": "2026-12-04T17:00:01+00:00",
                "run": "2026-12-04T16:00:00+00:00",
                "icon": 3,
                "class": "mixed",
                "factor": 1.0,
                "hours": {
                    "2026-12-05T10:00:00+00:00": 300.0,
                    "2026-12-05T20:00:00+00:00": 0.0,
                },
            },
            "morning": {
                "taken_at": "2026-12-05T06:00:01+00:00",
                "run": "2026-12-05T05:00:00+00:00",
                "icon": 3,
                "class": "",
                "factor": 1.0,
                "hours": {"2026-12-05T11:00:00+00:00": 200.0},
            },
        },
        "measured": {"2026-12-05T10:00:00+00:00": [600.0, 6]},
    }
    day = DayRecord.from_dict(old)
    assert day.runs == {
        datetime(2026, 12, 4, 16, tzinfo=UTC): RunRecord(
            DayForecast(300.0, None, None, MIXED), 1.0
        )
    }  # A class unknown in 1.7.0b2 gives no run.
    assert day.sunny == {
        datetime(2026, 12, 5, 10, tzinfo=UTC),
        datetime(2026, 12, 5, 11, tzinfo=UTC),
    }
    assert set(day.profiles) == {PROFILE_EVENING, PROFILE_MORNING}


def test_record_without_snow() -> None:
    """Records of 1.7.0b5 and before have nothing of snow."""
    data = record().as_dict()
    del data["snowfall"], data["snow_forecast"]
    restored = DayRecord.from_dict(data)
    assert restored.snowfall is None
    assert restored.snow_forecast is None
    assert not restored.snowy()


def test_snow_icons() -> None:
    assert {8, 22, 116, 122} <= SNOW_ICONS
    # Sleet, rain and fog are not snow.
    assert not {7, 10, 6, 27, 127} & SNOW_ICONS


def test_snow_hours() -> None:
    hours = clear_day(0.2, symbol=22)
    assert snow_hours(hours, None) == len(HOURS)
    hours[HOURS[0]] = Radiation(0.0, None, None, None, 5)
    hours[HOURS[1]] = Radiation(0.0, None, None, None, None)
    assert snow_hours(hours, 22) == len(HOURS) - 2
    # Without symbols, the symbol of the day decides.
    assert snow_hours(clear_day(0.2), 22) == SNOW_MIN_HOURS
    assert snow_hours(clear_day(0.2), 5) == 0
    assert snow_hours(clear_day(0.2), None) is None
    assert snow_hours({}, None) is None


@pytest.mark.parametrize(
    ("snowfall", "snow_forecast", "snowy"),
    [
        (None, None, False),
        (0.0, 0, False),
        (SNOW_MIN_PRECIPITATION - 0.1, SNOW_MIN_HOURS - 1, False),
        (SNOW_MIN_PRECIPITATION, None, True),
        (None, SNOW_MIN_HOURS, True),
        (0.0, SNOW_MIN_HOURS + 1, True),
    ],
)
def test_snowy(snowfall: float | None, snow_forecast: int | None, snowy: bool) -> None:
    day = DayRecord(DAY, snowfall=snowfall, snow_forecast=snow_forecast)
    assert day.snowy() is snowy


def test_record_from_minimal_data() -> None:
    assert DayRecord.from_dict({"day": "2026-12-05"}) == DayRecord(DAY)


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"day": "5.12.2026"},
        {"day": "2026-12-05", "measured": {"x": [1, 1]}},
        {"day": "2026-12-05", "snapshots": {"ahead": {"run": "x"}}},
    ],
)
def test_record_from_invalid_data(data: dict[str, object]) -> None:
    with pytest.raises((KeyError, ValueError)):
        DayRecord.from_dict(data)


def test_samples() -> None:
    day = record(
        measured=30,
        runs={
            RUN_DAYS_AHEAD: run(1000.0, SUNNY),
            RUN_DAY_BEFORE: run(900.0),
            RUN_DAY_BEFORE + timedelta(hours=1): run(700.0, factor=0.5),
            RUN_DAY_BEFORE + timedelta(hours=2): run(800.0, factor=0.7),
            RUN_DAY_BEFORE + timedelta(hours=3): run(600.0, SUNNY),
            RUN_MORNING: run(270.0, OVERCAST),
            RUN_INTRADAY: run(MIN_FORECAST - 1, OVERCAST),  # Too small.
        },
    )
    found = {(s.lead, s.day_class): s for s in learning_samples([day], ZURICH)}
    assert set(found) == {
        (DAYS_AHEAD, SUNNY),
        (DAY_BEFORE, FOG),
        (DAY_BEFORE, SUNNY),
        (MORNING, OVERCAST),
    }
    fog = found[(DAY_BEFORE, FOG)]
    # The median of three runs; they are three of four of the day before.
    assert fog.forecast == 800
    assert fog.factor == 0.7
    assert fog.share == 0.75
    assert fog.measured == pytest.approx(270)
    assert fog.ratio == pytest.approx(270 / 800)
    assert found[(DAY_BEFORE, SUNNY)].share == 0.25
    assert found[(MORNING, OVERCAST)].ratio == pytest.approx(1)


def test_compacted_record_gives_the_same_samples() -> None:
    runs = {
        RUN_DAYS_AHEAD: run(1000.0, SUNNY),
        RUN_DAY_BEFORE: run(900.0, factor=0.71),
        RUN_DAY_BEFORE + timedelta(hours=1): RunRecord(
            DayForecast(700.0, None, None, FOG), 0.5
        ),
        RUN_DAY_BEFORE + timedelta(hours=2): RunRecord(
            DayForecast(800.0, 0.6, 1.0, FOG), 0.7
        ),
        RUN_MORNING: run(270.0, OVERCAST),
        RUN_INTRADAY: run(MIN_FORECAST - 1, OVERCAST),
    }
    day = record(measured=30, runs=dict(runs))
    before = learning_samples([day], ZURICH)
    assert day.compact(ZURICH)
    assert day.runs == {}
    assert learning_samples([day], ZURICH) == before
    assert not day.compact(ZURICH)  # Once.
    fog = next(lead for lead in day.leads if lead.forecast.day_class == FOG)
    # Medians of the runs that know the values.
    assert fog == LeadForecast(DAY_BEFORE, DayForecast(800.0, 0.7, 0.5, FOG), 0.7, 1.0)
    assert [(lead.lead, lead.forecast.day_class) for lead in day.leads] == [
        (DAYS_AHEAD, SUNNY),
        (DAY_BEFORE, FOG),
        (MORNING, OVERCAST),
    ]
    # Kept through storing.
    assert DayRecord.from_dict(day.as_dict()) == day


def test_lead_forecasts_without_runs() -> None:
    assert lead_forecasts(DAY, {}, ZURICH) == []
    assert record(runs={}).lead_forecasts(ZURICH) == []


def test_samples_skip_incomplete_days() -> None:
    assert learning_samples([record(values=1)], ZURICH) == []
    assert learning_samples([record(runs={})], ZURICH) == []


def test_samples_at_the_minimum_forecast() -> None:
    assert len(learning_samples([record(forecast=MIN_FORECAST)], ZURICH)) == 1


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
        sample(DAY, 0.2, lead=DAY_BEFORE),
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
        sample(date(2026, 12, 9), 0.1, lead=DAY_BEFORE),
        sample(today, 0.1),
    ]
    error = forecast_error(found, today)
    assert error.days == 2
    assert error.raw_error == pytest.approx(100 * 500 / 1500, abs=0.1)
    assert error.corrected_error == pytest.approx(100 * 200 / 1500, abs=0.1)
    assert error.reached == 100
    before = forecast_error(found, today, DAY_BEFORE)
    assert before.days == 1
    assert before.reached == 0


def test_forecast_error_of_a_day_in_two_classes() -> None:
    """A day counts once, split by the share of its runs."""
    today = date(2026, 12, 10)
    split = [
        sample(date(2026, 12, 9), 0.5, factor=0.5, share=0.75),
        sample(date(2026, 12, 9), 0.5, day_class=SUNNY, share=0.25),
    ]
    error = forecast_error(split, today)
    assert error.days == 1
    # Raw: 500 of 500 in both; corrected: 0 in 3/4, 500 in 1/4.
    assert error.raw_error == 100
    assert error.corrected_error == 25
    assert error.reached == 75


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


def test_factor_counts_a_split_day_once() -> None:
    today = date(2026, 12, 6)
    split = [
        sample(DAY, 0.2, share=0.25),
        sample(DAY, 1.0, day_class=SUNNY, share=0.75),
    ]
    factor = correction_factor(split, today, today, FOG, MORNING, CORRECTION_EXPECTED)
    assert factor.days == 1
    assert factor.effective_days == pytest.approx(0.2, abs=0.05)


def test_factor_keeps_the_forecast() -> None:
    forecast = DayForecast(900.0, 0.8, 0.0, FOG)
    factor = correction_factor(
        [], DAY, DAY, FOG, MORNING, CORRECTION_CAUTIOUS, forecast
    )
    assert factor.forecast is forecast


@pytest.mark.parametrize(
    ("now", "day", "profile"),
    [
        ("2026-12-04T17:59", DAY, None),
        ("2026-12-04T18:00", DAY, PROFILE_EVENING),
        ("2026-12-04T23:59", DAY, PROFILE_EVENING),
        ("2026-12-04T18:00", DAY + timedelta(days=1), None),
        ("2026-12-05T00:00", DAY, None),
        ("2026-12-05T06:59", DAY, None),
        ("2026-12-05T07:00", DAY, PROFILE_MORNING),
        ("2026-12-05T08:59", DAY, PROFILE_MORNING),
        ("2026-12-05T09:00", DAY, None),
        ("2026-12-05T07:00", DAY + timedelta(days=1), None),
    ],
)
def test_due_profile(now: str, day: date, profile: str | None) -> None:
    local = datetime.fromisoformat(now).replace(tzinfo=ZURICH)
    assert due_profile(day, local) == profile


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
