"""Diagnostics of MeteoSwiss config entries."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import (
    AUTOMATIC_POINT,
    CONF_FORECAST_NAME,
    CONF_POSTCODE,
    CONF_REAL_TIME_NAME,
    CONF_REAL_TIME_PRECIPITATION_NAME,
    CONF_SOLAR_POINT,
)
from .coordinator import MeteoSwissConfigEntry
from .solar_coordinator import SolarForecastCoordinator

# The postal code and the names users give may tell where they live.  The
# station codes stay: stations are public and needed to reproduce problems.
TO_REDACT = {
    CONF_POSTCODE,
    CONF_FORECAST_NAME,
    CONF_REAL_TIME_NAME,
    CONF_REAL_TIME_PRECIPITATION_NAME,
    "name",
    "plz",
    "title",
    "unique_id",
}
# A forecast point may be the postal code, or the place, of the user.
POINT_TO_REDACT = {
    "point_id",
    "postcode",
    "name",
    "latitude",
    "longitude",
    "elevation",
}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: MeteoSwissConfigEntry
) -> dict[str, Any]:
    """Return the settings, the update state and the last data of an entry."""
    coordinator = entry.runtime_data
    diagnostics = {
        "entry": async_redact_data(
            {
                "title": entry.title,
                "unique_id": entry.unique_id,
                "version": entry.version,
                "minor_version": entry.minor_version,
                "data": dict(entry.data),
                "options": dict(entry.options),
            },
            TO_REDACT,
        ),
        "coordinator": {
            "last_update_success": coordinator.last_update_success,
            "last_exception": repr(coordinator.last_exception)
            if coordinator.last_exception
            else None,
            "update_interval": str(coordinator.update_interval),
            # Since when a station or the forecast has had no data.
            "no_data_since": dict(coordinator.first_error),
            "issue_raised": dict(coordinator.error_raised),
        },
        "data": async_redact_data(coordinator.data, TO_REDACT),
        # Subentry titles are names users chose; a chosen point may be the
        # postal code.
        "subentries": [
            {
                "subentry_type": subentry.subentry_type,
                "data": async_redact_data(dict(subentry.data), {CONF_SOLAR_POINT}),
            }
            for subentry in entry.subentries.values()
        ],
    }
    if coordinator.solar is not None:
        diagnostics["solar"] = _solar_diagnostics(coordinator.solar)
    if (pollen := coordinator.pollen) is not None:
        diagnostics["pollen"] = {
            "station": pollen.station,
            "last_update_success": pollen.last_update_success,
            "last_exception": repr(pollen.last_exception)
            if pollen.last_exception
            else None,
            "data": None
            if pollen.data is None
            else {**pollen.data, "time": pollen.data["time"].isoformat()},
        }
    return diagnostics


def _solar_diagnostics(solar: SolarForecastCoordinator) -> dict[str, Any]:
    """Return the update state of the solar forecast and a summary of it."""
    data = solar.data
    summary: dict[str, Any] | None = None
    if data is not None:
        hours = list(data.radiation)
        summary = {
            "point": async_redact_data(dict(data.point), POINT_TO_REDACT),
            "substitute": data.substitute,
            "run": data.run.isoformat(),
            "hours": len(hours),
            "first_hour": hours[0].isoformat() if hours else None,
            "last_hour": hours[-1].isoformat() if hours else None,
            "energy_hours": {
                str(index): len(values)
                for index, values in enumerate(data.energy.values(), start=1)
            },
        }
    return {
        "last_update_success": solar.last_update_success,
        "last_exception": repr(solar.last_exception) if solar.last_exception else None,
        "automatic_point": solar.choice == AUTOMATIC_POINT,
        "planes": len(solar.planes),
        # Not the angles: matched with the elevation model, they may tell
        # where the home is.
        "terrain_horizon": {
            "setting": solar.terrain_horizon,
            "module_height": solar.module_height,
            "loaded": solar.horizon is not None,
        },
        "data": summary,
        # The records of the correction by the weather situation: the export
        # to check and improve the model.  They hold no place, only the
        # station measuring the radiation.
        "correction": {
            "setting": solar.correction,
            "station": solar.station,
            "production_sensor": solar.production_sensor is not None,
            "factors": {
                day.isoformat(): asdict(factor)
                for day, factor in (data.factors if data else {}).items()
            },
            "records": [
                record.as_dict() for _, record in sorted(solar.history.records.items())
            ],
        },
    }
