"""Pollen measured at a station of the pollen network of MeteoSwiss.

An entry may have one pollen subentry.  Its station measures the pollen
of seven plants by the hour; MeteoSwiss publishes each hour some 40
minutes after its end.  There is no pollen forecast in the open data.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

import aiohttp
from hamsclientfork import MeteoSwissFormatError, PollenMeasurement
from hamsclientfork.client import REQUEST_TIMEOUT
from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import CONF_POLLEN_STATION, DOMAIN, SUBENTRY_POLLEN
from .downloads import async_get_downloads

_LOGGER = logging.getLogger(__name__)

POLLEN_UPDATE_INTERVAL = timedelta(minutes=15)
POLLEN_UPDATE_TIMEOUT = REQUEST_TIMEOUT + 10
# The latest hour is usually 40 to 100 minutes old; older pollen are not
# shown, and a failed update keeps the last hour until then.
POLLEN_MAX_AGE = timedelta(hours=3)


def pollen_subentry(entry: ConfigEntry) -> ConfigSubentry | None:
    """Return the pollen subentry of an entry, if it has one."""
    return next(
        (s for s in entry.subentries.values() if s.subentry_type == SUBENTRY_POLLEN),
        None,
    )


class PollenCoordinator(DataUpdateCoordinator[PollenMeasurement | None]):
    """The latest pollen of the station of a pollen subentry."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, subentry: ConfigSubentry
    ) -> None:
        self.subentry_id = subentry.subentry_id
        self.name_of_device = subentry.title
        self.station = str(subentry.data[CONF_POLLEN_STATION])
        self._downloads = async_get_downloads(hass)
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} pollen {self.station}",
            update_interval=POLLEN_UPDATE_INTERVAL,
        )

    def is_recent(self) -> bool:
        """Return whether there are pollen not older than POLLEN_MAX_AGE."""
        return (
            self.data is not None
            and dt_util.utcnow() - self.data["time"] <= POLLEN_MAX_AGE
        )

    async def _async_update_data(self) -> PollenMeasurement | None:
        try:
            async with asyncio.timeout(POLLEN_UPDATE_TIMEOUT):
                measurement = await self._downloads.pollen(self.station)
        except (aiohttp.ClientError, TimeoutError, MeteoSwissFormatError) as exc:
            if self.is_recent():
                _LOGGER.debug("Pollen of %s kept: %s", self.station, exc)
                return self.data
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="pollen_update_failed",
                translation_placeholders={"station": self.station},
            ) from exc
        # Just after midnight UTC the file of the day has no hour yet.
        if measurement is None:
            return self.data
        return measurement
