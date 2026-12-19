"""End-to-end tests against the real MeteoSwiss services (run with --live)."""

from __future__ import annotations

import asyncio
import socket
from collections.abc import AsyncGenerator
from unittest.mock import patch

import pytest
import pytest_socket
from aiohttp import ThreadedResolver
from homeassistant import config_entries
from homeassistant.components.weather import (
    DOMAIN as WEATHER_DOMAIN,
)
from homeassistant.components.weather import (
    SERVICE_GET_FORECASTS,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component import plugins

from custom_components.meteoswiss.const import DOMAIN

from .conftest import LOCATIONS

pytestmark = [
    pytest.mark.live,
    pytest.mark.usefixtures("socket_enabled", "real_resolver"),
]


@pytest.fixture
async def real_resolver(monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[None]:
    """Resolve host names for the real aiohttp session of Home Assistant.

    The test plugin blocks DNS and connections to other hosts than localhost,
    and shares one resolver across the event loops of all tests.
    """
    monkeypatch.setattr(socket, "getaddrinfo", plugins._real_getaddrinfo)
    monkeypatch.setattr(socket.socket, "connect", pytest_socket._true_connect)
    resolver = ThreadedResolver()
    resolver.real_close = resolver.close  # type: ignore[attr-defined]
    with patch(
        "homeassistant.helpers.aiohttp_client._async_make_resolver",
        return_value=resolver,
    ):
        yield


@pytest.mark.parametrize("location", sorted(LOCATIONS))
async def test_setup_flow_and_entities(hass: HomeAssistant, location: str) -> None:
    plz, lat, lon, _, _ = LOCATIONS[location]
    await asyncio.sleep(1.1)  # Nominatim allows one request per second.
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"latitude": lat, "longitude": lon}
    )
    assert result["step_id"] == "user_two"
    assert not result["errors"], result["errors"]
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"postcode": str(plz), "forecast_name": "Live", "update_interval": 5},
    )
    assert result["step_id"] == "user_three"
    defaults = {str(field): field.default() for field in result["data_schema"].schema}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            "station": defaults["station"],
            "real_time_name": "Live station",
            "precipitation_station": defaults["precipitation_station"],
            "real_time_precipitation_name": "Live rain",
        },
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = hass.config_entries.async_get_entry(result["result"].entry_id)
    assert entry is not None and entry.state is ConfigEntryState.LOADED

    state = hass.states.get("weather.live")
    assert state is not None
    assert state.state not in ("unavailable", "unknown"), state
    temperature = hass.states.get("sensor.live_station_temperature")
    assert temperature is not None
    assert float(temperature.state) == pytest.approx(0, abs=50)

    response = await hass.services.async_call(
        WEATHER_DOMAIN,
        SERVICE_GET_FORECASTS,
        {"entity_id": "weather.live", "type": "daily"},
        blocking=True,
        return_response=True,
    )
    assert len(response["weather.live"]["forecast"]) >= 5  # type: ignore[index,arg-type]
    response = await hass.services.async_call(
        WEATHER_DOMAIN,
        SERVICE_GET_FORECASTS,
        {"entity_id": "weather.live", "type": "hourly"},
        blocking=True,
        return_response=True,
    )
    hourly = response["weather.live"]["forecast"]  # type: ignore[index]
    assert sum(1 for h in hourly if h.get("condition")) >= 6 * 24  # type: ignore[union-attr]


# The places of the solar forecast tests: postal code, latitude, longitude.
SOLAR_PLACES = {
    "Solothurn": (4500, 47.2088, 7.5323),
    "Grenchen": (2540, 47.1921, 7.3958),
    "Zürich": (8005, 47.3870, 8.5200),
    "Bellinzona": (6500, 46.1946, 9.0244),
    "Sion": (1950, 46.2331, 7.3606),
}


@pytest.mark.parametrize("place", sorted(SOLAR_PLACES))
async def test_solar_forecast(hass: HomeAssistant, place: str) -> None:
    """The flows and the forecast of the postal code point, two days ahead."""
    from homeassistant.config_entries import ConfigSubentryData
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.meteoswiss.energy import async_get_solar_forecast

    postcode, latitude, longitude = SOLAR_PLACES[place]
    hass.config.latitude = latitude
    hass.config.longitude = longitude
    await hass.config.async_set_time_zone("Europe/Zurich")
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"postcode": postcode, "forecast_name": "Live", "update_interval": 5},
        subentries_data=[
            ConfigSubentryData(
                subentry_type="pv_plane",
                title="Live roof",
                data={
                    "peak_power": 10.0,
                    "tilt": 30.0,
                    "azimuth": 180.0,
                    "performance_ratio": 0.8,
                    "temperature_correction": True,
                },
                unique_id=None,
            )
        ],
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED

    # The flow offers the postal code point and the points around it.
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, "solar_forecast"),
        context={"source": config_entries.SOURCE_USER},
    )
    assert result["type"] is FlowResultType.FORM, result
    assert result["description_placeholders"]["automatic"] != str(postcode)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"name": "Live solar", "point": "automatic"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    # The first solar forecast is downloaded in the background.
    await hass.async_block_till_done(wait_background_tasks=True)

    run = hass.states.get("sensor.live_solar_forecast_run")
    assert run is not None
    assert run.state not in ("unavailable", "unknown"), run
    assert run.attributes["substitute"] is False
    assert run.attributes["point_type"] == "postal_code"
    tomorrow = hass.states.get("sensor.live_solar_irradiation_tomorrow")
    assert tomorrow is not None
    # Between a dark winter day and a clear summer day.
    assert 0 < float(tomorrow.state) < 9
    energy = hass.states.get("sensor.live_roof_energy_production_tomorrow")
    assert energy is not None
    assert 0 < float(energy.state) < 100
    forecast = await async_get_solar_forecast(hass, entry.entry_id)
    assert forecast is not None
    assert len(forecast["wh_hours"]) > 24 * 7
    # The terrain horizon of swisstopo, downloaded in the background.
    horizon = entry.runtime_data.solar.horizon
    assert horizon is not None
    assert len(horizon) == 36
    assert all(0 <= angle < 45 for angle in horizon)
