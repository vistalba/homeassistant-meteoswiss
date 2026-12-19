"""Solar geometry and the PV yield of the hours of a radiation forecast.

No I/O and nothing of Home Assistant: functions of numbers and times.

MeteoSwiss forecasts the global and the diffuse radiation on a horizontal
surface, as means of an hour.  The irradiance on a tilted module (plane of
array) is the sum of three parts, with the sun at the middle of the hour:

- direct: the direct normal irradiance, (global - diffuse) / sin(elevation),
  times the cosine of the angle between sun and module normal;
- diffuse: the diffuse radiation after Hay and Davies: the bright ring
  around the sun (circumsolar) comes from the sun's direction and is
  projected like the direct beam; the rest comes from the visible part of
  an isotropic sky.  The share of the ring is the direct normal irradiance
  against that outside the atmosphere: none under an overcast sky, where
  this is the isotropic sky of Liu and Jordan;
- reflected: the global radiation reflected by the ground (albedo 0.2).

The module glass reflects more of the light that falls in flat (Martin and
Ruiz, angular loss coefficient 0.16): the direct and the circumsolar light
by their angle of incidence, the light of the sky and of the ground by
the tilt.  Relative to light falling in straight, for which the peak
power is rated.

A terrain horizon (horizon.py) hides the sun: the direct and the
circumsolar light count only for the share of the hour the sun stands
above it.

The energy of an hour is peak power × irradiance / 1000 W/m² ×
performance ratio × correction factor, optionally with the loss of hot
cells, and never more than the peak power for an hour.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

ALBEDO = 0.2
# Below this elevation of the sun all radiation counts as diffuse: dividing
# by the sine of a low sun turns small errors into huge direct irradiance.
MIN_ELEVATION = 3.0
# The direct normal irradiance cannot exceed the solar constant minus the
# losses of a clear atmosphere.
MAX_DIRECT_NORMAL = 1100.0
# Cell temperature: nominal operating cell temperature (NOCT, °C at
# 800 W/m² and 20 °C air) and the power loss per kelvin above 25 °C.
NOCT = 45.0
TEMPERATURE_COEFFICIENT = -0.004
STANDARD_IRRADIANCE = 1000.0
# Angular loss coefficient of Martin and Ruiz, for glass of usual modules.
ANGULAR_LOSS = 0.16
# Directions of a terrain horizon, every 10° from north, clockwise.
HORIZON_DIRECTIONS = 36
# Positions of the sun in an hour checked against the horizon.
HORIZON_SAMPLES = 6

# Height of the terrain in degrees, per direction (HORIZON_DIRECTIONS).
type Horizon = tuple[float, ...]
SOLAR_CONSTANT = 1361.0  # W/m²


@dataclass(frozen=True, kw_only=True)
class PVPlane:
    """A group of modules with the same orientation."""

    peak_power: float  # kWp
    tilt: float  # Degrees from horizontal.
    azimuth: float  # Degrees from north, clockwise: 180 is south.
    performance_ratio: float
    temperature_correction: bool = False


@dataclass(frozen=True)
class Radiation:
    """Forecast of an hour: means in W/m², sunshine in minutes."""

    global_radiation: float | None
    diffuse_radiation: float | None
    sunshine: float | None
    # Low cloud cover (0 to 1) and the weather symbol of MeteoSwiss, at the
    # end of the hour; downloaded only for the forecast correction.
    low_cloud: float | None = None
    symbol: int | None = None


def sun_position(
    when: datetime, latitude: float, longitude: float
) -> tuple[float, float]:
    """Return the elevation and the azimuth of the sun in degrees.

    NOAA's general solar position equations, accurate to about 0.5° for
    Switzerland; no refraction.  Azimuth from north, clockwise.
    """
    when = when.astimezone(UTC)
    day_of_year = when.timetuple().tm_yday
    hour = when.hour + when.minute / 60 + when.second / 3600
    gamma = 2 * math.pi / 365 * (day_of_year - 1 + (hour - 12) / 24)
    equation_of_time = 229.18 * (
        0.000075
        + 0.001868 * math.cos(gamma)
        - 0.032077 * math.sin(gamma)
        - 0.014615 * math.cos(2 * gamma)
        - 0.040849 * math.sin(2 * gamma)
    )
    declination = (
        0.006918
        - 0.399912 * math.cos(gamma)
        + 0.070257 * math.sin(gamma)
        - 0.006758 * math.cos(2 * gamma)
        + 0.000907 * math.sin(2 * gamma)
        - 0.002697 * math.cos(3 * gamma)
        + 0.00148 * math.sin(3 * gamma)
    )
    true_solar_minutes = hour * 60 + equation_of_time + 4 * longitude
    hour_angle = math.radians(true_solar_minutes / 4 - 180)
    phi = math.radians(latitude)
    cos_zenith = math.sin(phi) * math.sin(declination) + math.cos(phi) * math.cos(
        declination
    ) * math.cos(hour_angle)
    zenith = math.acos(max(-1.0, min(1.0, cos_zenith)))
    azimuth = math.degrees(
        math.atan2(
            math.sin(hour_angle),
            math.cos(hour_angle) * math.sin(phi)
            - math.tan(declination) * math.cos(phi),
        )
    )
    return 90 - math.degrees(zenith), (azimuth + 180) % 360


def outside_radiation(day_of_year: int | None) -> float:
    """Return the direct normal irradiance outside the atmosphere in W/m²."""
    if day_of_year is None:
        return SOLAR_CONSTANT
    return SOLAR_CONSTANT * (1 + 0.033 * math.cos(2 * math.pi * day_of_year / 365))


def plane_irradiance(
    global_radiation: float,
    diffuse_radiation: float,
    elevation: float,
    sun_azimuth: float,
    tilt: float,
    azimuth: float,
    day_of_year: int | None = None,
    sun_share: float = 1.0,
) -> float:
    """Return the irradiance in W/m² on a plane from horizontal radiation.

    day_of_year refines the radiation outside the atmosphere (±3 %).
    sun_share is the share of the hour the sun stands above the terrain;
    the direct and the circumsolar light count only for it.
    """
    if global_radiation <= 0:
        return 0.0
    diffuse = min(max(diffuse_radiation, 0.0), global_radiation)
    cos_tilt = math.cos(math.radians(tilt))
    sky_loss, ground_loss = diffuse_angular_losses(tilt)
    reflected = global_radiation * ALBEDO * (1 - cos_tilt) / 2 * ground_loss
    if elevation < MIN_ELEVATION:
        return global_radiation * (1 + cos_tilt) / 2 * sky_loss + reflected
    sin_elevation = math.sin(math.radians(elevation))
    direct_normal = min((global_radiation - diffuse) / sin_elevation, MAX_DIRECT_NORMAL)
    cos_incidence = sin_elevation * cos_tilt + math.cos(
        math.radians(elevation)
    ) * math.sin(math.radians(tilt)) * math.cos(math.radians(sun_azimuth - azimuth))
    beam_loss = angular_loss(cos_incidence)
    direct = direct_normal * max(0.0, cos_incidence) * beam_loss * sun_share
    # Hay and Davies: the anisotropy index is the share of the diffuse
    # radiation that comes from the sun's direction.
    anisotropy = min(max(direct_normal / outside_radiation(day_of_year), 0.0), 1.0)
    beam_ratio = max(0.0, cos_incidence) / sin_elevation
    sky = (
        anisotropy * beam_ratio * beam_loss * sun_share
        + (1 - anisotropy) * (1 + cos_tilt) / 2 * sky_loss
    )
    return direct + diffuse * sky + reflected


def horizon_elevation(horizon: Horizon, azimuth: float) -> float:
    """Return the height of the terrain in a direction, between two directions."""
    step = 360 / len(horizon)
    position = (azimuth % 360) / step
    index = int(position) % len(horizon)
    share = position - int(position)
    following = horizon[(index + 1) % len(horizon)]
    return horizon[index] * (1 - share) + following * share


def sun_share(
    start: datetime, latitude: float, longitude: float, horizon: Horizon | None
) -> float:
    """Return the share of the hour the sun stands above the terrain.

    Of the positions of the hour with the sun above the astronomical
    horizon, those above the terrain: the hourly mean of the direct light
    falls on them.  1 without horizon or with the sun down all the hour.
    """
    if not horizon:
        return 1.0
    up = visible = 0
    for sample in range(HORIZON_SAMPLES):
        moment = start + timedelta(minutes=(sample + 0.5) * 60 / HORIZON_SAMPLES)
        elevation, azimuth = sun_position(moment, latitude, longitude)
        if elevation <= 0:
            continue
        up += 1
        if elevation > horizon_elevation(horizon, azimuth):
            visible += 1
    return visible / up if up else 1.0


def angular_loss(cos_incidence: float) -> float:
    """Return the share of direct light the glass lets through (Martin and Ruiz).

    1 for light falling in straight, 0 for light along the glass or from
    behind.
    """
    if cos_incidence <= 0:
        return 0.0
    return (1 - math.exp(-cos_incidence / ANGULAR_LOSS)) / (
        1 - math.exp(-1 / ANGULAR_LOSS)
    )


def diffuse_angular_losses(tilt: float) -> tuple[float, float]:
    """Return the share of the light of the sky and of the ground let through.

    Martin and Ruiz's approximation for an isotropic sky and ground seen by
    a plane of this tilt.  A horizontal plane sees no ground: 1.
    """
    beta = math.radians(min(max(tilt, 0.0), 180.0))
    first = 4 / (3 * math.pi)
    second = ANGULAR_LOSS / 2 - 0.154

    def loss(term: float) -> float:
        return 1 - math.exp(-(first + second * term) * term / ANGULAR_LOSS)

    sin_beta = math.sin(beta)
    sky = loss(sin_beta + (math.pi - beta - sin_beta) / (1 + math.cos(beta)))
    if beta < 1e-6:
        return sky, 1.0
    ground = loss(sin_beta + (beta - sin_beta) / (1 - math.cos(beta)))
    return sky, ground


def hour_energy(
    plane: PVPlane, irradiance: float, air_temperature: float | None = None
) -> float:
    """Return the energy in Wh a plane produces in an hour of an irradiance."""
    energy = (
        plane.peak_power
        * irradiance
        * plane.performance_ratio
        * (1000 / STANDARD_IRRADIANCE)
    )
    if plane.temperature_correction and air_temperature is not None:
        cell = air_temperature + irradiance * (NOCT - 20) / 800
        energy *= 1 + TEMPERATURE_COEFFICIENT * (cell - 25)
    return min(max(energy, 0.0), plane.peak_power * 1000)


def plane_forecast(
    plane: PVPlane,
    radiation: Mapping[datetime, Radiation],
    latitude: float,
    longitude: float,
    temperatures: Mapping[datetime, float] | None = None,
    horizon: Horizon | None = None,
) -> dict[datetime, float]:
    """Return the energy in Wh of each hour, by the start of the hour (UTC).

    Hours without global radiation are left out.  The terrain horizon hides
    the sun (sun_share).
    """
    energy: dict[datetime, float] = {}
    for start, hour in radiation.items():
        if hour.global_radiation is None:
            continue
        elevation, sun_azimuth = sun_position(
            start + timedelta(minutes=30), latitude, longitude
        )
        irradiance = plane_irradiance(
            hour.global_radiation,
            hour.diffuse_radiation
            if hour.diffuse_radiation is not None
            else hour.global_radiation,
            elevation,
            sun_azimuth,
            plane.tilt,
            plane.azimuth,
            start.timetuple().tm_yday,
            sun_share(start, latitude, longitude, horizon),
        )
        temperature = temperatures.get(start) if temperatures else None
        energy[start] = hour_energy(plane, irradiance, temperature)
    return energy


def diffuse_share(global_radiation: float, elevation: float, day_of_year: int) -> float:
    """Return the diffuse share of a measured global radiation (Erbs et al.).

    Weather stations measure only the global radiation; the share follows
    from the clearness index, the global radiation against that outside
    the atmosphere.  With the sun low, all of it counts as diffuse.
    """
    if global_radiation <= 0 or elevation < MIN_ELEVATION:
        return 1.0
    outside = outside_radiation(day_of_year) * math.sin(math.radians(elevation))
    clearness = min(global_radiation / outside, 1.0)
    if clearness <= 0.22:
        return 1 - 0.09 * clearness
    if clearness <= 0.8:
        return (
            0.9511
            - 0.1604 * clearness
            + 4.388 * clearness**2
            - 16.638 * clearness**3
            + 12.336 * clearness**4
        )
    return 0.165
