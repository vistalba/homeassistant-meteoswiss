"""Tests of the flows of the solar forecast and of the PV planes."""

from __future__ import annotations

import json
from datetime import time
from pathlib import Path
from typing import Any

import aiohttp
import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import SOURCE_RECONFIGURE, SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir

from custom_components.meteoswiss.const import (
    AUTOMATIC_POINT,
    CONF_AZIMUTH,
    CONF_CORRECTION,
    CONF_DASHBOARD_DAYS,
    CONF_DASHBOARD_FORECAST_DAY,
    CONF_DASHBOARD_FORECAST_TIME,
    CONF_MODULE_HEIGHT,
    CONF_PEAK_POWER,
    CONF_PERFORMANCE_RATIO,
    CONF_PRODUCTION_SENSOR,
    CONF_SNOW_CLEAR_POWER,
    CONF_SOLAR_POINT,
    CONF_TEMPERATURE_CORRECTION,
    CONF_TERRAIN_HORIZON,
    CONF_TILT,
    DASHBOARD_DAY_BEFORE,
    DASHBOARD_SAME_DAY,
    DEFAULT_DASHBOARD_DAYS,
    DEFAULT_MODULE_HEIGHT,
    DEFAULT_SNOW_CLEAR_POWER,
    DOMAIN,
    MAX_DASHBOARD_DAYS,
    MAX_MODULE_HEIGHT,
    MAX_PV_PLANES,
    MAX_SNOW_CLEAR_POWER,
    MIN_DASHBOARD_DAYS,
    MIN_MODULE_HEIGHT,
    MIN_SNOW_CLEAR_POWER,
    POINT_CHOICES,
    SUBENTRY_PV_PLANE,
    SUBENTRY_SOLAR,
)
from custom_components.meteoswiss.correction import (
    CORRECTION_CAUTIOUS,
    CORRECTION_OFF,
    CORRECTION_PESSIMISTIC,
)

from .conftest import (
    LOCAL_FORECAST_POINTS_URL,
    LOCATIONS,
    SOLOTHURN_ENTRY_DATA,
    MeteoSwissAPI,
)
from .solar_helpers import (
    ROOF,
    SOLAR_NOW,
    plane_subentry_data,
    setup_solar_entry,
    solar_subentry_data,
)

TRANSLATIONS = (
    Path(__file__).parent.parent / "custom_components" / DOMAIN / "translations"
)


def assert_subentry_errors_translated(
    subentry_type: str, result: dict[str, Any]
) -> None:
    """Every error is a field of the form and has an English text."""
    english = json.loads((TRANSLATIONS / "en.json").read_text())
    texts = english["config_subentries"][subentry_type]["error"]
    fields = {str(field) for field in result["data_schema"].schema}
    assert result["errors"]
    for field, error in result["errors"].items():
        assert field in fields | {"base"}, field
        assert error in texts, error


def options_of(result: dict[str, Any], field: str) -> list[dict[str, str]]:
    for key, selector in result["data_schema"].schema.items():
        if str(key) == field:
            return list(selector.config["options"])
    raise AssertionError(field)


@pytest.fixture(autouse=True)
def _now(freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(SOLAR_NOW)


async def _start(
    hass: HomeAssistant, entry_id: str, subentry_type: str
) -> dict[str, Any]:
    return await hass.config_entries.subentries.async_init(
        (entry_id, subentry_type), context={"source": SOURCE_USER}
    )


async def _reconfigure(
    hass: HomeAssistant, entry_id: str, subentry_id: str, subentry_type: str
) -> dict[str, Any]:
    return await hass.config_entries.subentries.async_init(
        (entry_id, subentry_type),
        context={"source": SOURCE_RECONFIGURE, "subentry_id": subentry_id},
    )


async def test_add_solar_forecast(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    entry = await setup_solar_entry(hass, subentries=[])
    result = await _start(hass, entry.entry_id, SUBENTRY_SOLAR)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["description_placeholders"] == {
        "automatic": "Solothurn (4500) · 435 m",
        "min_snow_clear_power": "5",
        "max_snow_clear_power": "80",
        "min_dashboard_days": "0",
        "max_dashboard_days": "30",
        "min_module_height": "0",
        "max_module_height": "100",
    }
    options = options_of(result, CONF_SOLAR_POINT)
    assert options[0] == {
        "value": AUTOMATIC_POINT,
        "label": "Auto: Solothurn (4500) · 435 m",
    }
    # The points nearby, the closest first, within 30 km.
    assert 1 < len(options) <= POINT_CHOICES + 1
    labels = [option["label"] for option in options[1:]]
    assert labels[0] == "Solothurn (4500) · 435 m · 0.0 km"
    assert any(label.startswith("Grenchen (GRE)") for label in labels)
    distances = [
        float(label.rsplit("· ", 1)[1].removesuffix(" km")) for label in labels
    ]
    assert distances == sorted(distances)
    assert max(distances) <= 30

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"name": "  Home solar ", CONF_SOLAR_POINT: "1:774"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    (subentry,) = entry.subentries.values()
    assert subentry.subentry_type == SUBENTRY_SOLAR
    assert subentry.title == "Home solar"
    # The correction by the weather situation is cautious by default.
    assert dict(subentry.data) == {
        CONF_SOLAR_POINT: "1:774",
        CONF_CORRECTION: CORRECTION_CAUTIOUS,
        CONF_SNOW_CLEAR_POWER: DEFAULT_SNOW_CLEAR_POWER,
        CONF_DASHBOARD_DAYS: DEFAULT_DASHBOARD_DAYS,
        CONF_DASHBOARD_FORECAST_DAY: DASHBOARD_DAY_BEFORE,
        CONF_DASHBOARD_FORECAST_TIME: "18:00",
        CONF_TERRAIN_HORIZON: True,
        CONF_MODULE_HEIGHT: DEFAULT_MODULE_HEIGHT,
    }
    # The entry reloads with the new device and its sensors.
    state = hass.states.get("sensor.home_solar_forecast_run")
    assert state is not None
    assert state.attributes["point"] == "Grenchen"


async def test_suggested_name(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    entry = await setup_solar_entry(hass, subentries=[])
    result = await _start(hass, entry.entry_id, SUBENTRY_SOLAR)
    suggested = {
        str(key): (key.description or {}).get("suggested_value")
        for key in result["data_schema"].schema
    }
    assert suggested == {
        "name": "Solothurn solar",
        CONF_SOLAR_POINT: AUTOMATIC_POINT,
        CONF_CORRECTION: CORRECTION_CAUTIOUS,
        CONF_PRODUCTION_SENSOR: None,
        CONF_SNOW_CLEAR_POWER: DEFAULT_SNOW_CLEAR_POWER,
        CONF_DASHBOARD_DAYS: DEFAULT_DASHBOARD_DAYS,
        CONF_DASHBOARD_FORECAST_DAY: DASHBOARD_DAY_BEFORE,
        CONF_DASHBOARD_FORECAST_TIME: "18:00",
        CONF_TERRAIN_HORIZON: True,
        CONF_MODULE_HEIGHT: DEFAULT_MODULE_HEIGHT,
    }


async def test_only_one_solar_forecast(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    entry = await setup_solar_entry(hass)
    result = await _start(hass, entry.entry_id, SUBENTRY_SOLAR)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_solar_forecast_empty_name(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    entry = await setup_solar_entry(hass, subentries=[])
    result = await _start(hass, entry.entry_id, SUBENTRY_SOLAR)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"name": "   ", CONF_SOLAR_POINT: AUTOMATIC_POINT}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"name": "empty_name"}
    assert_subentry_errors_translated(SUBENTRY_SOLAR, result)


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (aiohttp.ClientConnectionError("down"), "cannot_connect"),
        (TimeoutError(), "cannot_connect"),
    ],
)
async def test_solar_forecast_without_connection(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    error: Exception,
    reason: str,
) -> None:
    entry = await setup_solar_entry(hass, subentries=[])
    meteoswiss_api.replace(LOCAL_FORECAST_POINTS_URL, body=error)
    result = await _start(hass, entry.entry_id, SUBENTRY_SOLAR)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == reason


async def test_solar_forecast_with_changed_point_list(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    entry = await setup_solar_entry(hass, subentries=[])
    meteoswiss_api.replace(LOCAL_FORECAST_POINTS_URL, body=b"id;name\r\n1;x\r\n")
    result = await _start(hass, entry.entry_id, SUBENTRY_SOLAR)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "invalid_data"


async def test_postal_code_without_point_offers_points_around_home(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    postcode, latitude, longitude, station, rain = LOCATIONS["Zürich"]
    hass.config.latitude = latitude
    hass.config.longitude = longitude
    entry = await setup_solar_entry(
        hass,
        subentries=[],
        data={
            **SOLOTHURN_ENTRY_DATA,
            "postcode": postcode,
            "forecast_name": "Zürich",
            "station": station,
            "precipitation_station": rain,
        },
    )
    result = await _start(hass, entry.entry_id, SUBENTRY_SOLAR)
    options = options_of(result, CONF_SOLAR_POINT)
    assert options[0]["label"] == "Auto: 8001"
    assert any(option["label"].startswith("Zürich (8005)") for option in options)
    assert any(
        option["label"].startswith("Zürich / Fluntern (SMA)") for option in options
    )


async def test_reconfigure_solar_forecast(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    entry = await setup_solar_entry(hass)
    subentry = next(
        s for s in entry.subentries.values() if s.subentry_type == SUBENTRY_SOLAR
    )
    result = await _reconfigure(
        hass, entry.entry_id, subentry.subentry_id, SUBENTRY_SOLAR
    )
    assert result["step_id"] == "reconfigure"
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"name": "Roof solar", CONF_SOLAR_POINT: "1:774"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    subentry = entry.subentries[subentry.subentry_id]
    assert subentry.title == "Roof solar"
    assert subentry.data[CONF_SOLAR_POINT] == "1:774"
    # The new point is used at once; the stored forecast of the old is not.
    state = hass.states.get("sensor.solothurn_solar_forecast_run")
    assert state is not None
    assert state.attributes["point"] == "Grenchen"


async def test_reconfigure_keeps_a_point_that_is_gone(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    """The form still shows the chosen point, so the user sees what to fix."""
    entry = await setup_solar_entry(
        hass, subentries=[solar_subentry_data(point="1:999999")]
    )
    assert ir.async_get(hass).async_get_issue(
        DOMAIN, f"{entry.entry_id}_solar_point_missing_{DOMAIN}"
    )
    (subentry,) = entry.subentries.values()
    result = await _reconfigure(
        hass, entry.entry_id, subentry.subentry_id, SUBENTRY_SOLAR
    )
    options = options_of(result, CONF_SOLAR_POINT)
    assert options[-1] == {"value": "1:999999", "label": "1:999999"}
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {"name": "Solothurn solar", CONF_SOLAR_POINT: AUTOMATIC_POINT},
    )
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert not ir.async_get(hass).async_get_issue(
        DOMAIN, f"{entry.entry_id}_solar_point_missing_{DOMAIN}"
    )


async def test_add_pv_plane(hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI) -> None:
    entry = await setup_solar_entry(hass, subentries=[solar_subentry_data()])
    result = await _start(hass, entry.entry_id, SUBENTRY_PV_PLANE)
    assert result["type"] is FlowResultType.FORM
    assert result["description_placeholders"] == {
        "max_planes": "4",
        "min_peak_power": "0.1",
        "max_peak_power": "100",
        "min_performance_ratio": "0.5",
        "max_performance_ratio": "1",
    }
    suggested = {
        str(key): key.description["suggested_value"]
        for key in result["data_schema"].schema
        if key.description
    }
    assert suggested == {
        "name": "PV 1",
        CONF_TILT: 30,
        CONF_AZIMUTH: 180,
        CONF_PERFORMANCE_RATIO: 0.8,
        CONF_TEMPERATURE_CORRECTION: False,
    }
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {
            "name": "Garage",
            CONF_PEAK_POWER: 4.5,
            CONF_TILT: 15,
            CONF_AZIMUTH: 135,
            CONF_PERFORMANCE_RATIO: 0.85,
            CONF_TEMPERATURE_CORRECTION: True,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    plane = next(
        s for s in entry.subentries.values() if s.subentry_type == SUBENTRY_PV_PLANE
    )
    assert plane.title == "Garage"
    assert dict(plane.data) == {
        CONF_PEAK_POWER: 4.5,
        CONF_TILT: 15.0,
        CONF_AZIMUTH: 135.0,
        CONF_PERFORMANCE_RATIO: 0.85,
        CONF_TEMPERATURE_CORRECTION: True,
    }
    state = hass.states.get("sensor.garage_energy_production_today")
    assert state is not None
    assert float(state.state) > 0


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        (CONF_PEAK_POWER, 0.09, "peak_power_out_of_range"),
        (CONF_PEAK_POWER, 0, "peak_power_out_of_range"),
        (CONF_PEAK_POWER, -1, "peak_power_out_of_range"),
        (CONF_PEAK_POWER, 100.01, "peak_power_out_of_range"),
        (CONF_PEAK_POWER, float("nan"), "peak_power_out_of_range"),
        (CONF_PEAK_POWER, float("inf"), "peak_power_out_of_range"),
        (CONF_TILT, -1, "tilt_out_of_range"),
        (CONF_TILT, 91, "tilt_out_of_range"),
        (CONF_AZIMUTH, -1, "azimuth_out_of_range"),
        (CONF_AZIMUTH, 360, "azimuth_out_of_range"),
        (CONF_PERFORMANCE_RATIO, 0.49, "performance_ratio_out_of_range"),
        (CONF_PERFORMANCE_RATIO, 1.01, "performance_ratio_out_of_range"),
    ],
)
async def test_pv_plane_limits_exceeded(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    field: str,
    value: float,
    error: str,
) -> None:
    entry = await setup_solar_entry(hass, subentries=[])
    result = await _start(hass, entry.entry_id, SUBENTRY_PV_PLANE)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"name": "Roof", **ROOF, field: value}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {field: error}
    assert_subentry_errors_translated(SUBENTRY_PV_PLANE, result)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        (CONF_PEAK_POWER, 0.1),
        (CONF_PEAK_POWER, 100),
        (CONF_TILT, 0),
        (CONF_TILT, 90),
        (CONF_AZIMUTH, 0),
        (CONF_AZIMUTH, 359),
        (CONF_PERFORMANCE_RATIO, 0.5),
        (CONF_PERFORMANCE_RATIO, 1),
    ],
)
async def test_pv_plane_limits_reached(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    field: str,
    value: float,
) -> None:
    entry = await setup_solar_entry(hass, subentries=[])
    result = await _start(hass, entry.entry_id, SUBENTRY_PV_PLANE)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"name": "Roof", **ROOF, field: value}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()


async def test_pv_plane_names(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    entry = await setup_solar_entry(hass)
    result = await _start(hass, entry.entry_id, SUBENTRY_PV_PLANE)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"name": " roof ", **ROOF}
    )
    assert result["errors"] == {"name": "name_taken"}
    assert_subentry_errors_translated(SUBENTRY_PV_PLANE, result)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"name": "", **ROOF, CONF_TILT: 100}
    )
    assert result["errors"] == {"name": "empty_name", CONF_TILT: "tilt_out_of_range"}
    assert_subentry_errors_translated(SUBENTRY_PV_PLANE, result)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"name": "Facade", **ROOF, CONF_TILT: 90}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()


async def test_at_most_four_planes(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    entry = await setup_solar_entry(
        hass,
        subentries=[plane_subentry_data(f"Plane {n}") for n in range(MAX_PV_PLANES)],
    )
    result = await _start(hass, entry.entry_id, SUBENTRY_PV_PLANE)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "too_many_planes"
    assert result["description_placeholders"] == {"max_planes": "4"}


async def test_reconfigure_pv_plane(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    entry = await setup_solar_entry(hass)
    before = float(hass.states.get("sensor.roof_energy_production_today").state)
    plane = next(
        s for s in entry.subentries.values() if s.subentry_type == SUBENTRY_PV_PLANE
    )
    result = await _reconfigure(
        hass, entry.entry_id, plane.subentry_id, SUBENTRY_PV_PLANE
    )
    assert result["step_id"] == "reconfigure"
    # Its own name is not taken.
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"name": "Roof", **ROOF, CONF_PEAK_POWER: 20.0}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert entry.subentries[plane.subentry_id].data[CONF_PEAK_POWER] == 20.0
    after = float(hass.states.get("sensor.roof_energy_production_today").state)
    assert after == pytest.approx(before * 2, abs=0.002)


async def test_reconfigure_pv_plane_limits(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    entry = await setup_solar_entry(
        hass, subentries=[plane_subentry_data(), plane_subentry_data("East")]
    )
    plane = next(s for s in entry.subentries.values() if s.title == "Roof")
    result = await _reconfigure(
        hass, entry.entry_id, plane.subentry_id, SUBENTRY_PV_PLANE
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"name": "EAST", **ROOF, CONF_PERFORMANCE_RATIO: 2}
    )
    assert result["errors"] == {
        "name": "name_taken",
        CONF_PERFORMANCE_RATIO: "performance_ratio_out_of_range",
    }


async def test_removing_a_plane_removes_its_device_and_sensors(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    from homeassistant.helpers import device_registry as dr

    entry = await setup_solar_entry(hass)
    plane = next(
        s for s in entry.subentries.values() if s.subentry_type == SUBENTRY_PV_PLANE
    )
    assert hass.config_entries.async_remove_subentry(entry, plane.subentry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.roof_energy_production_today") is None
    names = {
        device.name
        for device in dr.async_entries_for_config_entry(
            dr.async_get(hass), entry.entry_id
        )
    }
    assert "Roof" not in names
    # Without planes the solar device has no energy sensors.
    assert hass.states.get("sensor.solothurn_solar_energy_production_today") is None
    assert hass.states.get("sensor.solothurn_solar_global_radiation") is not None


async def test_removing_the_solar_forecast_stops_it(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    entry = await setup_solar_entry(hass, subentries=[solar_subentry_data()])
    (subentry,) = entry.subentries.values()
    assert hass.config_entries.async_remove_subentry(entry, subentry.subentry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.solar is None
    assert hass.states.get("sensor.solothurn_solar_global_radiation") is None


@pytest.mark.parametrize("subentry_type", [SUBENTRY_SOLAR, SUBENTRY_PV_PLANE])
def test_abort_reasons_are_translated(subentry_type: str) -> None:
    """Custom integrations get no common texts: each reason needs its own."""
    english = json.loads((TRANSLATIONS / "en.json").read_text())
    reasons = set(english["config_subentries"][subentry_type]["abort"])
    assert "reconfigure_successful" in reasons
    source = (
        Path(__file__).parent.parent / "custom_components" / DOMAIN / "config_flow.py"
    ).read_text()
    flow = source.split(
        "class SolarForecastSubentryFlow"
        if subentry_type == SUBENTRY_SOLAR
        else "class PVPlaneSubentryFlow"
    )[1].split("\nclass ")[0]
    import re

    for reason in re.findall(r'reason="(\w+)"', flow):
        assert reason in reasons, reason


async def test_correction_and_production_sensor(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    """Both are kept, and a reconfiguration shows and changes them."""
    hass.states.async_set(
        "sensor.pv_energy",
        "12.5",
        {"device_class": "energy", "unit_of_measurement": "kWh"},
    )
    entry = await setup_solar_entry(hass, subentries=[])
    result = await _start(hass, entry.entry_id, SUBENTRY_SOLAR)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {
            "name": "Home solar",
            CONF_SOLAR_POINT: AUTOMATIC_POINT,
            CONF_CORRECTION: CORRECTION_PESSIMISTIC,
            CONF_PRODUCTION_SENSOR: "sensor.pv_energy",
            CONF_SNOW_CLEAR_POWER: 15,
            CONF_DASHBOARD_DAYS: 30,
            CONF_DASHBOARD_FORECAST_DAY: DASHBOARD_SAME_DAY,
            CONF_DASHBOARD_FORECAST_TIME: "06:30:00",
            CONF_TERRAIN_HORIZON: False,
            CONF_MODULE_HEIGHT: 12.5,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    (subentry,) = entry.subentries.values()
    assert dict(subentry.data) == {
        CONF_SOLAR_POINT: AUTOMATIC_POINT,
        CONF_CORRECTION: CORRECTION_PESSIMISTIC,
        CONF_PRODUCTION_SENSOR: "sensor.pv_energy",
        CONF_SNOW_CLEAR_POWER: 15.0,
        CONF_DASHBOARD_DAYS: 30,
        CONF_DASHBOARD_FORECAST_DAY: DASHBOARD_SAME_DAY,
        CONF_DASHBOARD_FORECAST_TIME: "06:30",
        CONF_TERRAIN_HORIZON: False,
        CONF_MODULE_HEIGHT: 12.5,
    }
    solar = entry.runtime_data.solar
    assert not solar.terrain_horizon
    assert solar.module_height == 12.5
    assert not solar.dashboard_day_before
    assert solar.dashboard_time == time(6, 30)
    assert solar.snow_clear_power == 15.0
    assert solar.dashboard_days == 30
    assert solar.correction == CORRECTION_PESSIMISTIC
    assert solar.production_sensor == "sensor.pv_energy"

    result = await _reconfigure(
        hass, entry.entry_id, subentry.subentry_id, SUBENTRY_SOLAR
    )
    suggested = {
        str(key): (key.description or {}).get("suggested_value")
        for key in result["data_schema"].schema
    }
    assert suggested[CONF_CORRECTION] == CORRECTION_PESSIMISTIC
    assert suggested[CONF_PRODUCTION_SENSOR] == "sensor.pv_energy"
    assert suggested[CONF_SNOW_CLEAR_POWER] == 15.0
    assert suggested[CONF_DASHBOARD_DAYS] == 30
    assert suggested[CONF_DASHBOARD_FORECAST_DAY] == DASHBOARD_SAME_DAY
    assert suggested[CONF_DASHBOARD_FORECAST_TIME] == "06:30"
    assert suggested[CONF_TERRAIN_HORIZON] is False
    assert suggested[CONF_MODULE_HEIGHT] == 12.5
    # Without the sensor and with the correction off.
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {
            "name": "Home solar",
            CONF_SOLAR_POINT: AUTOMATIC_POINT,
            CONF_CORRECTION: CORRECTION_OFF,
        },
    )
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert dict(entry.subentries[subentry.subentry_id].data) == {
        CONF_SOLAR_POINT: AUTOMATIC_POINT,
        CONF_CORRECTION: CORRECTION_OFF,
        CONF_SNOW_CLEAR_POWER: DEFAULT_SNOW_CLEAR_POWER,
        CONF_DASHBOARD_DAYS: DEFAULT_DASHBOARD_DAYS,
        CONF_DASHBOARD_FORECAST_DAY: DASHBOARD_DAY_BEFORE,
        CONF_DASHBOARD_FORECAST_TIME: "18:00",
        CONF_TERRAIN_HORIZON: True,
        CONF_MODULE_HEIGHT: DEFAULT_MODULE_HEIGHT,
    }
    assert entry.runtime_data.solar.production_sensor is None


@pytest.mark.parametrize(
    ("height", "valid"),
    [
        (MIN_MODULE_HEIGHT - 0.5, False),
        (MIN_MODULE_HEIGHT, True),
        (MAX_MODULE_HEIGHT, True),
        (MAX_MODULE_HEIGHT + 0.5, False),
        ("roof", False),
        (None, False),
    ],
)
async def test_module_height_limits(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    height: object,
    valid: bool,
) -> None:
    entry = await setup_solar_entry(hass, subentries=[])
    result = await _start(hass, entry.entry_id, SUBENTRY_SOLAR)
    flow = hass.config_entries.subentries._progress[result["flow_id"]]
    result = await flow.async_step_user(
        {
            "name": "Home solar",
            CONF_SOLAR_POINT: AUTOMATIC_POINT,
            CONF_CORRECTION: CORRECTION_CAUTIOUS,
            CONF_MODULE_HEIGHT: height,
        }
    )
    if valid:
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["data"][CONF_MODULE_HEIGHT] == height
    else:
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {CONF_MODULE_HEIGHT: "module_height_out_of_range"}
        assert_subentry_errors_translated(SUBENTRY_SOLAR, result)


@pytest.mark.parametrize(
    ("power", "valid"),
    [
        (MIN_SNOW_CLEAR_POWER - 1, False),
        (MIN_SNOW_CLEAR_POWER, True),
        (MAX_SNOW_CLEAR_POWER, True),
        (MAX_SNOW_CLEAR_POWER + 0.5, False),
        ("many", False),
    ],
)
async def test_snow_clear_power_limits(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    power: object,
    valid: bool,
) -> None:
    entry = await setup_solar_entry(hass, subentries=[])
    result = await _start(hass, entry.entry_id, SUBENTRY_SOLAR)
    flow = hass.config_entries.subentries._progress[result["flow_id"]]
    result = await flow.async_step_user(
        {
            "name": "Home solar",
            CONF_SOLAR_POINT: AUTOMATIC_POINT,
            CONF_CORRECTION: CORRECTION_CAUTIOUS,
            CONF_SNOW_CLEAR_POWER: power,
        }
    )
    if valid:
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["data"][CONF_SNOW_CLEAR_POWER] == power
    else:
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {
            CONF_SNOW_CLEAR_POWER: "snow_clear_power_out_of_range"
        }
        assert_subentry_errors_translated(SUBENTRY_SOLAR, result)


@pytest.mark.parametrize(
    ("days", "valid"),
    [
        (MIN_DASHBOARD_DAYS - 1, False),
        (MIN_DASHBOARD_DAYS, True),
        (MAX_DASHBOARD_DAYS, True),
        (MAX_DASHBOARD_DAYS + 1, False),
        (7.5, False),
        ("week", False),
    ],
)
async def test_dashboard_days_limits(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    days: object,
    valid: bool,
) -> None:
    entry = await setup_solar_entry(hass, subentries=[])
    result = await _start(hass, entry.entry_id, SUBENTRY_SOLAR)
    flow = hass.config_entries.subentries._progress[result["flow_id"]]
    result = await flow.async_step_user(
        {
            "name": "Home solar",
            CONF_SOLAR_POINT: AUTOMATIC_POINT,
            CONF_CORRECTION: CORRECTION_CAUTIOUS,
            CONF_DASHBOARD_DAYS: days,
        }
    )
    if valid:
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["data"][CONF_DASHBOARD_DAYS] == days
    else:
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {CONF_DASHBOARD_DAYS: "dashboard_days_out_of_range"}
        assert_subentry_errors_translated(SUBENTRY_SOLAR, result)


@pytest.mark.parametrize(
    ("value", "stored"),
    [
        ("00:00:00", "00:00"),
        ("23:59", "23:59"),
        ("7:30", None),
        ("24:00", None),
        ("evening", None),
        ("", None),
    ],
)
async def test_dashboard_forecast_time(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    value: str,
    stored: str | None,
) -> None:
    entry = await setup_solar_entry(hass, subentries=[])
    result = await _start(hass, entry.entry_id, SUBENTRY_SOLAR)
    flow = hass.config_entries.subentries._progress[result["flow_id"]]
    result = await flow.async_step_user(
        {
            "name": "Home solar",
            CONF_SOLAR_POINT: AUTOMATIC_POINT,
            CONF_CORRECTION: CORRECTION_CAUTIOUS,
            CONF_DASHBOARD_FORECAST_TIME: value,
        }
    )
    if stored is not None:
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert result["data"][CONF_DASHBOARD_FORECAST_TIME] == stored
    else:
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {CONF_DASHBOARD_FORECAST_TIME: "invalid_time"}
        assert_subentry_errors_translated(SUBENTRY_SOLAR, result)


async def test_reconfigure_of_an_older_solar_forecast(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    """A subentry of 1.7.0b1 has no correction: cautious is suggested."""
    entry = await setup_solar_entry(hass)
    subentry = next(
        s for s in entry.subentries.values() if s.subentry_type == SUBENTRY_SOLAR
    )
    assert CONF_CORRECTION not in subentry.data
    assert CONF_SNOW_CLEAR_POWER not in subentry.data
    assert CONF_DASHBOARD_DAYS not in subentry.data
    assert CONF_DASHBOARD_FORECAST_TIME not in subentry.data
    assert entry.runtime_data.solar.snow_clear_power == DEFAULT_SNOW_CLEAR_POWER
    assert entry.runtime_data.solar.dashboard_days == DEFAULT_DASHBOARD_DAYS
    assert entry.runtime_data.solar.dashboard_day_before
    assert entry.runtime_data.solar.dashboard_time == time(18, 0)
    assert entry.runtime_data.solar.correction == CORRECTION_CAUTIOUS
    result = await _reconfigure(
        hass, entry.entry_id, subentry.subentry_id, SUBENTRY_SOLAR
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"name": "Solar", CONF_SOLAR_POINT: AUTOMATIC_POINT}
    )
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert entry.subentries[subentry.subentry_id].data[CONF_CORRECTION] == (
        CORRECTION_CAUTIOUS
    )
    # Nor a power that ends the snow cover: the default.
    assert entry.subentries[subentry.subentry_id].data[CONF_SNOW_CLEAR_POWER] == (
        DEFAULT_SNOW_CLEAR_POWER
    )
    assert entry.subentries[subentry.subentry_id].data[CONF_DASHBOARD_DAYS] == (
        DEFAULT_DASHBOARD_DAYS
    )
