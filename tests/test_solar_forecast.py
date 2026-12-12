"""Tests of the solar forecast: coordinator, sensors and energy dashboard."""

from __future__ import annotations

import copy
import json
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

import aiohttp
import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import (
    async_fire_time_changed,
)

from custom_components.meteoswiss.const import DOMAIN
from custom_components.meteoswiss.energy import async_get_solar_forecast
from custom_components.meteoswiss.solar import plane_forecast
from custom_components.meteoswiss.solar_coordinator import (
    SolarForecastCoordinator,
    plane_of,
)
from custom_components.meteoswiss.solar_sensor import SolarSensor

from .conftest import (
    LOCAL_FORECAST_FILE_RE,
    LOCAL_FORECAST_ITEM_URL,
    LOCAL_FORECAST_POINTS_URL,
    LOCATIONS,
    SOLOTHURN_ENTRY_DATA,
    MeteoSwissAPI,
    fixture_bytes,
    local_forecast_file,
)
from .solar_helpers import (
    SOLAR_NOW,
    data_file_calls,
    local_forecast_calls,
    plane_subentry_data,
    setup_solar_entry,
    solar_subentry_data,
)

RUN_05 = datetime(2026, 12, 5, 5, tzinfo=UTC)


def recorded_values(parameter: str, point_id: int = 450000) -> dict[datetime, float]:
    """Read the values of a point from a recorded file, by the end of the hour."""
    values: dict[datetime, float] = {}
    for line in local_forecast_file(parameter).decode().splitlines()[1:]:
        fields = line.split(";")
        if fields[0] == str(point_id):
            end = datetime.strptime(fields[2], "%Y%m%d%H%M").replace(tzinfo=UTC)
            values[end] = float(fields[3])
    return values


def item_with_runs(hours: dict[int, bool]) -> bytes:
    """Return the recorded item with more runs of 2026-12-05.

    hours maps the hour of a run to whether its files are those of the
    run of 05 UTC (same checksum) or new ones (another checksum).
    """
    item = json.loads(fixture_bytes("local_forecast_item_20261205.json"))
    for hour, same in hours.items():
        for parameter in ("gre000h0", "ods000h0", "sre000h0"):
            name = f"vnut12.lssw.202612050500.{parameter}.csv"
            asset = copy.deepcopy(item["assets"][name])
            new_name = f"vnut12.lssw.20261205{hour:02}00.{parameter}.csv"
            asset["href"] = asset["href"].replace(name, new_name)
            if not same:
                asset["file:checksum"] = f"1220{hour:064x}"
            item["assets"][new_name] = asset
    return json.dumps(item).encode()


def solar(entry: Any) -> SolarForecastCoordinator:
    coordinator = entry.runtime_data.solar
    assert coordinator is not None
    return coordinator


def state(hass: HomeAssistant, entity_id: str) -> Any:
    current = hass.states.get(entity_id)
    assert current is not None, entity_id
    return current


@pytest.fixture(autouse=True)
def _now(freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(SOLAR_NOW)


async def test_sensors_of_the_solar_forecast(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    entry = await setup_solar_entry(hass)
    gre = recorded_values("gre000h0")

    # The hour in progress, 10 to 11 UTC, ends at 11 UTC.
    radiation = state(hass, "sensor.solothurn_solar_global_radiation")
    assert float(radiation.state) == gre[datetime(2026, 12, 5, 11, tzinfo=UTC)]
    assert radiation.attributes["unit_of_measurement"] == "W/m²"
    assert radiation.attributes["state_class"] == "measurement"
    forecast = radiation.attributes["forecast"]
    assert forecast[0]["datetime"] == "2026-12-05T10:00:00+00:00"
    assert forecast[0]["global_radiation"] == float(radiation.state)
    assert set(forecast[0]) == {
        "datetime",
        "global_radiation",
        "diffuse_radiation",
        "sunshine_duration",
    }

    # The local day: 23 UTC of the day before to 23 UTC.
    today = sum(
        value
        for end, value in gre.items()
        if datetime(2026, 12, 5, 0, tzinfo=UTC)
        <= end
        <= datetime(2026, 12, 5, 23, tzinfo=UTC)
    )
    tomorrow = sum(
        value
        for end, value in gre.items()
        if datetime(2026, 12, 6, 0, tzinfo=UTC)
        <= end
        <= datetime(2026, 12, 6, 23, tzinfo=UTC)
    )
    assert float(state(hass, "sensor.solothurn_solar_irradiation_today").state) == (
        round(today / 1000, 3)
    )
    assert float(
        state(hass, "sensor.solothurn_solar_irradiation_tomorrow").state
    ) == round(tomorrow / 1000, 3)

    run = state(hass, "sensor.solothurn_solar_forecast_run")
    assert run.state == "2026-12-05T05:00:00+00:00"
    assert run.attributes["point"] == "Solothurn"
    assert run.attributes["point_type"] == "postal_code"
    assert run.attributes["substitute"] is False

    # Energy of the plane: 10 kWp, 30°, south.
    plane_today = float(state(hass, "sensor.roof_energy_production_today").state)
    assert 5 < plane_today < 15
    total_today = float(
        state(hass, "sensor.solothurn_solar_energy_production_today").state
    )
    assert total_today == plane_today
    remaining = float(
        state(hass, "sensor.roof_energy_production_remaining_today").state
    )
    assert 0 < remaining < plane_today
    this_hour = state(hass, "sensor.roof_energy_production_this_hour")
    assert this_hour.attributes["unit_of_measurement"] == "Wh"
    assert this_hour.attributes["forecast"][0]["datetime"] == (
        "2026-12-05T10:00:00+00:00"
    )
    assert this_hour.attributes["forecast"][0]["energy"] == round(
        float(this_hour.state)
    )
    assert float(state(hass, "sensor.roof_energy_production_next_hour").state) > 0
    assert float(state(hass, "sensor.roof_energy_production_tomorrow").state) > 0

    # Disabled by default: the diffuse radiation and the sunshine duration.
    registry = er.async_get(hass)
    for key in ("diffuse_radiation", "sunshine_duration"):
        entity = registry.async_get(f"sensor.solothurn_solar_{key}")
        assert entity is not None
        assert entity.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert entry.state is ConfigEntryState.LOADED


async def test_energy_matches_the_model(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    """The sensors show the sums of the hours the model computes."""
    entry = await setup_solar_entry(hass)
    coordinator = solar(entry)
    assert coordinator.data is not None
    plane = plane_of(next(s for s in entry.subentries.values() if s.title == "Roof"))
    expected = plane_forecast(plane, coordinator.data.radiation, 47.208794, 7.532022)
    day = [
        value
        for start, value in expected.items()
        if datetime(2026, 12, 4, 23, tzinfo=UTC)
        <= start
        < datetime(2026, 12, 5, 23, tzinfo=UTC)
    ]
    assert float(state(hass, "sensor.roof_energy_production_today").state) == round(
        sum(day) / 1000, 3
    )


async def test_entity_ids_and_unique_ids(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    hass.config.language = "de"
    entry = await setup_solar_entry(hass)
    registry = er.async_get(hass)
    solar_id = next(
        s.subentry_id for s in entry.subentries.values() if s.title != "Roof"
    )
    roof_id = next(
        s.subentry_id for s in entry.subentries.values() if s.title == "Roof"
    )
    entity = registry.async_get("sensor.roof_energy_production_today")
    assert entity is not None
    assert entity.unique_id == f"{entry.entry_id}-pv-{roof_id}-energy_today"
    assert entity.config_subentry_id == roof_id
    entity = registry.async_get("sensor.solothurn_solar_global_radiation")
    assert entity is not None
    assert entity.unique_id == f"{entry.entry_id}-solar-global_radiation"
    assert entity.config_subentry_id == solar_id
    run = registry.async_get("sensor.solothurn_solar_forecast_run")
    assert run is not None
    assert run.entity_category is not None


async def test_devices(hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI) -> None:
    entry = await setup_solar_entry(hass)
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    models = {device.name: device.model for device in devices}
    assert models["Solothurn solar"] == "Solar forecast"
    assert models["Roof"] == "PV forecast"


async def test_no_solar_forecast_downloads_nothing(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    """Without subentries the entry is as before: no local forecasts."""
    entry = await setup_solar_entry(hass, subentries=[])
    assert entry.runtime_data.solar is None
    assert not local_forecast_calls(meteoswiss_api)
    assert hass.states.get("sensor.solothurn_solar_global_radiation") is None
    assert await async_get_solar_forecast(hass, entry.entry_id) is None


async def test_reads_only_parts_of_the_files(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    """Spare MeteoSwiss: range requests, two per file, nothing whole."""
    await setup_solar_entry(hass)
    calls = data_file_calls(meteoswiss_api)
    assert calls
    assert all("Range" in call.headers for call in calls)
    # Radiation, and for the correction low clouds and weather symbols.
    assert {LOCAL_FORECAST_FILE_RE.match(c.request.url)[1] for c in calls} == {
        "gre000h0",
        "ods000h0",
        "sre000h0",
        "nprolohs",
        "jww003i0",
    }
    assert len(calls) <= 2 * 5
    assert (
        len(
            [
                c
                for c in local_forecast_calls(meteoswiss_api)
                if "items" in c.request.url
            ]
        )
        == 1
    )


async def test_no_clouds_without_correction(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    """Without a weather station nothing is recorded: no clouds downloaded."""
    data = {k: v for k, v in SOLOTHURN_ENTRY_DATA.items() if k != "station"}
    entry = await setup_solar_entry(hass, data=data)
    files = {
        LOCAL_FORECAST_FILE_RE.match(c.request.url)[1]
        for c in data_file_calls(meteoswiss_api)
    }
    assert files == {"gre000h0", "ods000h0", "sre000h0"}
    assert all(h.low_cloud is None for h in solar(entry).data.radiation.values())


async def test_radiation_without_plane(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    entry = await setup_solar_entry(hass, subentries=[solar_subentry_data()])
    assert state(hass, "sensor.solothurn_solar_global_radiation").state != (
        STATE_UNAVAILABLE
    )
    assert hass.states.get("sensor.solothurn_solar_energy_production_today") is None
    # No planes: nothing for the energy dashboard.
    assert await async_get_solar_forecast(hass, entry.entry_id) is None


async def test_plane_without_solar_subentry(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    entry = await setup_solar_entry(hass, subentries=[plane_subentry_data()])
    assert float(state(hass, "sensor.roof_energy_production_today").state) > 0
    assert hass.states.get("sensor.solothurn_solar_global_radiation") is None
    assert await async_get_solar_forecast(hass, entry.entry_id) is not None


async def test_several_planes(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    entry = await setup_solar_entry(
        hass,
        subentries=[
            solar_subentry_data(),
            plane_subentry_data("East", azimuth=90.0),
            plane_subentry_data("West", azimuth=270.0, peak_power=5.0),
        ],
    )
    east = float(state(hass, "sensor.east_energy_production_today").state)
    west = float(state(hass, "sensor.west_energy_production_today").state)
    total = float(state(hass, "sensor.solothurn_solar_energy_production_today").state)
    assert total == pytest.approx(east + west, abs=0.002)
    forecast = await async_get_solar_forecast(hass, entry.entry_id)
    assert forecast is not None
    assert sum(forecast["wh_hours"].values()) / 1000 >= total - 0.01


async def test_energy_dashboard_forecast(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    entry = await setup_solar_entry(hass)
    forecast = await async_get_solar_forecast(hass, entry.entry_id)
    assert forecast is not None
    hours = forecast["wh_hours"]
    # From local midnight on, every hour, nine days.
    first = datetime.fromisoformat(next(iter(hours)))
    assert first == datetime(2026, 12, 4, 23, tzinfo=UTC)
    assert all(value >= 0 for value in hours.values())
    assert max(hours.values()) <= 10_000
    starts = [datetime.fromisoformat(hour) for hour in hours]
    assert all(
        b - a == timedelta(hours=1) for a, b in zip(starts, starts[1:], strict=False)
    )
    assert len(hours) > 24 * 8


async def test_energy_dashboard_of_unknown_or_unloaded_entries(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    entry = await setup_solar_entry(hass)
    assert await async_get_solar_forecast(hass, "unknown") is None
    await hass.config_entries.async_unload(entry.entry_id)
    assert await async_get_solar_forecast(hass, entry.entry_id) is None


async def test_energy_dashboard_finds_the_platform(hass: HomeAssistant) -> None:
    """The energy integration looks for the platform energy of a domain."""
    from homeassistant.loader import async_get_integration

    integration = await async_get_integration(hass, DOMAIN)
    platform = await integration.async_get_platform("energy")
    assert platform.async_get_solar_forecast is async_get_solar_forecast


async def test_first_update_fails_then_recovers(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Weather and stations work while the solar forecast is unavailable."""
    meteoswiss_api.replace(
        LOCAL_FORECAST_ITEM_URL, body=aiohttp.ClientConnectionError("down")
    )
    entry = await setup_solar_entry(hass)
    assert entry.state is ConfigEntryState.LOADED
    assert state(hass, "weather.solothurn").state != STATE_UNAVAILABLE
    assert state(hass, "sensor.solothurn_solar_global_radiation").state == (
        STATE_UNAVAILABLE
    )
    assert state(hass, "sensor.solothurn_solar_forecast_run").state == (
        STATE_UNAVAILABLE
    )
    assert await async_get_solar_forecast(hass, entry.entry_id) is None

    meteoswiss_api.replace(
        LOCAL_FORECAST_ITEM_URL,
        body=fixture_bytes("local_forecast_item_20261205.json"),
        content_type="application/geo+json",
    )
    freezer.tick(timedelta(minutes=15))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert state(hass, "sensor.solothurn_solar_global_radiation").state != (
        STATE_UNAVAILABLE
    )


async def test_http_error_and_format_error(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    meteoswiss_api.replace(LOCAL_FORECAST_ITEM_URL, status=500, body=b"oops")
    entry = await setup_solar_entry(hass)
    assert not solar(entry).last_update_success
    meteoswiss_api.replace(
        LOCAL_FORECAST_ITEM_URL, body=b"<html>no json</html>", content_type="text/html"
    )
    await solar(entry).async_refresh()
    assert not solar(entry).last_update_success
    meteoswiss_api.replace(
        LOCAL_FORECAST_ITEM_URL, body=b'{"assets": 5}', content_type="application/json"
    )
    await solar(entry).async_refresh()
    assert not solar(entry).last_update_success
    assert entry.state is ConfigEntryState.LOADED


async def test_no_run_yet(hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI) -> None:
    """No item today nor yesterday, as on the first hour of a day."""
    meteoswiss_api.replace(LOCAL_FORECAST_ITEM_URL, status=404, body=b"{}")
    entry = await setup_solar_entry(hass)
    coordinator = solar(entry)
    assert not coordinator.last_update_success
    assert "published no radiation forecast" in str(coordinator.last_exception)


async def test_run_without_all_files(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    """A run whose files are not all published yet is not used."""
    item = json.loads(fixture_bytes("local_forecast_item_20261205.json"))
    for name in list(item["assets"]):
        if "ods000h0" in name:
            del item["assets"][name]
    meteoswiss_api.replace(
        LOCAL_FORECAST_ITEM_URL,
        body=json.dumps(item).encode(),
        content_type="application/json",
    )
    entry = await setup_solar_entry(hass)
    assert not solar(entry).last_update_success
    assert not data_file_calls(meteoswiss_api)


async def test_same_run_is_not_downloaded_again(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
) -> None:
    entry = await setup_solar_entry(hass)
    downloads = len(data_file_calls(meteoswiss_api))
    items = len(local_forecast_calls(meteoswiss_api)) - downloads
    # The next run is due at 06:10 UTC; it is 10:20, so the coordinator
    # looks, but MeteoSwiss has not published a newer one.
    freezer.tick(timedelta(minutes=15))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert len(data_file_calls(meteoswiss_api)) == downloads
    assert len(local_forecast_calls(meteoswiss_api)) - downloads == items + 1
    assert solar(entry).data is not None
    assert solar(entry).data.run == RUN_05


async def test_not_due_downloads_nothing(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Before a new run can be published, no request at all."""
    freezer.move_to("2026-12-05T05:20:00+00:00")
    entry = await setup_solar_entry(hass)
    calls = len(local_forecast_calls(meteoswiss_api))
    freezer.move_to("2026-12-05T06:05:00+00:00")
    await solar(entry).async_refresh()
    assert solar(entry).last_update_success
    assert len(local_forecast_calls(meteoswiss_api)) == calls
    # Ten minutes after the next hour it looks again.
    freezer.move_to("2026-12-05T06:10:00+00:00")
    await solar(entry).async_refresh()
    assert len(local_forecast_calls(meteoswiss_api)) == calls + 1


async def test_new_run_with_same_files_is_not_downloaded(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
) -> None:
    """MeteoSwiss often repeats the files: same checksum, no download."""
    entry = await setup_solar_entry(hass)
    downloads = len(data_file_calls(meteoswiss_api))
    meteoswiss_api.replace(
        LOCAL_FORECAST_ITEM_URL,
        body=item_with_runs({6: True}),
        content_type="application/json",
    )
    freezer.tick(timedelta(minutes=2))
    await solar(entry).async_refresh()
    assert len(data_file_calls(meteoswiss_api)) == downloads
    assert solar(entry).data.run == datetime(2026, 12, 5, 6, tzinfo=UTC)
    assert state(hass, "sensor.solothurn_solar_forecast_run").state == (
        "2026-12-05T06:00:00+00:00"
    )


async def test_new_run_with_new_files_is_downloaded(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
) -> None:
    entry = await setup_solar_entry(hass)
    downloads = data_file_calls(meteoswiss_api)
    meteoswiss_api.replace(
        LOCAL_FORECAST_ITEM_URL,
        body=item_with_runs({6: False}),
        content_type="application/json",
    )
    freezer.tick(timedelta(minutes=2))
    await solar(entry).async_refresh()
    new = data_file_calls(meteoswiss_api)[len(downloads) :]
    assert new
    assert all("202612050600" in call.request.url for call in new)
    assert solar(entry).data.run == datetime(2026, 12, 5, 6, tzinfo=UTC)


async def test_failure_keeps_a_current_forecast(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    entry = await setup_solar_entry(hass)
    meteoswiss_api.replace(
        LOCAL_FORECAST_ITEM_URL,
        body=item_with_runs({6: False}),
        content_type="application/json",
    )
    meteoswiss_api.replace(LOCAL_FORECAST_FILE_RE, body=TimeoutError())
    for _ in range(2):
        freezer.tick(timedelta(minutes=2))
        await solar(entry).async_refresh()
    assert solar(entry).last_update_success
    assert solar(entry).data.run == RUN_05
    assert state(hass, "sensor.solothurn_solar_global_radiation").state != (
        STATE_UNAVAILABLE
    )
    warnings = [r for r in caplog.records if "showing the last one" in r.getMessage()]
    assert len(warnings) == 1  # Not every quarter of an hour.

    # Recovery is logged.
    meteoswiss_api.restore(LOCAL_FORECAST_FILE_RE)
    caplog.clear()
    with caplog.at_level(logging.INFO):
        freezer.tick(timedelta(minutes=2))
        await solar(entry).async_refresh()
    assert solar(entry).data.run == datetime(2026, 12, 5, 6, tzinfo=UTC)
    assert "available again" in caplog.text


async def test_outdated_forecast(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Older than six hours: unavailable, an issue; gone when it recovers."""
    entry = await setup_solar_entry(hass)
    issue_id = f"{entry.entry_id}_solar_forecast_outdated_{DOMAIN}"
    freezer.move_to("2026-12-05T11:01:00+00:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert issue.translation_placeholders == {"run": "2026-12-05 06:00"}
    assert state(hass, "sensor.solothurn_solar_global_radiation").state == (
        STATE_UNAVAILABLE
    )
    # The run sensor tells since when.
    assert state(hass, "sensor.solothurn_solar_forecast_run").state == (
        "2026-12-05T05:00:00+00:00"
    )
    assert await async_get_solar_forecast(hass, entry.entry_id) is None

    meteoswiss_api.replace(
        LOCAL_FORECAST_ITEM_URL,
        body=item_with_runs({10: False}),
        content_type="application/json",
    )
    freezer.tick(timedelta(minutes=16))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    assert state(hass, "sensor.solothurn_solar_global_radiation").state != (
        STATE_UNAVAILABLE
    )


async def test_unload_removes_the_issues(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
) -> None:
    entry = await setup_solar_entry(hass)
    issue_id = f"{entry.entry_id}_solar_forecast_outdated_{DOMAIN}"
    freezer.move_to("2026-12-05T11:01:00+00:00")
    await solar(entry).async_refresh()
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
    await hass.config_entries.async_unload(entry.entry_id)
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_hourly_update_of_the_current_hour(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
) -> None:
    freezer.move_to("2026-12-05T08:50:00+00:00")
    await setup_solar_entry(hass)
    gre = recorded_values("gre000h0")
    radiation = "sensor.solothurn_solar_global_radiation"
    assert (
        float(state(hass, radiation).state) == gre[datetime(2026, 12, 5, 9, tzinfo=UTC)]
    )
    freezer.move_to("2026-12-05T09:00:02+00:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert (
        float(state(hass, radiation).state)
        == gre[datetime(2026, 12, 5, 10, tzinfo=UTC)]
    )


async def test_restored_after_restart(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
) -> None:
    """The stored forecast is shown at once, even when MeteoSwiss fails."""
    entry = await setup_solar_entry(hass)
    before = state(hass, "sensor.roof_energy_production_today").state
    await hass.config_entries.async_unload(entry.entry_id)
    meteoswiss_api.replace(LOCAL_FORECAST_ITEM_URL, body=TimeoutError())
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert state(hass, "sensor.roof_energy_production_today").state == before
    assert solar(entry).data.run == RUN_05


async def test_restored_and_up_to_date_downloads_nothing(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
) -> None:
    entry = await setup_solar_entry(hass)
    await hass.config_entries.async_unload(entry.entry_id)
    downloads = len(data_file_calls(meteoswiss_api))
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert len(data_file_calls(meteoswiss_api)) == downloads


async def test_stored_forecast_of_another_point_is_ignored(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    hass_storage: dict[str, Any],
) -> None:
    entry_id = "solar_entry"
    hass_storage[f"{DOMAIN}.solar.{entry_id}"] = {
        "version": 1,
        "key": f"{DOMAIN}.solar.{entry_id}",
        "data": {"choice": "1:774", "point": {}, "hours": {}},
    }
    meteoswiss_api.replace(LOCAL_FORECAST_ITEM_URL, body=TimeoutError())
    entry = await setup_solar_entry(hass, entry_id=entry_id)
    assert solar(entry).data is None


@pytest.mark.parametrize(
    "stored",
    [
        {"choice": "automatic"},
        {
            "choice": "automatic",
            "point": {},
            "substitute": False,
            "run": "x",
            "checksums": {},
            "hours": {},
        },
        {
            "choice": "automatic",
            "point": {},
            "substitute": False,
            "run": "2026-12-05T05:00:00+00:00",
            "checksums": {},
            "hours": {"2026-12-05T05:00:00+00:00": [1, 2]},
        },
    ],
)
async def test_damaged_store_is_ignored(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    hass_storage: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
    stored: dict[str, Any],
) -> None:
    entry_id = "solar_entry"
    hass_storage[f"{DOMAIN}.solar.{entry_id}"] = {
        "version": 1,
        "key": f"{DOMAIN}.solar.{entry_id}",
        "data": stored,
    }
    entry = await setup_solar_entry(hass, entry_id=entry_id)
    assert "Ignoring the stored solar forecast" in caplog.text
    # It downloads a new one instead.
    assert solar(entry).data is not None
    assert solar(entry).data.run == RUN_05


async def test_past_hours_of_today_are_kept(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    hass_storage: dict[str, Any],
) -> None:
    """Past hours of the local day are kept for the day totals, no older."""
    entry_id = "solar_entry"
    # The local day (CET) starts at 23 UTC of the day before.
    old = datetime(2026, 12, 4, 22, tzinfo=UTC)
    kept = datetime(2026, 12, 4, 23, tzinfo=UTC)
    hass_storage[f"{DOMAIN}.solar.{entry_id}"] = {
        "version": 1,
        "key": f"{DOMAIN}.solar.{entry_id}",
        "data": {
            "choice": "automatic",
            "point": {
                "point_id": 450000,
                "point_type": 2,
                "station": None,
                "postcode": 4500,
                "name": "Solothurn",
                "elevation": 435.0,
                "latitude": 47.208794,
                "longitude": 7.532022,
            },
            "substitute": False,
            "run": "2026-12-05T04:00:00+00:00",
            "checksums": {},
            "hours": {
                old.isoformat(): [300, 100, 30],
                kept.isoformat(): [250, 120, 20],
            },
        },
    }
    entry = await setup_solar_entry(hass, entry_id=entry_id)
    data = solar(entry).data
    assert data is not None
    assert data.run == RUN_05
    assert old not in data.radiation
    # The run of 05 UTC holds that hour too.
    assert kept in data.radiation
    assert min(data.radiation) == kept
    stored = hass_storage[f"{DOMAIN}.solar.{entry_id}"]["data"]
    assert kept.isoformat() in stored["hours"]
    assert old.isoformat() not in stored["hours"]
    # The past is not in the attributes.
    forecast = state(hass, "sensor.solothurn_solar_global_radiation").attributes[
        "forecast"
    ]
    assert all(hour["datetime"] >= "2026-12-05T10:00" for hour in forecast)


async def test_chosen_station_point(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    entry = await setup_solar_entry(
        hass, subentries=[solar_subentry_data(point="1:774"), plane_subentry_data()]
    )
    run = state(hass, "sensor.solothurn_solar_forecast_run")
    assert run.attributes["point"] == "Grenchen"
    assert run.attributes["point_type"] == "station"
    gre = recorded_values("gre000h0", 774)
    assert (
        float(state(hass, "sensor.solothurn_solar_global_radiation").state)
        == (gre[datetime(2026, 12, 5, 11, tzinfo=UTC)])
    )
    assert not ir.async_get(hass).async_get_issue(
        DOMAIN, f"{entry.entry_id}_solar_point_missing_{DOMAIN}"
    )


async def test_chosen_point_is_gone(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    """The postal code stands in, and an issue asks for another point."""
    entry = await setup_solar_entry(
        hass, subentries=[solar_subentry_data(point="1:999999"), plane_subentry_data()]
    )
    run = state(hass, "sensor.solothurn_solar_forecast_run")
    assert run.attributes["point"] == "Solothurn"
    assert run.attributes["substitute"] is True
    issue_id = f"{entry.entry_id}_solar_point_missing_{DOMAIN}"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
    # Unloading removes it: the user may choose another point meanwhile.
    await hass.config_entries.async_unload(entry.entry_id)
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


async def test_postal_code_without_point(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    """Zürich 8001 has no point: the closest postal code point stands in."""
    postcode, latitude, longitude, station, rain = LOCATIONS["Zürich"]
    hass.config.latitude = latitude
    hass.config.longitude = longitude
    data = {
        **SOLOTHURN_ENTRY_DATA,
        "postcode": postcode,
        "forecast_name": "Zürich",
        "station": station,
        "precipitation_station": rain,
    }
    await setup_solar_entry(
        hass, data=data, subentries=[solar_subentry_data("Zürich solar")]
    )
    run = state(hass, "sensor.zurich_solar_forecast_run")
    assert run.attributes["point"] == "Zürich"
    assert run.attributes["substitute"] is True


async def test_no_point_at_all(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    points = fixture_bytes("local_forecast_points.csv").split(b"\r\n")
    only_stations = [points[0]] + [line for line in points[1:] if b";1;" in line[:12]]
    meteoswiss_api.replace(LOCAL_FORECAST_POINTS_URL, body=b"\r\n".join(only_stations))
    entry = await setup_solar_entry(hass)
    coordinator = solar(entry)
    assert not coordinator.last_update_success
    assert "no forecast point" in str(coordinator.last_exception)


async def test_point_without_data(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    meteoswiss_api.replace(
        LOCAL_FORECAST_FILE_RE,
        body=b"point_id;point_type_id;Date;gre000h0\n1;1;202612042100;0\n",
    )
    entry = await setup_solar_entry(hass)
    coordinator = solar(entry)
    assert not coordinator.last_update_success
    assert "no forecast for the point Solothurn" in str(coordinator.last_exception)
    # Not the issue of a chosen point: the point of the postal code is used.
    assert not ir.async_get(hass).async_get_issue(
        DOMAIN, f"{entry.entry_id}_solar_point_missing_{DOMAIN}"
    )


async def test_two_entries_share_the_downloads(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    await hass.config.async_set_time_zone("Europe/Zurich")
    from .solar_helpers import solar_entry

    first = solar_entry(hass, unique_id="a")
    second = solar_entry(
        hass,
        title="Solothurn 2",
        unique_id="b",
        data={**SOLOTHURN_ENTRY_DATA, "update_interval": 10},
    )
    # Setting up the integration sets up both entries.
    await hass.config_entries.async_setup(first.entry_id)
    await hass.async_block_till_done()
    assert second.state is ConfigEntryState.LOADED
    assert solar(first).data is not None
    assert solar(second).data is not None
    items = [
        c for c in local_forecast_calls(meteoswiss_api) if "items" in c.request.url
    ]
    assert len(items) == 1
    assert len(data_file_calls(meteoswiss_api)) <= 2 * 5


def test_forecast_attribute_is_not_recorded() -> None:
    assert "forecast" in SolarSensor._unrecorded_attributes  # noqa: SLF001


async def test_item_of_yesterday_is_used_after_midnight(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
) -> None:
    """At 00:05 UTC today has no run yet; the run of yesterday is used."""
    freezer.move_to("2026-12-06T00:05:00+00:00")
    entry = await setup_solar_entry(hass)
    data = solar(entry).data
    assert data is not None
    assert data.run == RUN_05
    # 19 hours old: shown nowhere.
    assert state(hass, "sensor.solothurn_solar_global_radiation").state == (
        STATE_UNAVAILABLE
    )


async def test_temperature_correction(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    """In December the cells are cold: a little more than without."""
    await setup_solar_entry(
        hass,
        subentries=[
            plane_subentry_data("Plain"),
            plane_subentry_data("Corrected", temperature_correction=True),
        ],
    )
    plain = float(state(hass, "sensor.plain_energy_production_today").state)
    corrected = float(state(hass, "sensor.corrected_energy_production_today").state)
    assert plain < corrected < plain * 1.15


async def test_temperature_correction_without_forecast(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    """Without the forecast of the postal code nothing is corrected."""
    entry = await setup_solar_entry(hass)
    assert solar(entry).temperatures()
    entry.runtime_data.data = {**entry.runtime_data.data, "forecast": None}
    assert solar(entry).temperatures() == {}
    entry.runtime_data.data = None
    assert solar(entry).temperatures() == {}


async def test_day_beyond_the_forecast(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A forecast that ends today has nothing for tomorrow: unknown, not 0."""
    freezer.move_to("2026-12-05T08:50:00+00:00")
    entry = await setup_solar_entry(hass)
    data = solar(entry).data
    assert data is not None
    end = datetime(2026, 12, 5, 23, tzinfo=UTC)
    data.radiation = {k: v for k, v in data.radiation.items() if k < end}
    # The energy is computed again at the start of each hour.
    freezer.move_to("2026-12-05T09:00:02+00:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert state(hass, "sensor.solothurn_solar_irradiation_tomorrow").state == "unknown"
    assert state(hass, "sensor.roof_energy_production_tomorrow").state == "unknown"
    assert state(hass, "sensor.roof_energy_production_today").state != "unknown"


@pytest.mark.parametrize(
    ("now", "start", "end"),
    [
        # Normal day: 24 hours from local midnight (CET, UTC+1).
        (
            "2026-12-05T10:20:00+00:00",
            "2026-12-04T23:00:00+00:00",
            "2026-12-05T23:00:00+00:00",
        ),
        # Just after local midnight, which is 23 UTC the day before.
        (
            "2026-12-05T23:05:00+00:00",
            "2026-12-05T23:00:00+00:00",
            "2026-12-06T23:00:00+00:00",
        ),
        # Start of summer time: 23 hours.
        (
            "2026-03-29T10:00:00+00:00",
            "2026-03-28T23:00:00+00:00",
            "2026-03-29T22:00:00+00:00",
        ),
        # End of summer time: 25 hours.
        (
            "2026-10-25T10:00:00+00:00",
            "2026-10-24T22:00:00+00:00",
            "2026-10-25T23:00:00+00:00",
        ),
    ],
)
async def test_local_day(hass: HomeAssistant, now: str, start: str, end: str) -> None:
    from custom_components.meteoswiss.solar_sensor import _local_day

    await hass.config.async_set_time_zone("Europe/Zurich")
    assert _local_day(datetime.fromisoformat(now), 0) == (
        datetime.fromisoformat(start),
        datetime.fromisoformat(end),
    )
    tomorrow = _local_day(datetime.fromisoformat(now), 1)
    assert tomorrow[0] == datetime.fromisoformat(end)


async def test_clouds_and_symbols_are_stored(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    hass_storage: dict[str, Any],
) -> None:
    """The low cloud cover and the symbol of each hour survive a restart."""
    entry = await setup_solar_entry(hass)
    before = solar(entry).data
    assert before is not None
    noon = datetime(2026, 12, 5, 11, tzinfo=UTC)
    assert before.radiation[noon].low_cloud is not None
    assert before.radiation[noon].symbol is not None
    stored = hass_storage[f"{DOMAIN}.solar.{entry.entry_id}"]["data"]["hours"]
    assert len(stored[noon.isoformat()]) == 5
    await hass.config_entries.async_unload(entry.entry_id)
    meteoswiss_api.replace(LOCAL_FORECAST_ITEM_URL, body=TimeoutError())
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    after = solar(entry).data
    assert after is not None
    assert after.radiation == before.radiation
