"""Helpers of the tests of the solar forecast."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigSubentryData
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.meteoswiss.const import (
    AUTOMATIC_POINT,
    CONF_AZIMUTH,
    CONF_PEAK_POWER,
    CONF_PERFORMANCE_RATIO,
    CONF_SOLAR_POINT,
    CONF_TEMPERATURE_CORRECTION,
    CONF_TILT,
    DOMAIN,
    SUBENTRY_PV_PLANE,
    SUBENTRY_SOLAR,
)

from .conftest import LOCAL_FORECAST_BASE, SOLOTHURN_ENTRY_DATA

# 2026-12-05, 11:20 local time (CET): the recorded run of 05 UTC is current.
SOLAR_NOW = "2026-12-05T10:20:00+00:00"

ROOF: dict[str, Any] = {
    CONF_PEAK_POWER: 10.0,
    CONF_TILT: 30.0,
    CONF_AZIMUTH: 180.0,
    CONF_PERFORMANCE_RATIO: 0.8,
    CONF_TEMPERATURE_CORRECTION: False,
}


def solar_subentry_data(
    title: str = "Solothurn solar", point: str = AUTOMATIC_POINT
) -> ConfigSubentryData:
    return ConfigSubentryData(
        subentry_type=SUBENTRY_SOLAR,
        title=title,
        data={CONF_SOLAR_POINT: point},
        unique_id=None,
    )


def plane_subentry_data(title: str = "Roof", **data: Any) -> ConfigSubentryData:
    return ConfigSubentryData(
        subentry_type=SUBENTRY_PV_PLANE,
        title=title,
        data={**ROOF, **data},
        unique_id=None,
    )


def solar_entry(
    hass: HomeAssistant,
    subentries: list[ConfigSubentryData] | None = None,
    data: dict[str, Any] | None = None,
    **kwargs: Any,
) -> MockConfigEntry:
    """Add an entry of Solothurn with a solar forecast and one PV plane."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=SOLOTHURN_ENTRY_DATA if data is None else data,
        title=kwargs.pop("title", "Solothurn / Grenchen / Riedholz"),
        subentries_data=[solar_subentry_data(), plane_subentry_data()]
        if subentries is None
        else subentries,
        **kwargs,
    )
    entry.add_to_hass(hass)
    return entry


async def setup_solar_entry(
    hass: HomeAssistant,
    subentries: list[ConfigSubentryData] | None = None,
    data: dict[str, Any] | None = None,
    **kwargs: Any,
) -> MockConfigEntry:
    """Add a solar entry and set it up, with its first solar update."""
    await hass.config.async_set_time_zone("Europe/Zurich")
    entry = solar_entry(hass, subentries, data, **kwargs)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def local_forecast_calls(api: Any) -> list[Any]:
    """Return the requests made for the local forecasts."""
    return [
        call
        for call in api.calls
        if call.request.url.startswith(LOCAL_FORECAST_BASE)
        or "ogd-local-forecasting/items" in call.request.url
    ]


def data_file_calls(api: Any) -> list[Any]:
    """Return the requests of radiation files."""
    return [
        call for call in local_forecast_calls(api) if "vnut12.lssw" in call.request.url
    ]
