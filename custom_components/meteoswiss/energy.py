"""Solar forecast of the energy dashboard."""

from __future__ import annotations

from datetime import datetime, timedelta

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import DOMAIN


async def async_get_solar_forecast(
    hass: HomeAssistant, config_entry_id: str
) -> dict[str, dict[str, float | int]] | None:
    """Return the energy in Wh of all PV planes of an entry, by hour.

    A day shows the forecast taken for it at the set time (by default 18:00
    of the day before), unchanged, as the sensors showed it then, from
    that time on: tomorrow already in the evening, then today and the days
    before, as many as the solar forecast is set to.  So the dashboard
    compares the production with the forecast the day was planned with,
    and a day does not change at midnight.  Days without it show the
    current forecast, from local midnight on; an outdated one is left out.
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
    today = dt_util.as_local(now).date()
    first = today - timedelta(days=solar.dashboard_days)
    hours: dict[datetime, float] = {}
    taken = set()
    for day, record in solar.history.records.items():
        if day >= first and record.dashboard is not None:
            hours |= record.dashboard.energy
            taken.add(day)
    if solar.data.is_current(now):
        start = dt_util.as_utc(dt_util.start_of_local_day())
        hours |= {
            hour: value
            for hour, value in solar.data.total_energy().items()
            if hour >= start and dt_util.as_local(hour).date() not in taken
        }
    if not hours:
        return None
    return {
        "wh_hours": {
            hour.isoformat(): round(value, 1) for hour, value in sorted(hours.items())
        }
    }
