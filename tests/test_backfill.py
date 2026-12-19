"""Tests of the TEMPORARY backfill of the dashboard forecast (see backfill.py)."""

from __future__ import annotations

from datetime import UTC, date, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from custom_components.meteoswiss.backfill import backfill
from custom_components.meteoswiss.calibration import expected_energy
from custom_components.meteoswiss.correction import (
    MIXED,
    PROFILE_EVENING,
    DashboardForecast,
    DayForecast,
    DayRecord,
    RunRecord,
    Snapshot,
)
from custom_components.meteoswiss.energy import async_get_solar_forecast
from custom_components.meteoswiss.solar import PVPlane

from .conftest import MeteoSwissAPI
from .solar_helpers import (
    SOLAR_NOW,
    plane_subentry_data,
    solar_entry,
    solar_subentry_data,
)
from .test_correction_records import stored

ZONE = ZoneInfo("Europe/Zurich")
LATITUDE, LONGITUDE = 47.2088, 7.5323
PLANE = PVPlane(peak_power=10.0, tilt=30.0, azimuth=180.0, performance_ratio=0.8)
DAY = date(2026, 12, 4)
HOURS = [datetime(2026, 12, 4, h, tzinfo=UTC) for h in range(8, 15)]
# 18:00 of the day before is 17 UTC: the runs of 15 and 16 UTC were shown.
RUN_15 = datetime(2026, 12, 3, 15, tzinfo=UTC)
RUN_16 = datetime(2026, 12, 3, 16, tzinfo=UTC)
RUN_17 = datetime(2026, 12, 3, 17, tzinfo=UTC)
NOW = datetime(2026, 12, 5, 10, tzinfo=UTC)


def record(day: date = DAY) -> DayRecord:
    forecast = DayForecast(800.0, None, None, MIXED)
    return DayRecord(
        day,
        "GRE",
        runs={
            RUN_15: RunRecord(forecast, 1.0, 9000.0),
            RUN_16: RunRecord(forecast, 0.9, 10000.0),
            RUN_17: RunRecord(forecast, 1.0, 50000.0),
        },
        profiles={
            PROFILE_EVENING: Snapshot(
                taken_at=RUN_17,
                run=RUN_16,
                icon=None,
                day_class=MIXED,
                factor=0.9,
                hours={h: 100.0 + 50 * i for i, h in enumerate(HOURS)},
            )
        },
    )


def fill(records: list[DayRecord], **kwargs: Any) -> list[date]:
    arguments: dict[str, Any] = {
        "planes": [PLANE],
        "day_before": True,
        "at": time(18, 0),
        "now": NOW,
    }
    arguments.update(kwargs)
    return backfill(
        records,
        arguments["planes"],
        LATITUDE,
        LONGITUDE,
        arguments["day_before"],
        arguments["at"],
        arguments["now"],
        ZONE,
    )


def test_backfill() -> None:
    """The day's energy of the run shown, spread like the radiation."""
    day = record()
    assert fill([day]) == [DAY]
    assert day.dashboard is not None
    assert day.dashboard.run == RUN_16
    assert day.dashboard.taken_at == datetime(2026, 12, 3, 18, tzinfo=ZONE)
    assert sum(day.dashboard.energy.values()) == pytest.approx(9000.0, abs=4)
    shape = {
        h: expected_energy([PLANE], 100.0 + 50 * i, h, LATITUDE, LONGITUDE)
        for i, h in enumerate(HOURS)
    }
    for h in HOURS:
        assert day.dashboard.energy[h] == round(9000.0 * shape[h] / sum(shape.values()))
    # Once: a day with a dashboard forecast is kept.
    taken = day.dashboard
    assert fill([day]) == []
    assert day.dashboard is taken


def test_backfill_of_the_day_itself() -> None:
    day = record()
    # 09:00 local is 08 UTC: the run of 07 UTC is shown, not that of 08 UTC.
    run_07 = datetime(2026, 12, 4, 7, tzinfo=UTC)
    run_08 = datetime(2026, 12, 4, 8, tzinfo=UTC)
    forecast = DayForecast(800.0, None, None, MIXED)
    day.runs[run_07] = RunRecord(forecast, 1.0, 7000.0)
    day.runs[run_08] = RunRecord(forecast, 1.0, 8000.0)
    assert fill([day], day_before=False, at=time(9, 0)) == [DAY]
    assert day.dashboard is not None
    assert day.dashboard.run == run_07
    assert sum(day.dashboard.energy.values()) == pytest.approx(7000.0, abs=4)


def test_nothing_to_fill() -> None:
    # Not yet due.
    assert fill([record()], now=datetime(2026, 12, 3, 16, 59, tzinfo=UTC)) == []
    # No planes.
    assert fill([record()], planes=[]) == []
    # No run shown before the time, or none with energy.
    early = record()
    assert fill([early], at=time(16, 0)) == []
    no_energy = record()
    no_energy.runs = {
        run: RunRecord(r.forecast, r.factor) for run, r in no_energy.runs.items()
    }
    assert fill([no_energy]) == []
    # No evening profile, or no light in it.
    no_profile = record()
    no_profile.profiles = {}
    assert fill([no_profile]) == []
    dark = record()
    dark.profiles[PROFILE_EVENING].hours = dict.fromkeys(HOURS, 0.0)
    assert fill([dark]) == []
    # Already there.
    there = record()
    there.dashboard = DashboardForecast(RUN_17, RUN_16, {HOURS[0]: 1.0})
    assert fill([there]) == []


async def test_backfill_at_start(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    hass_storage: dict[str, Any],
    freezer: FrozenDateTimeFactory,
) -> None:
    """Recorded days show in the dashboard after the start."""
    freezer.move_to(SOLAR_NOW)
    await hass.config.async_set_time_zone("Europe/Zurich")
    entry = solar_entry(hass, subentries=[solar_subentry_data(), plane_subentry_data()])
    stored(hass_storage, entry.entry_id, [record()])
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    solar = entry.runtime_data.solar
    assert solar.history.records[DAY].dashboard is not None
    dashboard = await async_get_solar_forecast(hass, entry.entry_id)
    assert dashboard is not None
    assert HOURS[3].isoformat() in dashboard["wh_hours"]
    assert (
        solar.history.records[DAY].dashboard.energy[HOURS[3]]
        == dashboard["wh_hours"][HOURS[3].isoformat()]
    )
