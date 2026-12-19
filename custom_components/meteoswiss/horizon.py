"""Terrain horizon of the home of Home Assistant, from swisstopo.

The elevation profile service of swisstopo (api3.geo.admin.ch) gives the
height of the terrain along a line.  Eighteen lines of 50 km through the
home, each in two opposite directions, give the horizon every 10°: the
highest angle at which the terrain stands, seen from a little above the
ground, with the curvature of the earth and the refraction of the air.

Downloaded once per place and kept (one store for all entries); the sun
counts as hidden while it stands below the horizon (solar.py).  Only in
Switzerland and Liechtenstein, like the forecasts of MeteoSwiss; points
without height, outside the elevation model, are left out.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
from collections.abc import Mapping, Sequence
from typing import Any

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.util.hass_dict import HassKey

from .const import DOMAIN
from .solar import HORIZON_DIRECTIONS, Horizon

_LOGGER = logging.getLogger(__name__)

PROFILE_URL = "https://api3.geo.admin.ch/rest/services/profile.json"
# Length of each half line, in metres, and points along a whole line: a
# point every 50 m.
HORIZON_DISTANCE = 25_000.0
PROFILE_POINTS = 1001
# The modules are some metres above the ground; terrain closer than
# NEAR_DISTANCE is the roof, the garden or the neighbours, not the
# horizon.
OBSERVER_HEIGHT = 5.0
NEAR_DISTANCE = 150.0
EARTH_RADIUS = 6_371_000.0
# Refraction bends the light along the curvature of the earth.
REFRACTION = 0.13
# A request may take long; the service is free, so one after the other.
REQUEST_TIMEOUT = 30
# The horizon is downloaded again when the home moved farther.
MOVED_DISTANCE = 100.0
STORAGE_VERSION = 1

DATA_HORIZON: HassKey[HorizonCache] = HassKey(f"{DOMAIN}_horizon")


class HorizonError(ValueError):
    """The profiles do not give a horizon."""


def to_lv95(latitude: float, longitude: float) -> tuple[float, float]:
    """Return easting and northing (LV95) of a WGS84 position.

    The approximate formulas of swisstopo, within about a metre in
    Switzerland.
    """
    phi = (latitude * 3600 - 169028.66) / 10000
    lam = (longitude * 3600 - 26782.5) / 10000
    easting = (
        2600072.37
        + 211455.93 * lam
        - 10938.51 * lam * phi
        - 0.36 * lam * phi**2
        - 44.54 * lam**3
    )
    northing = (
        1200147.07
        + 308807.95 * phi
        + 3745.25 * lam**2
        + 76.63 * phi**2
        - 194.56 * lam**2 * phi
        + 119.79 * phi**3
    )
    return easting, northing


def profile_lines(latitude: float, longitude: float) -> list[list[list[float]]]:
    """Return the lines to ask the profiles of, as LV95 coordinates.

    Line i runs from the direction 10° × i + 180° to the direction 10° × i,
    through the home in its middle.  Grid north of LV95 is within 1.5° of
    true north in Switzerland.
    """
    easting, northing = to_lv95(latitude, longitude)
    step = 360 / HORIZON_DIRECTIONS
    lines = []
    for index in range(HORIZON_DIRECTIONS // 2):
        angle = math.radians(step * index)
        east = HORIZON_DISTANCE * math.sin(angle)
        north = HORIZON_DISTANCE * math.cos(angle)
        lines.append(
            [
                [round(easting - east, 1), round(northing - north, 1)],
                [round(easting + east, 1), round(northing + north, 1)],
            ]
        )
    return lines


def _height(point: Mapping[str, Any]) -> float | None:
    alts = point.get("alts")
    if not isinstance(alts, Mapping):
        return None
    for model in ("COMB", "DTM2", "DTM25"):
        value = alts.get(model)
        if isinstance(value, int | float):
            return float(value)
    return None


def _distance(point: Mapping[str, Any]) -> float:
    value = point.get("dist")
    if not isinstance(value, int | float):
        raise HorizonError(f"profile point without distance: {point!r}")
    return float(value)


def horizon_from_profiles(profiles: Sequence[Sequence[Mapping[str, Any]]]) -> Horizon:
    """Return the horizon from the profiles of profile_lines().

    Each profile is the list the profile service answers.  The home is in
    the middle of each line, at HORIZON_DISTANCE from its start.
    """
    if len(profiles) != HORIZON_DIRECTIONS // 2:
        raise HorizonError(f"{len(profiles)} profiles instead of 18")
    angles: list[float] = [0.0] * HORIZON_DIRECTIONS
    drop_factor = (1 - REFRACTION) / (2 * EARTH_RADIUS)
    for index, profile in enumerate(profiles):
        points = [(_distance(p) - HORIZON_DISTANCE, _height(p)) for p in profile]
        home = [h for d, h in points if abs(d) <= 50 and h is not None]
        if not home:
            raise HorizonError("no height at the home: outside the elevation model")
        observer = home[0] + OBSERVER_HEIGHT
        forward = backward = 0.0
        for offset, height in points:
            distance = abs(offset)
            if height is None or distance < NEAR_DISTANCE:
                continue
            rise = height - distance**2 * drop_factor - observer
            angle = math.degrees(math.atan2(rise, distance))
            if offset > 0:
                forward = max(forward, angle)
            else:
                backward = max(backward, angle)
        angles[index] = round(forward, 1)
        angles[index + HORIZON_DIRECTIONS // 2] = round(backward, 1)
    return tuple(angles)


async def async_download_horizon(
    session: aiohttp.ClientSession, latitude: float, longitude: float
) -> Horizon:
    """Download the profiles of the home and return its horizon."""
    profiles = []
    for line in profile_lines(latitude, longitude):
        geometry = json.dumps({"type": "LineString", "coordinates": line})
        async with asyncio.timeout(REQUEST_TIMEOUT):
            response = await session.get(
                PROFILE_URL,
                params={
                    "geom": geometry,
                    "sr": "2056",
                    "nb_points": str(PROFILE_POINTS),
                },
            )
            response.raise_for_status()
            profile = await response.json(content_type=None)
        if not isinstance(profile, list):
            raise HorizonError(f"profile is not a list: {str(profile)[:100]}")
        profiles.append(profile)
    return horizon_from_profiles(profiles)


# The area of the elevation model asked for (LV95, with the neighbours of
# Switzerland and Liechtenstein): homes outside download nothing.
LV95_AREA = ((2_450_000.0, 2_870_000.0), (1_050_000.0, 1_320_000.0))


def covers(latitude: float, longitude: float) -> bool:
    """Return whether swisstopo can give the horizon of a place."""
    if not (40 <= latitude <= 52 and 0 <= longitude <= 16):
        return False  # The approximate formulas are only good nearby.
    easting, northing = to_lv95(latitude, longitude)
    (west, east), (south, north) = LV95_AREA
    return west <= easting <= east and south <= northing <= north


def distance_between(first: tuple[float, float], second: tuple[float, float]) -> float:
    """Return the distance in metres of two close WGS84 positions."""
    north = math.radians(second[0] - first[0]) * EARTH_RADIUS
    east = (
        math.radians(second[1] - first[1])
        * EARTH_RADIUS
        * math.cos(math.radians(first[0]))
    )
    return math.hypot(north, east)


def async_get_horizon_cache(hass: HomeAssistant) -> HorizonCache:
    """Return the horizon shared by the entries of this Home Assistant."""
    if (cache := hass.data.get(DATA_HORIZON)) is None:
        cache = hass.data[DATA_HORIZON] = HorizonCache(hass)
    return cache


class HorizonCache:
    """The horizon of the home, downloaded once and stored."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.horizon"
        )
        self._loaded = False
        self._place: tuple[float, float] | None = None
        self._horizon: Horizon | None = None
        self._lock = asyncio.Lock()

    def _home(self) -> tuple[float, float]:
        return (self._hass.config.latitude, self._hass.config.longitude)

    async def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        stored = await self._store.async_load()
        if not stored:
            return
        try:
            place = (float(stored["latitude"]), float(stored["longitude"]))
            angles = tuple(float(a) for a in stored["angles"])
        except (KeyError, TypeError, ValueError) as exc:
            _LOGGER.warning("Ignoring the stored terrain horizon: %r", exc)
            return
        if len(angles) != HORIZON_DIRECTIONS:
            _LOGGER.warning(
                "Ignoring the stored terrain horizon: %d angles", len(angles)
            )
            return
        self._place, self._horizon = place, angles

    async def stored(self) -> Horizon | None:
        """Return the stored horizon if it is the one of the home, else None."""
        await self._load()
        if self._place is None or distance_between(self._place, self._home()) > (
            MOVED_DISTANCE
        ):
            return None
        return self._horizon

    async def get(self) -> Horizon:
        """Return the horizon of the home, downloading it if needed.

        Network and HTTP errors, and HorizonError, are passed on; nothing
        is stored then.
        """
        async with self._lock:  # Entries share one download.
            if (horizon := await self.stored()) is not None:
                return horizon
            home = self._home()
            _LOGGER.debug("Downloading the terrain horizon of %s", home)
            horizon = await async_download_horizon(
                async_get_clientsession(self._hass), *home
            )
            self._place, self._horizon = home, horizon
            await self._store.async_save(
                {"latitude": home[0], "longitude": home[1], "angles": list(horizon)}
            )
            _LOGGER.info("Downloaded the terrain horizon from swisstopo")
            return horizon
