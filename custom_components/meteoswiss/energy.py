"""Solar forecast of the energy dashboard."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import DOMAIN


async def async_get_solar_forecast(
    hass: HomeAssistant, config_entry_id: str
) -> dict[str, dict[str, float | int]] | None:
    """Return the energy in Wh of all PV planes of an entry, by hour.

    From the start of the local day on, so the dashboard compares forecast
    and production for the whole of today.
    """
    entry = hass.config_entries.async_get_entry(config_entry_id)
    if (
        entry is None
        or entry.domain != DOMAIN
        or entry.state is not ConfigEntryState.LOADED
    ):
        return None
    solar = entry.runtime_data.solar
    now = dt_util.utcnow()
    if solar is None or not solar.planes or solar.data is None:
        return None
    if not solar.data.is_current(now):
        return None
    start = dt_util.as_utc(dt_util.start_of_local_day())
    return {
        "wh_hours": {
            hour.isoformat(): round(value, 1)
            for hour, value in solar.data.total_energy().items()
            if hour >= start
        }
    }
