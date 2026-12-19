"""Terrain horizon of the home of Home Assistant, from swisstopo.

The elevation profile service of swisstopo (api3.geo.admin.ch) gives the
height of the terrain along a line.  Eighteen lines of 50 km through the
home, each in two opposite directions, give the horizon every 10°: the
highest angle at which the terrain stands, seen from the modules at
their height above the ground, with the curvature of the earth and the
refraction of the air.  Eighteen lines of 600 m with a point every 2 m
add the terrain nearby, such as a hill 100 m away, which the long lines
(a point every 50 m) do not resolve.  The elevation model is the
terrain: without buildings and trees.

Downloaded once per place and kept (one store for all entries) as the
upper convex hull of the terrain in each direction, from which the
horizon follows for any height of the modules; the sun counts as hidden
while it stands below the horizon (solar.py).  Only in Switzerland and
Liechtenstein, like the forecasts of MeteoSwiss; points without height,
outside the elevation model, are left out.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.util.hass_dict import HassKey

from .const import DEFAULT_MODULE_HEIGHT, DOMAIN
from .solar import HORIZON_DIRECTIONS, Horizon

_LOGGER = logging.getLogger(__name__)

PROFILE_URL = "https://api3.geo.admin.ch/rest/services/profile.json"
# Length of each half line, in metres, and points along a whole line: a
# point every 50 m.
HORIZON_DISTANCE = 25_000.0
PROFILE_POINTS = 1001
# The lines of the terrain nearby: 300 m each way, a point every 2 m.
NEAR_LINE_DISTANCE = 300.0
NEAR_PROFILE_POINTS = 301
# Height of the modules above the ground unless set (CONF_MODULE_HEIGHT).
OBSERVER_HEIGHT = DEFAULT_MODULE_HEIGHT
# Terrain closer than this is the plot of the home itself: its slope and
# the position of the home, which is rarely exact to some metres, would
# make a horizon of the ground under the modules.
NEAR_DISTANCE = 25.0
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


def profile_lines(
    latitude: float, longitude: float, length: float = HORIZON_DISTANCE
) -> list[list[list[float]]]:
    """Return the lines to ask the profiles of, as LV95 coordinates.

    Line i runs from the direction 10° × i + 180° to the direction 10° × i,
    through the home in its middle, length metres each way.  Grid north of
    LV95 is within 1.5° of true north in Switzerland.
    """
    easting, northing = to_lv95(latitude, longitude)
    step = 360 / HORIZON_DIRECTIONS
    lines = []
    for index in range(HORIZON_DIRECTIONS // 2):
        angle = math.radians(step * index)
        east = length * math.sin(angle)
        north = length * math.cos(angle)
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


# A point of the terrain in a direction: distance from the home and height
# above the ground of the home, lowered by the curvature of the earth.
type Point = tuple[float, float]


@dataclass(frozen=True)
class Terrain:
    """The terrain around the home, enough to give its horizon.

    For each of the HORIZON_DIRECTIONS directions, the points of the upper
    convex hull of the terrain, the nearest first: whatever the height of
    the modules, the highest terrain they see is one of them.
    """

    hulls: tuple[tuple[Point, ...], ...]

    def horizon(self, module_height: float = OBSERVER_HEIGHT) -> Horizon:
        """Return the horizon seen from module_height above the ground."""
        return tuple(
            round(
                max(
                    0.0,
                    *(
                        math.degrees(math.atan2(rise - module_height, distance))
                        for distance, rise in hull
                    ),
                ),
                1,
            )
            if hull
            else 0.0
            for hull in self.hulls
        )

    def as_list(self) -> list[list[list[float]]]:
        """Return the hulls to store."""
        return [[[d, r] for d, r in hull] for hull in self.hulls]

    @classmethod
    def from_list(cls, hulls: Any) -> Terrain:
        """Return the terrain as_list() stored; ValueError if broken."""
        if not isinstance(hulls, list) or len(hulls) != HORIZON_DIRECTIONS:
            raise ValueError("not a terrain of 36 directions")
        return cls(
            tuple(tuple((float(d), float(r)) for d, r in hull) for hull in hulls)
        )


def _upper_hull(points: Sequence[Point]) -> tuple[Point, ...]:
    """Return the upper convex hull of points, by distance."""
    hull: list[Point] = []
    for point in sorted(set(points)):
        while len(hull) >= 2:
            (x1, y1), (x2, y2) = hull[-2], hull[-1]
            # Drop the middle point unless it bulges above the new line.
            if (x2 - x1) * (point[1] - y1) - (y2 - y1) * (point[0] - x1) >= 0:
                hull.pop()
            else:
                break
        hull.append(point)
    return tuple(hull)


def _directions(
    profiles: Sequence[Sequence[Mapping[str, Any]]], length: float
) -> tuple[float | None, list[list[Point]]]:
    """Return the ground of the home and the points of each direction."""
    if len(profiles) != HORIZON_DIRECTIONS // 2:
        raise HorizonError(f"{len(profiles)} profiles instead of 18")
    drop_factor = (1 - REFRACTION) / (2 * EARTH_RADIUS)
    directions: list[list[Point]] = [[] for _ in range(HORIZON_DIRECTIONS)]
    grounds: list[float] = []
    for index, profile in enumerate(profiles):
        points = [(_distance(p) - length, _height(p)) for p in profile]
        home = min(
            ((abs(d), h) for d, h in points if abs(d) <= 50 and h is not None),
            default=None,
        )
        if home is not None:
            grounds.append(home[1])
        for offset, height in points:
            distance = abs(offset)
            if height is None or distance < NEAR_DISTANCE:
                continue
            point = (distance, height - distance**2 * drop_factor)
            direction = index if offset > 0 else index + HORIZON_DIRECTIONS // 2
            directions[direction].append(point)
    return (statistics.median(grounds) if grounds else None), directions


def terrain_from_profiles(
    profiles: Sequence[Sequence[Mapping[str, Any]]],
    near_profiles: Sequence[Sequence[Mapping[str, Any]]] = (),
) -> Terrain:
    """Return the terrain from the profiles of profile_lines().

    Each profile is the list the profile service answers, the home in the
    middle of its line.  near_profiles are those of the lines of
    NEAR_LINE_DISTANCE; the ground of the home is taken from them where
    they have it, as they are finer.
    """
    ground, directions = _directions(profiles, HORIZON_DISTANCE)
    if near_profiles:
        near_ground, near = _directions(near_profiles, NEAR_LINE_DISTANCE)
        ground = near_ground if near_ground is not None else ground
        for points, near_points in zip(directions, near, strict=True):
            points.extend(near_points)
    if ground is None:
        raise HorizonError("no height at the home: outside the elevation model")
    return Terrain(
        tuple(
            tuple((round(d, 1), round(h - ground, 2)) for d, h in _upper_hull(points))
            for points in directions
        )
    )


def horizon_from_profiles(
    profiles: Sequence[Sequence[Mapping[str, Any]]],
    near_profiles: Sequence[Sequence[Mapping[str, Any]]] = (),
    module_height: float = OBSERVER_HEIGHT,
) -> Horizon:
    """Return the horizon from the profiles of profile_lines()."""
    return terrain_from_profiles(profiles, near_profiles).horizon(module_height)


async def _download_profiles(
    session: aiohttp.ClientSession,
    latitude: float,
    longitude: float,
    length: float,
    points: int,
) -> list[Any]:
    profiles = []
    for line in profile_lines(latitude, longitude, length):
        geometry = json.dumps({"type": "LineString", "coordinates": line})
        async with asyncio.timeout(REQUEST_TIMEOUT):
            response = await session.get(
                PROFILE_URL,
                params={"geom": geometry, "sr": "2056", "nb_points": str(points)},
            )
            response.raise_for_status()
            profile = await response.json(content_type=None)
        if not isinstance(profile, list):
            raise HorizonError(f"profile is not a list: {str(profile)[:100]}")
        profiles.append(profile)
    return profiles


async def async_download_terrain(
    session: aiohttp.ClientSession, latitude: float, longitude: float
) -> Terrain:
    """Download the profiles of the home and return its terrain."""
    profiles = await _download_profiles(
        session, latitude, longitude, HORIZON_DISTANCE, PROFILE_POINTS
    )
    near = await _download_profiles(
        session, latitude, longitude, NEAR_LINE_DISTANCE, NEAR_PROFILE_POINTS
    )
    return terrain_from_profiles(profiles, near)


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
        self._terrain: Terrain | None = None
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
        if "terrain" not in stored:
            # Stored by 1.7.0b14 or earlier: only the horizon of 5 m.
            _LOGGER.debug("Stored terrain horizon without terrain; downloading it")
            return
        try:
            place = (float(stored["latitude"]), float(stored["longitude"]))
            terrain = Terrain.from_list(stored["terrain"])
        except (KeyError, TypeError, ValueError) as exc:
            _LOGGER.warning("Ignoring the stored terrain horizon: %r", exc)
            return
        self._place, self._terrain = place, terrain

    async def stored(self) -> Terrain | None:
        """Return the stored terrain if it is the one of the home, else None."""
        await self._load()
        if self._place is None or distance_between(self._place, self._home()) > (
            MOVED_DISTANCE
        ):
            return None
        return self._terrain

    async def get(self) -> Terrain:
        """Return the terrain of the home, downloading it if needed.

        Network and HTTP errors, and HorizonError, are passed on; nothing
        is stored then.
        """
        async with self._lock:  # Entries share one download.
            if (terrain := await self.stored()) is not None:
                return terrain
            home = self._home()
            _LOGGER.debug("Downloading the terrain horizon of %s", home)
            terrain = await async_download_terrain(
                async_get_clientsession(self._hass), *home
            )
            self._place, self._terrain = home, terrain
            await self._store.async_save(
                {
                    "latitude": home[0],
                    "longitude": home[1],
                    "terrain": terrain.as_list(),
                }
            )
            _LOGGER.info("Downloaded the terrain horizon from swisstopo")
            return terrain
