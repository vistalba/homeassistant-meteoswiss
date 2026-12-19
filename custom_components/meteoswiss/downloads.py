"""Downloads from MeteoSwiss, shared by all config entries.

The measurements of all stations come in the same two files, so entries
that update at the same time download them once.  The station list and
the points of the local forecasts change rarely and are kept for a day.
Errors are never kept: the next request tries again.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any, cast

from hamsclientfork import (
    AsyncMeteoSwissClient,
    ForecastPoint,
    ForecastRun,
    PollenMeasurement,
    PollenStation,
    StationType,
)
from hamsclientfork.client import Station, closest_station, filter_stations
from hamsclientfork.local_forecast import RADIATION_PARAMETERS
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from .const import DOMAIN
from .weather_warnings import detail_language

_LOGGER = logging.getLogger(__name__)

DATA_DOWNLOADS: HassKey[SharedDownloads] = HassKey(f"{DOMAIN}_downloads")

# Shorter than the shortest update interval, so every update of an entry
# gets fresh data, but long enough for entries updating together.
DATA_TTL = timedelta(seconds=60)
STATIONS_TTL = timedelta(days=1)
# The points of the local forecasts change as rarely as the stations.
POINTS_TTL = timedelta(days=1)
# The detailed forecast is only downloaded for hourly forecasts, which the
# frontend asks for at every update; its symbols cover three hours each.
PLZ_DETAIL_TTL = timedelta(minutes=30)
# Pollen are measured by the hour and published some 40 minutes later.
POLLEN_TTL = timedelta(minutes=10)

type Rows = tuple[list[dict[str, str]], list[dict[str, str]]]


def async_get_downloads(hass: HomeAssistant) -> SharedDownloads:
    """Return the downloads shared by the entries of this Home Assistant."""
    if (downloads := hass.data.get(DATA_DOWNLOADS)) is None:
        downloads = hass.data[DATA_DOWNLOADS] = SharedDownloads(hass)
    return downloads


class SharedDownloads:
    """Download each MeteoSwiss resource once for all entries."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self.client = AsyncMeteoSwissClient(async_get_clientsession(hass))
        # Values by key, with the time they expire.
        self._cache: dict[str, tuple[datetime, Any]] = {}
        self._pending: dict[str, asyncio.Task[Any]] = {}

    async def _get(
        self, key: str, fetch: Callable[[], Awaitable[Any]], ttl: timedelta
    ) -> Any:
        now = dt_util.utcnow()
        # Keys of the forecast files change every hour: forget expired ones.
        for expired in [k for k, (until, _) in self._cache.items() if until <= now]:
            del self._cache[expired]
        if (cached := self._cache.get(key)) is not None:
            return cached[1]
        if (task := self._pending.get(key)) is None:
            task = self._hass.async_create_background_task(
                self._fetch(key, fetch, ttl), f"{DOMAIN} download {key}"
            )
            # Read the error if every caller gave up waiting for the task.
            task.add_done_callback(lambda t: t.cancelled() or t.exception())
            # The task starts eagerly and may already be done.
            if not task.done():
                self._pending[key] = task
        # A caller that times out does not cancel the download of the others.
        return await asyncio.shield(task)

    async def _fetch(
        self, key: str, fetch: Callable[[], Awaitable[Any]], ttl: timedelta
    ) -> Any:
        try:
            value = await fetch()
        finally:
            self._pending.pop(key, None)
        self._cache[key] = (dt_util.utcnow() + ttl, value)
        _LOGGER.debug("Downloaded %s", key)
        return value

    async def _download_stations(self) -> dict[str, Station]:
        # A client keeps its station list forever; take a new one each day.
        client = AsyncMeteoSwissClient(async_get_clientsession(self._hass))
        return await client.get_all_stations()

    async def forecast(self, postcode: int) -> dict[str, Any]:
        """Return the raw forecast of a postal code."""
        return cast(
            dict[str, Any],
            await self._get(
                f"forecast {postcode}",
                lambda: self.client.get_forecast(postcode),
                DATA_TTL,
            ),
        )

    async def plz_detail(self, postcode: int) -> dict[str, Any]:
        """Return the raw detailed forecast of a postal code.

        The texts of its warnings are in the language of Home Assistant
        (see weather_warnings.detail_language).
        """
        language = detail_language(self._hass.config.language)
        return cast(
            dict[str, Any],
            await self._get(
                f"detailed forecast {postcode} {language}",
                lambda: self.client.get_plz_detail(postcode, language),
                PLZ_DETAIL_TTL,
            ),
        )

    async def measurement_rows(self) -> Rows:
        """Return the rows of the weather and the precipitation network."""
        return cast(
            Rows,
            await self._get("measurements", self.client.get_measurement_rows, DATA_TTL),
        )

    async def forecast_points(self) -> list[ForecastPoint]:
        """Return the points of the local forecasts."""
        return cast(
            list[ForecastPoint],
            await self._get("points", self.client.get_forecast_points, POINTS_TTL),
        )

    async def latest_run(self) -> ForecastRun | None:
        """Return the latest local forecast run with all radiation files."""
        return cast(
            ForecastRun | None,
            await self._get(
                "latest run",
                lambda: self.client.get_latest_run(
                    RADIATION_PARAMETERS, dt_util.utcnow()
                ),
                DATA_TTL,
            ),
        )

    async def point_rows(self, url: str, parameter: str, point: ForecastPoint) -> str:
        """Return the rows of a point in a local forecast file."""

        async def fetch() -> str:
            points = await self.forecast_points()
            return await self.client.get_point_rows(
                url, parameter, point["point_id"], point["point_type"], points
            )

        return cast(
            str,
            await self._get(
                f"rows {url} {point['point_type']}:{point['point_id']}",
                fetch,
                DATA_TTL,
            ),
        )

    async def stations(
        self, station_type: StationType | None = None
    ) -> dict[str, Station]:
        """Return the automatic stations, optionally only those of a type."""
        stations = cast(
            dict[str, Station],
            await self._get("stations", self._download_stations, STATIONS_TTL),
        )
        return filter_stations(stations, station_type)

    async def closest_station(
        self, lat: float, lon: float, station_type: StationType
    ) -> str | None:
        """Return the code of the station of a type closest to a position."""
        return closest_station(await self.stations(station_type), lat, lon)

    async def station_name(self, code: str) -> str | None:
        """Return the name of a station, or None if it does not exist."""
        station = (await self.stations()).get(code)
        return station["name"] if station else None

    async def pollen_stations(self) -> list[PollenStation]:
        """Return the stations of the pollen network."""
        return cast(
            list[PollenStation],
            await self._get(
                "pollen stations", self.client.get_pollen_stations, STATIONS_TTL
            ),
        )

    async def pollen(self, station: str) -> PollenMeasurement | None:
        """Return the latest pollen of a station of the pollen network."""
        return cast(
            PollenMeasurement | None,
            await self._get(
                f"pollen {station}",
                lambda: self.client.get_pollen(station),
                POLLEN_TTL,
            ),
        )
