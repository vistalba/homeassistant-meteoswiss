"""Tests of the records and the correction of the solar forecast in Home Assistant."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.json import prepare_save_json
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.meteoswiss.calibration import expected_energy
from custom_components.meteoswiss.const import (
    CONF_CORRECTION,
    CONF_DASHBOARD_DAYS,
    CONF_DASHBOARD_FORECAST_DAY,
    CONF_DASHBOARD_FORECAST_TIME,
    CONF_PRODUCTION_SENSOR,
    CONF_STATION,
    DASHBOARD_SAME_DAY,
    DEFAULT_DASHBOARD_DAYS,
    DOMAIN,
    MAX_DASHBOARD_DAYS,
)
from custom_components.meteoswiss.correction import (
    CORRECTION_CAUTIOUS,
    CORRECTION_EXPECTED,
    CORRECTION_OFF,
    DAY_BEFORE,
    INTRADAY,
    KEEP_DAYS,
    MIXED,
    MORNING,
    PROFILE_EVENING,
    PROFILE_MORNING,
    RECORD_HOURS,
    RUNS_KEEP_DAYS,
    DashboardForecast,
    DayForecast,
    DayRecord,
    RunRecord,
    Snapshot,
    day_start,
    snow_hours,
)
from custom_components.meteoswiss.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.meteoswiss.downloads import DATA_TTL
from custom_components.meteoswiss.energy import async_get_solar_forecast
from custom_components.meteoswiss.solar_coordinator import (
    SolarForecastCoordinator,
    plane_of,
)
from custom_components.meteoswiss.solar_history import SAVE_DELAY

from .conftest import (
    CURRENT_CONDITION_URL,
    SOLOTHURN_ENTRY_DATA,
    MeteoSwissAPI,
    fixture_bytes,
)
from .solar_helpers import (
    SOLAR_NOW,
    plane_subentry_data,
    setup_solar_entry,
    solar_entry,
    solar_subentry_data,
)

TODAY = date(2026, 12, 5)
RUN_05 = datetime(2026, 12, 5, 5, tzinfo=UTC)
HISTORY_KEY = "meteoswiss.solar_history.{}"
HOUR = timedelta(hours=1)


@pytest.fixture(autouse=True)
def _now(freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(SOLAR_NOW)


def day_energy(coordinator: SolarForecastCoordinator, day: date) -> float:
    """Return the uncorrected energy of all planes of a local day (Wh)."""
    zone = ZoneInfo("Europe/Zurich")
    start, end = day_start(day, zone), day_start(day + timedelta(days=1), zone)
    energy = coordinator.data.total_energy(raw=True)
    total = round(sum(v for h, v in energy.items() if start <= h < end), 1)
    assert total > 0
    return total


def solar(entry: MockConfigEntry) -> SolarForecastCoordinator:
    coordinator = entry.runtime_data.solar
    assert coordinator is not None
    return coordinator


def state(hass: HomeAssistant, entity_id: str) -> Any:
    current = hass.states.get(entity_id)
    assert current is not None, entity_id
    return current


def measurements(
    time: str,
    radiation: str,
    temperature: str | None = None,
    precipitation: str | None = None,
) -> bytes:
    """Return the recorded weather network with another row of Grenchen."""
    lines = fixture_bytes("VQHA80.csv").decode("latin-1").splitlines()
    for index, line in enumerate(lines):
        if line.startswith("GRE;"):
            fields = line.split(";")
            fields[1] = time
            fields[5] = radiation
            if temperature is not None:
                fields[2] = temperature
            if precipitation is not None:
                fields[3] = precipitation
            lines[index] = ";".join(fields)
    return ("\n".join(lines) + "\n").encode("latin-1")


@pytest.fixture
def measure(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
) -> Callable[[MockConfigEntry, str, str], Awaitable[None]]:
    """Return a function that lets Grenchen measure, as of time, radiation."""

    async def measure(
        entry: MockConfigEntry,
        time: str,
        radiation: str,
        temperature: str | None = None,
        precipitation: str | None = None,
    ) -> None:
        # The shared download of the last measurement has to expire.
        freezer.tick(DATA_TTL + timedelta(seconds=1))
        meteoswiss_api.replace(
            CURRENT_CONDITION_URL,
            body=measurements(time, radiation, temperature, precipitation),
            content_type="binary/octet-stream",
        )
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()

    return measure


type Measure = Callable[..., Awaitable[None]]


def solar_data(**data: Any) -> Any:
    subentry = solar_subentry_data()
    return {**subentry, "data": {**subentry["data"], **data}}


def stored(
    hass_storage: dict[str, Any],
    entry_id: str,
    records: list[DayRecord],
    **meta: Any,
) -> None:
    """Store records of an entry as an earlier run of Home Assistant did."""
    years = sorted({record.day.year for record in records} | set(meta.pop("years", [])))
    key = HISTORY_KEY.format(entry_id)
    hass_storage[key] = {
        "version": 1,
        "minor_version": 1,
        "key": key,
        "data": {"years": years, **meta},
    }
    for year in years:
        hass_storage[f"{key}.{year}"] = {
            "version": 1,
            "minor_version": 1,
            "key": f"{key}.{year}",
            "data": {"records": [r.as_dict() for r in records if r.day.year == year]},
        }


def past_days(day_class: str, ratio: float, days: int = 40) -> list[DayRecord]:
    """Records of complete days before today, all of one class.

    Each day has a run of the day before (12 UTC) and one of the morning
    (05 UTC), which forecast 500 Wh/m² at noon.
    """
    records = []
    for back in range(1, days + 1):
        day = TODAY - timedelta(days=back)
        noon = datetime(day.year, day.month, day.day, 11, tzinfo=UTC)
        forecast = RunRecord(DayForecast(500.0, None, None, day_class), 1.0)
        runs = {
            noon - timedelta(hours=23): forecast,
            noon - timedelta(hours=6): forecast,
        }
        records.append(
            DayRecord(
                day,
                "GRE",
                runs,
                sunny={noon},
                measured={noon: [500.0 * ratio * 6, 6.0]},
            )
        )
    return records


async def test_measurements_are_recorded_once(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    measure: Measure,
) -> None:
    entry = await setup_solar_entry(hass)
    history = solar(entry).history
    # The measurement of the recording, of 2026-12-03 09:20 UTC.
    assert history.records[date(2026, 12, 3)].measured == {
        datetime(2026, 12, 3, 9, tzinfo=UTC): [51.0, 1]
    }
    assert history.records[date(2026, 12, 3)].station == "GRE"

    await measure(entry, "202612051010", "200.0")
    await measure(entry, "202612051010", "200.0")  # Again.
    await measure(entry, "202612051020", "100.0")
    await measure(entry, "202612051000", "999.0")  # Older.
    await measure(entry, "202612051030", "-")  # Missing.
    await measure(entry, "202612051040", "-5.0")  # Noise.
    await measure(entry, "202612051100", "50.0")
    assert history.records[TODAY].measured == {
        datetime(2026, 12, 5, 10, tzinfo=UTC): [350.0, 4]
    }
    assert history.last_measurement == datetime(2026, 12, 5, 11, tzinfo=UTC)


async def test_snowfall_is_measured(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    measure: Measure,
) -> None:
    """Precipitation counts as snow up to SNOW_MAX_TEMPERATURE."""
    entry = await setup_solar_entry(hass)
    history = solar(entry).history
    # The recording: no precipitation at -0.2 °C.
    assert history.records[date(2026, 12, 3)].snowfall == 0.0
    await measure(entry, "202612051010", "20.0", "-1.0", "0.6")
    await measure(entry, "202612051020", "20.0", "2.0", "0.5")  # At the limit.
    await measure(entry, "202612051030", "20.0", "2.1", "3.0")  # Rain.
    await measure(entry, "202612051040", "20.0", "-", "3.0")  # No temperature.
    await measure(entry, "202612051050", "20.0", "-3.0", "-")  # No precipitation.
    await measure(entry, "202612051100", "-", "-3.0", "0.2")  # No radiation.
    record = history.records[TODAY]
    assert record.snowfall == 1.3
    assert record.snowy()
    assert record.measured[datetime(2026, 12, 5, 10, tzinfo=UTC)] == [100.0, 5]
    assert history.last_measurement == datetime(2026, 12, 5, 11, tzinfo=UTC)
    # Nothing measured: nothing recorded.
    await measure(entry, "202612051110", "-", "-3.0", "-")
    assert history.last_measurement == datetime(2026, 12, 5, 11, tzinfo=UTC)


async def test_measurements_without_station_or_time(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
    measure: Measure,
) -> None:
    """A station that stops reporting, or a row without time, records nothing."""
    entry = await setup_solar_entry(hass)
    history = solar(entry).history
    before = {day: record.as_dict() for day, record in history.records.items()}
    last = history.last_measurement
    await measure(entry, "-", "20.0", "-3.0", "2.0")
    lines = measurements("202612051010", "20.0").decode("latin-1").splitlines()
    freezer.tick(DATA_TTL + timedelta(seconds=1))
    meteoswiss_api.replace(
        CURRENT_CONDITION_URL,
        body=("\n".join(x for x in lines if not x.startswith("GRE;")) + "\n").encode(
            "latin-1"
        ),
        content_type="binary/octet-stream",
    )
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert {day: r.as_dict() for day, r in history.records.items()} == before
    assert history.last_measurement == last


async def test_snow_forecast_is_recorded(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    """The snow symbols of the last run recorded for a day."""
    entry = await setup_solar_entry(hass)
    coordinator = solar(entry)
    data = coordinator.data
    record = coordinator.history.records[TODAY]
    zone = ZoneInfo("Europe/Zurich")
    start, end = day_start(TODAY, zone), day_start(TODAY + timedelta(days=1), zone)
    hours = {h: r for h, r in data.radiation.items() if start <= h < end}
    assert record.snow_forecast == snow_hours(hours, 35)
    assert not record.snowy()
    # A later run forecasts snow in three hours.
    for hour in list(hours)[10:13]:
        data.radiation[hour] = replace(data.radiation[hour], symbol=22)
    data.run += HOUR
    coordinator._record_forecasts(data.run + timedelta(minutes=20), data)
    assert record.snow_forecast == (snow_hours(hours, 35) or 0) + 3
    assert record.snowy()


async def test_measurement_at_local_midnight(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    measure: Measure,
) -> None:
    """The hour from 23 UTC belongs to the next local day (CET)."""
    entry = await setup_solar_entry(hass)
    await measure(entry, "202612042310", "0.0")
    assert datetime(2026, 12, 4, 23, tzinfo=UTC) in (
        solar(entry).history.records[TODAY].measured
    )


async def test_failed_measurements_record_nothing(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    entry = await setup_solar_entry(hass)
    history = solar(entry).history
    before = {day: record.as_dict() for day, record in history.records.items()}
    meteoswiss_api.replace(CURRENT_CONDITION_URL, body=TimeoutError())
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    # The measurements of before are kept, and not counted twice.
    assert {day: r.as_dict() for day, r in history.records.items()} == before


async def test_no_records_without_weather_station(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    data = {k: v for k, v in SOLOTHURN_ENTRY_DATA.items() if k != CONF_STATION}
    entry = await setup_solar_entry(hass, data=data)
    coordinator = solar(entry)
    assert not coordinator.records
    assert coordinator.history.records == {}
    assert coordinator.data.factors == {}
    assert hass.states.get("sensor.solothurn_solar_forecast_correction_today") is None
    # Without correction, corrected and raw energy are the same.
    assert coordinator.data.energy == coordinator.data.raw_energy


async def test_no_records_without_solar_device(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    entry = await setup_solar_entry(hass, subentries=[plane_subentry_data()])
    coordinator = solar(entry)
    assert not coordinator.records
    assert coordinator.correction == CORRECTION_OFF


async def test_sensors_removed_with_the_weather_station(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    entry = await setup_solar_entry(hass)
    registry = er.async_get(hass)
    entity_id = "sensor.solothurn_solar_forecast_correction_today"
    assert registry.async_get(entity_id) is not None
    data = {k: v for k, v in SOLOTHURN_ENTRY_DATA.items() if k != CONF_STATION}
    hass.config_entries.async_update_entry(entry, data=data)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert registry.async_get(entity_id) is None
    assert registry.async_get("sensor.solothurn_solar_recorded_days") is None


async def test_morning_forecast_is_recorded(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
) -> None:
    freezer.move_to("2026-12-05T06:30:00+00:00")  # 07:30 local time.
    entry = await setup_solar_entry(hass)
    coordinator = solar(entry)
    record = coordinator.history.records[TODAY]
    assert set(record.profiles) == {PROFILE_MORNING}
    snapshot = record.profiles[PROFILE_MORNING]
    assert snapshot.run == RUN_05
    assert snapshot.taken_at == datetime(2026, 12, 5, 6, 30, tzinfo=UTC)
    # The weather symbol of the day in the app forecast.
    assert snapshot.icon == 35
    factor = coordinator.data.factors[TODAY]
    assert snapshot.day_class == factor.day_class
    assert snapshot.factor == 1.0
    # The hours of the local day: 23 UTC of the day before to 22 UTC.
    assert min(snapshot.hours) == datetime(2026, 12, 4, 23, tzinfo=UTC)
    assert max(snapshot.hours) == datetime(2026, 12, 5, 22, tzinfo=UTC)
    radiation = coordinator.data.radiation
    assert snapshot.hours == {
        start: radiation[start].global_radiation for start in snapshot.hours
    }
    # The low cloud cover of the hours, as the run forecast it.
    assert snapshot.low_cloud
    assert snapshot.low_cloud == {
        start: radiation[start].low_cloud
        for start in snapshot.low_cloud
        if radiation[start].low_cloud is not None
    }
    # The forecast of the run, and the hours with sun.
    assert record.runs == {
        RUN_05: RunRecord(factor.forecast, 1.0, day_energy(coordinator, TODAY))
    }
    assert factor.forecast is not None
    assert factor.forecast.low_cloud is not None
    assert record.sunny == {
        start for start in snapshot.hours if snapshot.hours[start] > 0
    }

    # Taken once: a later update of the window keeps it.
    freezer.move_to("2026-12-05T07:30:00+00:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert record.profiles[PROFILE_MORNING].taken_at == snapshot.taken_at
    assert list(record.runs) == [RUN_05]


async def test_runs_of_the_next_two_days_are_recorded(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    """The run of 05 UTC is within 48 hours of the next two local days."""
    entry = await setup_solar_entry(hass)
    coordinator = solar(entry)
    records = coordinator.history.records
    for day in (TODAY, date(2026, 12, 6), date(2026, 12, 7)):
        factor = coordinator.data.factors[day]
        assert records[day].runs == {
            RUN_05: RunRecord(
                factor.forecast, factor.value, day_energy(coordinator, day)
            )
        }
        assert records[day].sunny
        # No profile out of its window.
        assert not records[day].profiles
    # 2026-12-08 starts 66 hours after the run.
    assert date(2026, 12, 8) not in records
    assert coordinator.data.factors[date(2026, 12, 6)].lead == DAY_BEFORE


async def test_each_run_is_recorded_once(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
) -> None:
    entry = await setup_solar_entry(hass)
    coordinator = solar(entry)
    record = coordinator.history.records[TODAY]
    first = record.runs[RUN_05]
    freezer.move_to("2026-12-05T11:50:00+00:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert record.runs == {RUN_05: first}
    # A later run is recorded besides it, at its lead.
    run = datetime(2026, 12, 5, 11, tzinfo=UTC)
    coordinator.data.run = run
    freezer.move_to("2026-12-05T12:00:01+00:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert set(record.runs) == {RUN_05, run}
    assert coordinator.data.factors[TODAY].lead == INTRADAY


async def test_morning_forecast_is_not_taken_late(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    """At 11:20 the window of the morning (07:00 to 09:00) is over."""
    entry = await setup_solar_entry(hass)
    record = solar(entry).history.records.get(TODAY)
    assert record is None or not record.profiles


async def test_forecast_of_the_evening_before(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
) -> None:
    entry = await setup_solar_entry(hass)
    coordinator = solar(entry)
    tomorrow = date(2026, 12, 6)
    # As if MeteoSwiss had published a run at 16 UTC.
    run = datetime(2026, 12, 5, 16, tzinfo=UTC)
    coordinator.data.run = run
    freezer.move_to("2026-12-05T16:59:00+00:00")  # 17:59 local time.
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    record = coordinator.history.records[tomorrow]
    assert not record.profiles
    assert run in record.runs
    freezer.move_to("2026-12-05T17:00:01+00:00")  # 18:00 local time.
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    snapshot = record.profiles[PROFILE_EVENING]
    assert snapshot.run == run
    assert len(snapshot.hours) == 24
    assert snapshot.icon == 3  # Symbol of 2026-12-06 in the app forecast.


async def test_outdated_forecast_is_not_recorded(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The run of 05 UTC is too old at 18:00: no new profile or run."""
    entry = await setup_solar_entry(hass)
    records = solar(entry).history.records
    before = records[date(2026, 12, 6)].as_dict()
    freezer.move_to("2026-12-05T17:00:01+00:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert records[date(2026, 12, 6)].as_dict() == before


async def test_correction_is_applied(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    hass_storage: dict[str, Any],
) -> None:
    # The class of today, as the forecast gives it.
    entry = await setup_solar_entry(hass)
    day_class = solar(entry).data.factors[TODAY].day_class
    raw_today = float(state(hass, "sensor.roof_energy_production_today").state)
    await hass.config_entries.async_remove(entry.entry_id)

    entry = solar_entry(hass)
    stored(hass_storage, entry.entry_id, past_days(day_class, 0.3))
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = solar(entry)
    factor = coordinator.data.factors[TODAY]
    assert factor.lead == MORNING
    assert factor.days == 40
    # Forty days of 0.3, drawn towards 1 a little.
    assert 0.3 < factor.value < 0.5
    assert factor.value == factor.quantiles[CORRECTION_CAUTIOUS]

    today = state(hass, "sensor.roof_energy_production_today")
    assert float(today.state) == pytest.approx(raw_today * factor.value, abs=0.01)
    assert today.attributes["uncorrected"] == raw_today
    assert today.attributes["correction"] == factor.value
    total = state(hass, "sensor.solothurn_solar_energy_production_today")
    assert total.state == today.state
    assert total.attributes["uncorrected"] == raw_today

    # Each hour of today, and the energy dashboard, are corrected.
    noon = datetime(2026, 12, 5, 11, tzinfo=UTC)
    (raw,) = coordinator.data.raw_energy.values()
    (corrected,) = coordinator.data.energy.values()
    assert corrected[noon] == pytest.approx(raw[noon] * factor.value)
    dashboard = await async_get_solar_forecast(hass, entry.entry_id)
    assert dashboard is not None
    assert dashboard["wh_hours"][noon.isoformat()] == round(corrected[noon], 1)

    sensor = state(hass, "sensor.solothurn_solar_forecast_correction_today")
    assert float(sensor.state) == factor.value
    assert sensor.attributes["setting"] == CORRECTION_CAUTIOUS
    assert sensor.attributes["weather_class"] == day_class
    assert sensor.attributes["lead"] == MORNING
    assert sensor.attributes["days"] == 40
    assert sensor.attributes[CORRECTION_EXPECTED] >= factor.value
    assert sensor.attributes["forecast_irradiation"] is not None
    assert "low_cloud_cover" in sensor.attributes
    tomorrow = state(hass, "sensor.solothurn_solar_forecast_correction_tomorrow")
    assert tomorrow.attributes["lead"] == DAY_BEFORE
    recorded = state(hass, "sensor.solothurn_solar_recorded_days")
    assert recorded.state == "40"
    assert recorded.attributes[f"morning_{day_class}"] == 40
    assert recorded.attributes["first_day"] == "2026-10-26"
    error = state(hass, "sensor.solothurn_solar_forecast_error")
    # Forecasts of 500, measured 150, all uncorrected; on 2026-12-03 the
    # recorded measurement of 51 W/m² at 09 UTC adds to it.
    expected = 100 * (29 * 350 + 299) / (29 * 150 + 201)
    assert float(error.state) == pytest.approx(expected, abs=0.1)
    assert error.attributes["uncorrected_error"] == pytest.approx(expected, abs=0.1)
    assert error.attributes["days"] == 30
    assert error.attributes["corrected_forecast_reached"] == 0


async def test_correction_learns_from_the_production(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    hass_storage: dict[str, Any],
) -> None:
    """The station measured what was forecast; the system produced 40 %."""
    entry = await setup_solar_entry(hass)
    day_class = solar(entry).data.factors[TODAY].day_class
    await hass.config_entries.async_remove(entry.entry_id)

    entry = solar_entry(
        hass,
        subentries=[
            solar_data(**{CONF_PRODUCTION_SENSOR: "sensor.pv_energy"}),
            plane_subentry_data(),
        ],
    )
    records = past_days(day_class, 1.0)
    for record in records:
        (noon,) = record.sunny
        record.runs = {
            run: replace(run_record, energy=5000.0)
            for run, run_record in record.runs.items()
        }
        record.production = {noon: 2000.0}
    # Ten days of runs recorded without energy learn from the station.
    for record in records[-10:]:
        record.runs = {
            run: replace(run_record, energy=None)
            for run, run_record in record.runs.items()
        }
    stored(hass_storage, entry.entry_id, records)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    factor = solar(entry).data.factors[TODAY]
    assert factor.lead == MORNING
    assert factor.days == 40
    # Thirty days of 0.4 and ten of 1.0, by season and age.
    assert 0.4 < factor.value < 0.6
    recorded = state(hass, "sensor.solothurn_solar_recorded_days")
    assert recorded.attributes["production_days"] == 30
    assert recorded.attributes["snow_days"] == 0
    # The forecast error stays that of the radiation: as measured, but on
    # 2026-12-03 the recorded measurement of 51 W/m² at 09 UTC adds to it.
    error = state(hass, "sensor.solothurn_solar_forecast_error")
    assert float(error.state) < 1.0

    # Without the production sensor, the station alone: no correction.
    subentry = next(
        s for s in entry.subentries.values() if s.subentry_type == "solar_forecast"
    )
    hass.config_entries.async_update_subentry(
        entry, subentry, data=solar_data()["data"]
    )
    await hass.async_block_till_done()
    entry = hass.config_entries.async_get_entry(entry.entry_id)
    assert entry is not None
    factor = solar(entry).data.factors[TODAY]
    assert factor.value == pytest.approx(1.0, abs=0.01)
    recorded = state(hass, "sensor.solothurn_solar_recorded_days")
    assert recorded.attributes["production_days"] == 0
    assert recorded.attributes["snow_days"] == 0


async def test_snow_days_learn_from_the_station(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    hass_storage: dict[str, Any],
) -> None:
    """Days of snow with low production learn from the station."""
    entry = solar_entry(
        hass,
        subentries=[
            solar_data(
                **{CONF_PRODUCTION_SENSOR: "sensor.pv_energy", "snow_clear_power": 15}
            ),
            plane_subentry_data(),
        ],
    )
    planes = [
        plane_of(s) for s in entry.subentries.values() if s.subentry_type == "pv_plane"
    ]
    records = past_days(MIXED, 1.0, 5)
    for record in records:
        (noon,) = record.sunny
        record.runs = {
            run: replace(run_record, energy=5000.0)
            for run, run_record in record.runs.items()
        }
        expected = expected_energy(
            planes, 500.0, noon, hass.config.latitude, hass.config.longitude
        )
        # Free modules produce what the radiation gives; covered ones little.
        record.production = {noon: expected if record is records[0] else 0.1 * expected}
    records[-1].snowfall = 4.0  # Five days ago; the modules free yesterday.
    stored(hass_storage, entry.entry_id, records)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = solar(entry)
    assert coordinator.plant is not None
    assert coordinator.plant.snow_clear_power == 0.15
    assert coordinator.snow_days() == {
        TODAY - timedelta(days=back) for back in range(2, 6)
    }
    recorded = state(hass, "sensor.solothurn_solar_recorded_days")
    assert recorded.attributes["snow_days"] == 4
    assert recorded.attributes["production_days"] == 1


async def test_correction_off_keeps_the_forecast(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    hass_storage: dict[str, Any],
) -> None:
    entry = solar_entry(
        hass,
        subentries=[
            solar_data(**{CONF_CORRECTION: CORRECTION_OFF}),
            plane_subentry_data(),
        ],
    )
    stored(hass_storage, entry.entry_id, past_days("overcast", 0.3))
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = solar(entry)
    assert coordinator.data.energy == coordinator.data.raw_energy
    today = state(hass, "sensor.roof_energy_production_today")
    assert today.attributes["correction"] == 1.0
    assert float(today.state) == today.attributes["uncorrected"]


async def test_correction_does_not_exceed_the_peak_power(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    hass_storage: dict[str, Any],
) -> None:
    entry = await setup_solar_entry(hass)
    day_class = solar(entry).data.factors[TODAY].day_class
    await hass.config_entries.async_remove(entry.entry_id)
    entry = solar_entry(
        hass,
        subentries=[
            solar_data(**{CONF_CORRECTION: CORRECTION_EXPECTED}),
            plane_subentry_data(peak_power=1.0, performance_ratio=1.0),
        ],
    )
    stored(hass_storage, entry.entry_id, past_days(day_class, 20.0, days=300))
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    (corrected,) = solar(entry).data.energy.values()
    assert max(corrected.values()) <= 1000


async def test_records_are_saved_and_restored(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    measure: Measure,
    hass_storage: dict[str, Any],
    freezer: FrozenDateTimeFactory,
) -> None:
    entry = await setup_solar_entry(hass)
    await measure(entry, "202612051010", "200.0")
    key = HISTORY_KEY.format(entry.entry_id)
    freezer.tick(timedelta(seconds=SAVE_DELAY + 1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass_storage[key]["data"]["years"] == [2026]
    assert hass_storage[key]["data"]["last_measurement"] == "2026-12-05T10:10:00+00:00"
    days = [r["day"] for r in hass_storage[f"{key}.2026"]["data"]["records"]]
    # With the forecasts of the run for today and the next two days.
    assert days == ["2026-12-03", "2026-12-05", "2026-12-06", "2026-12-07"]

    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    history = solar(entry).history
    assert history.records[TODAY].measured == {
        datetime(2026, 12, 5, 10, tzinfo=UTC): [200.0, 1]
    }
    # Not recorded again after the restart.
    await measure(entry, "202612051010", "200.0")
    assert (
        history.records[TODAY].measured[datetime(2026, 12, 5, 10, tzinfo=UTC)][1] == 1
    )


async def test_records_of_more_than_ten_years_are_dropped(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    hass_storage: dict[str, Any],
) -> None:
    oldest = TODAY - timedelta(days=KEEP_DAYS)
    entry = solar_entry(hass)
    stored(
        hass_storage,
        entry.entry_id,
        [
            DayRecord(date(2015, 6, 1)),
            DayRecord(oldest - timedelta(days=1)),
            DayRecord(oldest),
            DayRecord(date(2026, 1, 1)),
        ],
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    key = HISTORY_KEY.format(entry.entry_id)
    records = solar(entry).history.records
    assert oldest in records
    assert oldest - timedelta(days=1) not in records
    assert date(2015, 6, 1) not in records
    assert f"{key}.2015" not in hass_storage
    assert hass_storage[key]["data"]["years"] == [oldest.year, 2026]


async def test_damaged_records_are_ignored(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    hass_storage: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
) -> None:
    entry = solar_entry(hass)
    stored(
        hass_storage,
        entry.entry_id,
        [DayRecord(date(2026, 12, 1))],
        last_measurement="yesterday",
    )
    key = f"{HISTORY_KEY.format(entry.entry_id)}.2026"
    hass_storage[key]["data"]["records"].append({"day": "never"})
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    history = solar(entry).history
    assert date(2026, 12, 1) in history.records
    assert "Ignoring a solar forecast record" in caplog.text
    assert "Ignoring the state of the solar records" in caplog.text


async def test_removing_the_entry_removes_the_records(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    hass_storage: dict[str, Any],
    freezer: FrozenDateTimeFactory,
) -> None:
    entry = await setup_solar_entry(hass)
    key = HISTORY_KEY.format(entry.entry_id)
    freezer.tick(timedelta(seconds=SAVE_DELAY + 1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert f"{key}.2026" in hass_storage
    assert f"meteoswiss.solar.{entry.entry_id}" in hass_storage
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert key not in hass_storage
    assert f"{key}.2026" not in hass_storage
    assert f"meteoswiss.solar.{entry.entry_id}" not in hass_storage


async def test_removing_an_entry_without_records(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data=SOLOTHURN_ENTRY_DATA)
    entry.add_to_hass(hass)
    await hass.config_entries.async_remove(entry.entry_id)


@pytest.mark.parametrize(
    ("unit", "readings", "produced"),
    [
        ("kWh", ["100.0", "101.5"], 1500.0),
        ("Wh", ["100", "350"], 250.0),
        ("MWh", ["1.0", "1.002"], 2000.0),
        # The meter was reset: what it counts since.
        ("kWh", ["100.0", "0.2"], 200.0),
    ],
)
async def test_production_is_recorded(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
    unit: str,
    readings: list[str],
    produced: float,
) -> None:
    sensor = "sensor.pv_energy"
    entry = await setup_solar_entry(
        hass,
        subentries=[
            solar_data(**{CONF_PRODUCTION_SENSOR: sensor}),
            plane_subentry_data(),
        ],
    )
    history = solar(entry).history
    for hour, reading in zip((11, 12), readings, strict=True):
        hass.states.async_set(sensor, reading, {"unit_of_measurement": unit})
        freezer.move_to(f"2026-12-05T{hour}:00:01+00:00")
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert history.records[TODAY].production == {
        datetime(2026, 12, 5, 11, tzinfo=UTC): pytest.approx(produced)
    }


async def test_production_with_gaps(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
) -> None:
    sensor = "sensor.pv_energy"
    entry = await setup_solar_entry(
        hass,
        subentries=[
            solar_data(**{CONF_PRODUCTION_SENSOR: sensor}),
            plane_subentry_data(),
        ],
    )
    history = solar(entry).history
    for hour, reading, unit in (
        (11, "100.0", "kWh"),
        (12, "unavailable", "kWh"),  # No reading: not recorded.
        (13, "101.0", "kWh"),  # Two hours since the last reading.
        (14, "102.0", None),  # No unit.
        (15, "103.0", "kWh"),
    ):
        attributes = {"unit_of_measurement": unit} if unit else {}
        hass.states.async_set(sensor, reading, attributes)
        freezer.move_to(f"2026-12-05T{hour}:00:01+00:00")
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert history.records[TODAY].production == {}
    hass.states.async_remove(sensor)
    freezer.move_to("2026-12-05T16:00:01+00:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert history.last_production == (
        datetime(2026, 12, 5, 15, tzinfo=UTC),
        103000.0,
    )


async def test_diagnostics_export_the_records(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
) -> None:
    entry = await setup_solar_entry(hass)
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    correction = diagnostics["solar"]["correction"]
    assert correction["setting"] == CORRECTION_CAUTIOUS
    assert correction["station"] == "GRE"
    assert correction["production_sensor"] is False
    assert correction["factors"]["2026-12-05"]["lead"] == MORNING
    assert correction["records"][0]["day"] == "2026-12-03"


async def test_state_of_the_records_is_restored(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    hass_storage: dict[str, Any],
) -> None:
    """The last meter reading continues; a day without station gets it."""
    entry = solar_entry(hass)
    stored(
        hass_storage,
        entry.entry_id,
        [DayRecord(date(2026, 12, 3))],
        last_production=["2026-12-05T10:00:00+00:00", 1500.0],
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    history = solar(entry).history
    assert history.last_production == (datetime(2026, 12, 5, 10, tzinfo=UTC), 1500.0)
    # The measurement of the recording was of 2026-12-03.
    assert history.records[date(2026, 12, 3)].station == "GRE"


async def test_run_without_the_whole_day_is_not_recorded(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
) -> None:
    entry = await setup_solar_entry(hass)
    coordinator = solar(entry)
    tomorrow = date(2026, 12, 6)
    # A run that misses an hour of tomorrow.
    run = datetime(2026, 12, 5, 11, tzinfo=UTC)
    coordinator.data.run = run
    del coordinator.data.radiation[datetime(2026, 12, 6, 3, tzinfo=UTC)]
    freezer.move_to("2026-12-05T12:00:01+00:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert run not in coordinator.history.records[tomorrow].runs
    assert run in coordinator.history.records[TODAY].runs


async def test_records_of_the_previous_beta_are_used(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    hass_storage: dict[str, Any],
) -> None:
    """1.7.0b2 stored only the profiles; they still give samples."""
    entry = await setup_solar_entry(hass)
    day_class = solar(entry).data.factors[TODAY].day_class
    await hass.config_entries.async_remove(entry.entry_id)

    entry = solar_entry(hass)
    stored(hass_storage, entry.entry_id, [])
    b2_records = []
    for record in past_days(day_class, 0.3):
        (noon,) = record.sunny
        snapshots = {
            name: {
                "taken_at": run.isoformat(),
                "run": run.isoformat(),
                "icon": None,
                "class": day_class,
                "factor": 1.0,
                "hours": {noon.isoformat(): 500.0},
            }
            for name, run in zip(
                (PROFILE_EVENING, PROFILE_MORNING), sorted(record.runs), strict=True
            )
        }
        b2_records.append(
            {
                "day": record.day.isoformat(),
                "station": "GRE",
                "snapshots": snapshots,
                "measured": {k.isoformat(): v for k, v in record.measured.items()},
                "production": {},
            }
        )
    key = HISTORY_KEY.format(entry.entry_id)
    hass_storage[key]["data"]["years"] = [2026]
    hass_storage[f"{key}.2026"] = {
        "version": 1,
        "minor_version": 1,
        "key": f"{key}.2026",
        "data": {"records": b2_records},
    }
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    factor = solar(entry).data.factors[TODAY]
    assert factor.lead == MORNING
    assert factor.days == 40
    assert 0.3 < factor.value < 0.5


async def test_runs_of_old_days_are_reduced(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    hass_storage: dict[str, Any],
    freezer: FrozenDateTimeFactory,
) -> None:
    """After 30 days only the medians per lead and class are kept."""
    await hass.config.async_set_time_zone("Europe/Zurich")
    entry = solar_entry(hass)
    stored(hass_storage, entry.entry_id, past_days("fog", 0.3))
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    records = solar(entry).history.records
    kept = TODAY - timedelta(days=RUNS_KEEP_DAYS)
    assert len(records[kept].runs) == 2
    assert records[kept].leads == []
    reduced = records[kept - timedelta(days=1)]
    assert reduced.runs == {}
    assert [(lead.lead, lead.share) for lead in reduced.leads] == [
        (DAY_BEFORE, 1.0),
        (MORNING, 1.0),
    ]
    # Saved so.
    freezer.tick(timedelta(seconds=SAVE_DELAY + 1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    key = f"{HISTORY_KEY.format(entry.entry_id)}.2026"
    saved = {r["day"]: r for r in hass_storage[key]["data"]["records"]}
    assert saved[reduced.day.isoformat()]["runs"] == {}
    assert len(saved[reduced.day.isoformat()]["leads"]) == 2

    # A day later, at the start of an hour, the next day is reduced.
    freezer.move_to("2026-12-06T00:00:01+00:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert records[kept].runs == {}
    assert len(records[kept].leads) == 2


def test_a_year_of_records_takes_at_most_1_1_megabytes() -> None:
    """As the README says, written as Home Assistant writes its stores.

    The largest records: every hour measured and produced, both profiles,
    the dashboard forecast, the runs of every hour in two
    classes, those of 30 days kept.
    """
    zone = ZoneInfo("Europe/Zurich")
    records = []
    first = date(2026, 1, 1)
    for index in range(365):
        day = first + timedelta(days=index)
        start = day_start(day, zone)
        length = round((day_start(day + timedelta(days=1), zone) - start) / HOUR)
        hours = [start + timedelta(hours=h) for h in range(length)]
        runs = {
            start - timedelta(hours=RECORD_HOURS - h): RunRecord(
                DayForecast(6543.2, 0.62, 0.25, ("fog", "mixed")[h % 2]), 0.873
            )
            for h in range(RECORD_HOURS + length)
        }
        profiles = {
            name: Snapshot(
                start,
                start,
                35,
                "mixed",
                0.873,
                dict.fromkeys(hours, 512.3),
                dict.fromkeys(hours, 0.62),
            )
            for name in (PROFILE_EVENING, PROFILE_MORNING)
        }
        record = DayRecord(
            day,
            "GRE",
            runs=runs,
            sunny=set(hours[6:20]),
            profiles=profiles,
            measured={h: [3012.4, 6.0] for h in hours},
            production=dict.fromkeys(hours, 1234.5),
            dashboard=DashboardForecast(start, start, dict.fromkeys(hours, 12345.0)),
        )
        if index < 365 - RUNS_KEEP_DAYS:
            record.compact(zone)
        records.append(record.as_dict())
    key = HISTORY_KEY.format("01KCX9F2N8TQ7Z3R5V6W8Y0A1B") + ".2026"
    _, data = prepare_save_json(
        {"version": 1, "minor_version": 1, "key": key, "data": {"records": records}}
    )
    assert len(data) < 1_100_000


async def test_plant_factor(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    hass_storage: dict[str, Any],
) -> None:
    """Production of 70 % of what the measured radiation gives."""
    await hass.config.async_set_time_zone("Europe/Zurich")
    entry = solar_entry(
        hass,
        subentries=[
            solar_data(**{CONF_PRODUCTION_SENSOR: "sensor.pv_energy"}),
            plane_subentry_data(),
        ],
    )
    planes = [
        plane_of(s) for s in entry.subentries.values() if s.subentry_type == "pv_plane"
    ]
    records = []
    for back in range(1, 6):
        day = TODAY - timedelta(days=back)
        hours = [
            datetime(day.year, day.month, day.day, h, tzinfo=UTC) for h in range(8, 15)
        ]
        expected = {
            h: expected_energy(
                planes, 300.0, h, hass.config.latitude, hass.config.longitude
            )
            for h in hours
        }
        produced = {h: 0.7 * e for h, e in expected.items()}
        # The run of 05 UTC forecast twice the energy produced.
        run = datetime(day.year, day.month, day.day, 5, tzinfo=UTC)
        forecast = DayForecast(1500.0, None, None, "mixed")
        # The dashboard showed 1.5 times the production, on the last three
        # days only.
        dashboard = (
            DashboardForecast(
                run, run, {h: round(1.5 * e) for h, e in produced.items()}
            )
            if back <= 3
            else None
        )
        records.append(
            DayRecord(
                day,
                "GRE",
                runs={run: RunRecord(forecast, 1.0, 2 * sum(produced.values()))},
                sunny=set(hours),
                measured={h: [1800.0, 6.0] for h in hours},
                production=produced,
                dashboard=dashboard,
            )
        )
    stored(hass_storage, entry.entry_id, records)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    sensor = state(hass, "sensor.solothurn_solar_plant_factor")
    # The recorded measurement of 51 W/m² on 2026-12-03 at 09 UTC adds
    # a little to the measured radiation of that hour.
    assert float(sensor.state) == pytest.approx(0.7, abs=0.005)
    assert sensor.attributes["days"] == 5
    assert sensor.attributes["hours"] == 35
    assert sensor.attributes["produced_energy"] == pytest.approx(
        float(sensor.state) * sensor.attributes["expected_energy"], rel=0.001
    )
    error = state(hass, "sensor.solothurn_solar_energy_forecast_error")
    assert float(error.state) == pytest.approx(100.0)
    assert error.attributes["uncorrected_error"] == pytest.approx(100.0)
    assert error.attributes["days"] == 5
    assert error.attributes["corrected_forecast_reached"] == 0.0
    for days in (7, 30):
        bias = state(
            hass, f"sensor.solothurn_solar_dashboard_forecast_bias_{days}_days"
        )
        assert float(bias.state) == pytest.approx(50.0, abs=0.1)
        assert bias.attributes["days"] == 3
        assert bias.attributes["forecast_energy"] == pytest.approx(
            1.5 * bias.attributes["produced_energy"], rel=0.01
        )
        mean = state(
            hass, f"sensor.solothurn_solar_dashboard_forecast_error_{days}_days"
        )
        assert float(mean.state) == pytest.approx(50.0, abs=0.1)
        entity = er.async_get(hass).async_get(bias.entity_id)
        assert entity is not None
        assert entity.entity_category is EntityCategory.DIAGNOSTIC


async def test_no_plant_factor_without_production_sensor(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    sensor = "sensor.pv_energy"
    entry = await setup_solar_entry(
        hass,
        subentries=[
            solar_data(**{CONF_PRODUCTION_SENSOR: sensor}),
            plane_subentry_data(),
        ],
    )
    registry = er.async_get(hass)
    entity_id = "sensor.solothurn_solar_plant_factor"
    error_id = "sensor.solothurn_solar_energy_forecast_error"
    assert registry.async_get(entity_id) is not None
    # No records yet: no factor and no error.
    assert state(hass, entity_id).state == "unknown"
    assert state(hass, error_id).state == "unknown"
    accuracy_id = "sensor.solothurn_solar_dashboard_forecast_bias_7_days"
    assert state(hass, accuracy_id).state == "unknown"
    assert state(hass, accuracy_id).attributes["days"] == 0
    # The production sensor is removed from the settings: so is the factor.
    (subentry,) = [
        s for s in entry.subentries.values() if s.subentry_type == "solar_forecast"
    ]
    data = {k: v for k, v in subentry.data.items() if k != CONF_PRODUCTION_SENSOR}
    hass.config_entries.async_update_subentry(entry, subentry, data=data)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert registry.async_get(entity_id) is None
    assert registry.async_get(error_id) is None
    assert registry.async_get(accuracy_id) is None


def dashboard_records(days: int, first: int = 1) -> list[DayRecord]:
    """Records of the days before today (from today with first 0) with the
    forecast taken for the dashboard: 1500 + n and 2000 + n Wh, n days ago."""
    records = []
    for back in range(first, days + 1):
        day = TODAY - timedelta(days=back)
        noon = datetime(day.year, day.month, day.day, 11, tzinfo=UTC)
        dashboard = DashboardForecast(
            taken_at=noon - timedelta(hours=16),
            run=noon - timedelta(hours=17),
            energy={noon - HOUR: 1500.0 + back, noon: 2000.0 + back},
        )
        records.append(DayRecord(day, "GRE", dashboard=dashboard))
    return records


@pytest.mark.parametrize(
    ("setting", "days"),
    [({}, DEFAULT_DASHBOARD_DAYS), ({CONF_DASHBOARD_DAYS: MAX_DASHBOARD_DAYS}, 30)],
)
async def test_energy_dashboard_shows_the_forecast_taken_for_past_days(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    hass_storage: dict[str, Any],
    setting: dict[str, Any],
    days: int,
) -> None:
    """Yesterday shows the forecast taken for it, for the days set.

    Entries of 1.7.0b7 and before have no setting: 7 days.
    """
    entry = solar_entry(hass, subentries=[solar_data(**setting), plane_subentry_data()])
    stored(hass_storage, entry.entry_id, dashboard_records(days + 2))
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = solar(entry)
    dashboard = await async_get_solar_forecast(hass, entry.entry_id)
    assert dashboard is not None
    hours = {datetime.fromisoformat(h): v for h, v in dashboard["wh_hours"].items()}
    shown = {dt_util.as_local(hour).date() for hour in hours}
    assert min(shown) == TODAY - timedelta(days=days)
    assert len(shown) > days
    # As shown then, not computed again.
    yesterday = datetime(2026, 12, 4, 11, tzinfo=UTC)
    assert hours[yesterday] == 2001.0
    assert hours[yesterday - HOUR] == 1501.0
    # Today without a forecast taken, and the days ahead: the current one.
    current = coordinator.data.total_energy()
    today = datetime(2026, 12, 5, 11, tzinfo=UTC)
    assert hours[today] == round(current[today], 1)
    assert max(hours) == max(current)
    assert list(hours) == sorted(hours)


async def test_energy_dashboard_shows_the_forecast_taken_for_today(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    hass_storage: dict[str, Any],
) -> None:
    """Today shows the forecast taken the evening before, not the current one."""
    entry = solar_entry(hass, subentries=[solar_data(), plane_subentry_data()])
    stored(hass_storage, entry.entry_id, dashboard_records(1, first=0))
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = solar(entry)
    dashboard = await async_get_solar_forecast(hass, entry.entry_id)
    assert dashboard is not None
    hours = {datetime.fromisoformat(h): v for h, v in dashboard["wh_hours"].items()}
    noon = datetime(2026, 12, 5, 11, tzinfo=UTC)
    today = {h: v for h, v in hours.items() if dt_util.as_local(h).date() == TODAY}
    assert today == {noon - HOUR: 1500.0, noon: 2000.0}
    # Tomorrow is the current forecast.
    current = coordinator.data.total_energy()
    assert hours[noon + 24 * HOUR] == round(current[noon + 24 * HOUR], 1)


async def test_energy_dashboard_of_an_outdated_forecast_shows_only_the_past(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    hass_storage: dict[str, Any],
    freezer: FrozenDateTimeFactory,
) -> None:
    entry = solar_entry(hass, subentries=[solar_data(), plane_subentry_data()])
    stored(hass_storage, entry.entry_id, dashboard_records(2))
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = solar(entry)
    assert coordinator.data is not None
    freezer.move_to("2026-12-06T10:20:00+00:00")
    assert not coordinator.data.is_current(dt_util.utcnow())
    dashboard = await async_get_solar_forecast(hass, entry.entry_id)
    assert dashboard is not None
    days = {
        dt_util.as_local(datetime.fromisoformat(h)).date()
        for h in dashboard["wh_hours"]
    }
    assert days == {date(2026, 12, 3), date(2026, 12, 4)}
    # Nothing recorded: nothing to show.
    coordinator.history.records.clear()
    assert await async_get_solar_forecast(hass, entry.entry_id) is None


async def test_energy_dashboard_without_past_days(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    hass_storage: dict[str, Any],
) -> None:
    """0 days: today from midnight on."""
    entry = solar_entry(
        hass, subentries=[solar_data(**{CONF_DASHBOARD_DAYS: 0}), plane_subentry_data()]
    )
    stored(hass_storage, entry.entry_id, dashboard_records(3))
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    dashboard = await async_get_solar_forecast(hass, entry.entry_id)
    assert dashboard is not None
    first = min(datetime.fromisoformat(h) for h in dashboard["wh_hours"])
    assert first >= datetime(2026, 12, 4, 23, tzinfo=UTC)


async def test_dashboard_forecast_is_taken_the_evening_before(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
) -> None:
    """By default at 18:00 of the day before: the whole day, as shown, once."""
    entry = await setup_solar_entry(hass)
    coordinator = solar(entry)
    tomorrow = date(2026, 12, 6)
    run = datetime(2026, 12, 5, 16, tzinfo=UTC)
    coordinator.data.run = run
    freezer.move_to("2026-12-05T16:59:00+00:00")  # 17:59 local time.
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    record = coordinator.history.records[tomorrow]
    assert record.dashboard is None
    freezer.move_to("2026-12-05T17:00:01+00:00")  # 18:00 local time.
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    taken = record.dashboard
    assert taken is not None
    assert taken.run == run
    assert taken.taken_at.replace(microsecond=0) == datetime(
        2026, 12, 5, 17, 0, 1, tzinfo=UTC
    )
    shown = coordinator.data.total_energy()
    day = [datetime(2026, 12, 5, 23, tzinfo=UTC) + h * HOUR for h in range(24)]
    assert taken.energy == {start: round(shown[start]) for start in day}
    # From then on the dashboard shows it for tomorrow: no change at midnight.
    dashboard = await async_get_solar_forecast(hass, entry.entry_id)
    assert dashboard is not None
    wh_hours = {datetime.fromisoformat(h): v for h, v in dashboard["wh_hours"].items()}
    assert {h: v for h, v in wh_hours.items() if h in taken.energy} == taken.energy
    # The day after tomorrow is still the current forecast.
    later = datetime(2026, 12, 7, 11, tzinfo=UTC)
    assert wh_hours[later] == round(coordinator.data.total_energy()[later], 1)
    # Taken once: later updates keep it.
    freezer.move_to("2026-12-05T18:30:00+00:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert record.dashboard is taken
    # Today was not taken: it was due yesterday.
    assert coordinator.history.records[TODAY].dashboard is None


@pytest.mark.parametrize(("at", "taken"), [("11:20", True), ("11:21", False)])
async def test_dashboard_forecast_of_the_day_itself(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI, at: str, taken: bool
) -> None:
    """Set to the day itself: today is taken from the time on, tomorrow not yet.

    The update at 11:20 takes it if it is due at 11:20, not at 11:21.
    """
    await hass.config.async_set_time_zone("Europe/Zurich")
    entry = solar_entry(
        hass,
        subentries=[
            solar_data(
                **{
                    CONF_DASHBOARD_FORECAST_DAY: DASHBOARD_SAME_DAY,
                    CONF_DASHBOARD_FORECAST_TIME: at,
                }
            ),
            plane_subentry_data(),
        ],
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = solar(entry)
    records = coordinator.history.records
    dashboard = records[TODAY].dashboard
    assert (dashboard is not None) is taken
    if dashboard is not None:
        shown = coordinator.data.total_energy()
        noon = datetime(2026, 12, 5, 11, tzinfo=UTC)
        assert dashboard.energy[noon] == round(shown[noon])
        assert len(dashboard.energy) == 24
    assert records[date(2026, 12, 6)].dashboard is None


async def test_no_dashboard_forecast_without_planes(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
) -> None:
    entry = solar_entry(hass, subentries=[solar_data()])
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    freezer.move_to("2026-12-05T17:00:01+00:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    records = solar(entry).history.records
    assert all(record.dashboard is None for record in records.values())


async def test_invalid_dashboard_forecast_time_is_the_default(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    """A time not set through the flow: 18:00, and the entry works."""
    entry = solar_entry(
        hass,
        subentries=[
            solar_data(**{CONF_DASHBOARD_FORECAST_TIME: "25:99"}),
            plane_subentry_data(),
        ],
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert solar(entry).dashboard_time == time(18, 0)
    assert await async_get_solar_forecast(hass, entry.entry_id) is not None
