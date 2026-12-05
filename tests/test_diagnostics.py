"""Tests for the diagnostics of a config entry."""

from __future__ import annotations

import json
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.diagnostics import REDACTED
from homeassistant.core import HomeAssistant
from homeassistant.helpers.json import JSONEncoder
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from custom_components.meteoswiss.diagnostics import (
    async_get_config_entry_diagnostics,
)

from .conftest import LOCAL_FORECAST_ITEM_URL, MeteoSwissAPI
from .helpers import setup_entry
from .solar_helpers import (
    SOLAR_NOW,
    plane_subentry_data,
    setup_solar_entry,
    solar_subentry_data,
)


@pytest.mark.usefixtures("meteoswiss_api")
async def test_diagnostics(
    hass: HomeAssistant, hass_client: ClientSessionGenerator
) -> None:
    assert await async_setup_component(hass, "diagnostics", {})
    entry = await setup_entry(hass, unique_id="4500-GRE-WHF")
    client = await hass_client()
    response = await client.get(f"/api/diagnostics/config_entry/{entry.entry_id}")
    assert response.status == 200
    body = await response.json()
    diagnostics = body["data"]

    assert diagnostics["entry"] == {
        "title": REDACTED,
        "unique_id": REDACTED,
        "version": 1,
        "minor_version": 2,
        "data": {
            "postcode": REDACTED,
            "forecast_name": REDACTED,
            "update_interval": 5,
            "station": "GRE",
            "real_time_name": REDACTED,
            "precipitation_station": "WHF",
            "real_time_precipitation_name": REDACTED,
        },
        "options": {},
    }
    assert diagnostics["coordinator"]["last_update_success"] is True
    assert diagnostics["coordinator"]["last_exception"] is None
    assert diagnostics["coordinator"]["update_interval"] == "0:05:00"
    data = diagnostics["data"]
    assert data["forecast"]["plz"] == REDACTED
    assert data["forecast"]["regionForecast"]
    assert data["condition_by_station"]["GRE"]["tre200s0"] == -0.2

    # Nothing that tells where the user lives is left.
    text = json.dumps(diagnostics)
    for secret in ("4500", "Solothurn", "Grenchen", "Riedholz"):
        assert secret not in text, secret


async def _diagnostics(hass: HomeAssistant, entry: Any) -> dict[str, Any]:
    """Return the diagnostics of an entry as the frontend gets them."""
    return json.loads(
        json.dumps(
            await async_get_config_entry_diagnostics(hass, entry), cls=JSONEncoder
        )
    )


async def test_diagnostics_of_the_solar_forecast(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The point and the names chosen are redacted: they tell where."""
    freezer.move_to(SOLAR_NOW)
    entry = await setup_solar_entry(
        hass,
        subentries=[
            solar_subentry_data("Solothurn solar", point="2:450000"),
            plane_subentry_data("Roof of Riedholz"),
        ],
    )
    # The time is frozen, which the login of the HTTP API does not like.
    diagnostics = await _diagnostics(hass, entry)

    assert diagnostics["subentries"] == [
        {"subentry_type": "solar_forecast", "data": {"point": REDACTED}},
        {
            "subentry_type": "pv_plane",
            "data": {
                "peak_power": 10.0,
                "tilt": 30.0,
                "azimuth": 180.0,
                "performance_ratio": 0.8,
                "temperature_correction": False,
            },
        },
    ]
    solar = diagnostics["solar"]
    assert solar["last_update_success"] is True
    assert solar["automatic_point"] is False
    assert solar["planes"] == 1
    assert solar["data"]["point"] == {
        "point_id": REDACTED,
        "point_type": 2,
        "station": None,
        "postcode": REDACTED,
        "name": REDACTED,
        "elevation": REDACTED,
        "latitude": REDACTED,
        "longitude": REDACTED,
    }
    assert solar["data"]["run"] == "2026-12-05T05:00:00+00:00"
    assert solar["data"]["hours"] > 200
    assert solar["data"]["energy_hours"] == {"1": solar["data"]["hours"]}

    text = json.dumps(diagnostics)
    for secret in ("4500", "Solothurn", "Riedholz", "47.2", "7.53"):
        assert secret not in text, secret


async def test_diagnostics_before_the_first_solar_forecast(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
) -> None:
    freezer.move_to(SOLAR_NOW)
    meteoswiss_api.replace(LOCAL_FORECAST_ITEM_URL, body=TimeoutError())
    entry = await setup_solar_entry(hass)
    solar = (await _diagnostics(hass, entry))["solar"]
    assert solar["last_update_success"] is False
    assert solar["last_exception"]
    assert solar["automatic_point"] is True
    assert solar["data"] is None
