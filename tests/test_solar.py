"""Tests of the solar geometry and the PV yield model (no Home Assistant)."""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from astral import Observer
from astral.sun import azimuth as astral_azimuth
from astral.sun import elevation as astral_elevation

from custom_components.meteoswiss.solar import (
    MAX_DIRECT_NORMAL,
    SOLAR_CONSTANT,
    PVPlane,
    Radiation,
    hour_energy,
    outside_radiation,
    plane_forecast,
    plane_irradiance,
    sun_position,
)

# The test locations: Solothurn, Grenchen, Zürich, Bellinzona, Sion.
PLACES = {
    "Solothurn": (47.2088, 7.5323),
    "Grenchen": (47.1921, 7.3958),
    "Zürich": (47.3769, 8.5417),
    "Bellinzona": (46.1946, 9.0244),
    "Sion": (46.2331, 7.3606),
}

SOUTH = PVPlane(peak_power=10, tilt=30, azimuth=180, performance_ratio=0.8)


@pytest.mark.parametrize("place", PLACES)
@pytest.mark.parametrize(
    "when",
    [
        datetime(2026, 12, 5, 11, 30, tzinfo=UTC),  # Winter noon.
        datetime(2026, 6, 21, 11, 30, tzinfo=UTC),  # Summer noon.
        datetime(2026, 3, 29, 7, 0, tzinfo=UTC),  # Morning, day of DST.
        datetime(2026, 9, 23, 16, 0, tzinfo=UTC),  # Evening, equinox.
    ],
)
def test_sun_position_matches_astral(place: str, when: datetime) -> None:
    latitude, longitude = PLACES[place]
    elevation, azimuth = sun_position(when, latitude, longitude)
    observer = Observer(latitude, longitude)
    expected_elevation = astral_elevation(observer, when, with_refraction=False)
    expected_azimuth = astral_azimuth(observer, when)
    assert elevation == pytest.approx(expected_elevation, abs=0.5)
    assert azimuth == pytest.approx(expected_azimuth, abs=0.5)


def test_sun_position_of_local_time_is_the_same() -> None:
    """A time with an offset is the same moment as in UTC."""
    utc = datetime(2026, 12, 5, 11, 30, tzinfo=UTC)
    local = utc.astimezone(ZoneInfo("Europe/Zurich"))  # 12:30 CET
    assert sun_position(local, 47.2, 7.5) == sun_position(utc, 47.2, 7.5)


def test_sun_below_horizon_at_night() -> None:
    elevation, _ = sun_position(datetime(2026, 12, 5, 0, 0, tzinfo=UTC), 47.2, 7.5)
    assert elevation < -40


def test_no_radiation_gives_no_irradiance() -> None:
    assert plane_irradiance(0, 0, 30, 180, 30, 180) == 0
    assert plane_irradiance(-5, 0, 30, 180, 30, 180) == 0


def test_horizontal_plane_gets_the_global_radiation() -> None:
    """Direct and diffuse parts add up to the global radiation again."""
    assert plane_irradiance(500, 200, 40, 170, 0, 180) == pytest.approx(500)


def test_diffuse_above_global_counts_as_global() -> None:
    assert plane_irradiance(100, 150, 40, 180, 0, 180) == pytest.approx(100)


def test_negative_diffuse_counts_as_zero() -> None:
    assert plane_irradiance(500, -10, 40, 180, 0, 180) == pytest.approx(500)


def test_tilted_south_plane_gains_in_winter() -> None:
    horizontal = 400.0
    tilted = plane_irradiance(horizontal, 100, 20, 180, 30, 180)
    assert tilted > horizontal * 1.3


def test_plane_facing_away_gets_no_direct_radiation() -> None:
    """A vertical north plane at noon sees the sky without the sun and the ground.

    The diffuse radiation from around the sun does not reach it: only the
    isotropic rest, 1 - 877 / 1361 of it, from half of the sky.
    """
    irradiance = plane_irradiance(400, 100, 20, 180, 90, 0)
    direct_normal = 300 / math.sin(math.radians(20))
    isotropic = 1 - direct_normal / SOLAR_CONSTANT
    diffuse_and_ground = 100 * isotropic * 0.5 + 400 * 0.2 * 0.5
    assert irradiance == pytest.approx(diffuse_and_ground)


def test_overcast_sky_is_isotropic() -> None:
    """Without direct radiation no diffuse light comes from the sun's direction."""
    cos_tilt = math.cos(math.radians(40))
    for azimuth in (0, 90, 180):
        irradiance = plane_irradiance(150, 150, 20, 180, 40, azimuth)
        assert irradiance == pytest.approx(
            150 * (1 + cos_tilt) / 2 + 150 * 0.2 * (1 - cos_tilt) / 2
        )


def test_clear_sky_adds_the_circumsolar_light() -> None:
    """A plane facing the low sun gets more diffuse light than from an even sky."""
    elevation, tilt = 20.0, 40.0
    global_radiation, diffuse = 400.0, 80.0
    sin_elevation = math.sin(math.radians(elevation))
    direct_normal = (global_radiation - diffuse) / sin_elevation
    cos_incidence = math.cos(math.radians(90 - elevation - tilt))
    cos_tilt = math.cos(math.radians(tilt))
    anisotropy = direct_normal / SOLAR_CONSTANT
    expected = (
        direct_normal * cos_incidence
        + diffuse
        * (
            anisotropy * cos_incidence / sin_elevation
            + (1 - anisotropy) * (1 + cos_tilt) / 2
        )
        + global_radiation * 0.2 * (1 - cos_tilt) / 2
    )
    irradiance = plane_irradiance(global_radiation, diffuse, elevation, 180, tilt, 180)
    assert irradiance == pytest.approx(expected)
    isotropic = (
        direct_normal * cos_incidence
        + diffuse * (1 + cos_tilt) / 2
        + global_radiation * 0.2 * (1 - cos_tilt) / 2
    )
    assert irradiance > isotropic + 80


def test_flat_roof_changes_little() -> None:
    """At 10° the circumsolar light adds only a few percent to an even sky."""
    elevation, tilt = 20.0, 10.0
    sin_elevation = math.sin(math.radians(elevation))
    direct_normal = 320 / sin_elevation
    cos_incidence = math.cos(math.radians(90 - elevation - tilt))
    cos_tilt = math.cos(math.radians(tilt))
    isotropic = (
        direct_normal * cos_incidence
        + 80 * (1 + cos_tilt) / 2
        + 400 * 0.2 * (1 - cos_tilt) / 2
    )
    flat = plane_irradiance(400, 80, elevation, 180, tilt, 180)
    assert isotropic < flat < isotropic * 1.05
    assert plane_irradiance(400, 80, elevation, 180, 0, 180) == pytest.approx(400)


def test_day_of_year_refines_the_radiation_outside() -> None:
    assert outside_radiation(None) == SOLAR_CONSTANT
    assert outside_radiation(3) == pytest.approx(SOLAR_CONSTANT * 1.033, rel=1e-3)
    assert outside_radiation(185) == pytest.approx(SOLAR_CONSTANT * 0.967, rel=1e-3)
    # The sun is nearer in winter: a little less of the diffuse light
    # counts as circumsolar.
    winter = plane_irradiance(400, 80, 20, 180, 40, 180, 3)
    summer = plane_irradiance(400, 80, 20, 180, 40, 180, 185)
    assert winter < summer


def test_low_sun_counts_as_diffuse() -> None:
    """Below 3° no huge direct irradiance from dividing by a tiny sine."""
    irradiance = plane_irradiance(50, 0, 1, 180, 90, 180)
    assert irradiance == pytest.approx(50 * 0.5 + 50 * 0.2 * 0.5)


def test_direct_normal_is_limited() -> None:
    """Inconsistent data (much direct radiation, low sun) is capped."""
    irradiance = plane_irradiance(600, 0, 5, 180, 90, 180)
    cos_incidence = math.cos(math.radians(5))
    reflected = 600 * 0.2 * 0.5
    assert irradiance == pytest.approx(MAX_DIRECT_NORMAL * cos_incidence + reflected)


def test_hour_energy() -> None:
    assert hour_energy(SOUTH, 500) == pytest.approx(10 * 500 * 0.8)
    assert hour_energy(SOUTH, 0) == 0


def test_hour_energy_is_at_most_the_peak_power() -> None:
    plane = PVPlane(peak_power=5, tilt=30, azimuth=180, performance_ratio=1.0)
    assert hour_energy(plane, 1400) == 5000


def test_temperature_correction() -> None:
    plane = PVPlane(
        peak_power=10,
        tilt=30,
        azimuth=180,
        performance_ratio=0.8,
        temperature_correction=True,
    )
    # Cell at 25 °C: 800 W/m² heat it by 25 K.
    assert hour_energy(plane, 800, 0) == pytest.approx(10 * 800 * 0.8)
    assert hour_energy(plane, 800, 30) == pytest.approx(10 * 800 * 0.8 * 0.88)
    assert hour_energy(plane, 800, -10) > hour_energy(plane, 800, 0)
    # Without a temperature, or without the option, nothing changes.
    assert hour_energy(plane, 800, None) == pytest.approx(10 * 800 * 0.8)
    assert hour_energy(SOUTH, 800, 30) == pytest.approx(10 * 800 * 0.8)


def test_plane_forecast() -> None:
    noon = datetime(2026, 12, 5, 11, 0, tzinfo=UTC)
    night = datetime(2026, 12, 5, 1, 0, tzinfo=UTC)
    radiation = {
        night: Radiation(0.0, 0.0, 0.0),
        noon: Radiation(300.0, 100.0, 45.0),
        noon + timedelta(hours=1): Radiation(None, None, None),
        noon + timedelta(hours=2): Radiation(200.0, None, None),
    }
    energy = plane_forecast(SOUTH, radiation, 47.2088, 7.5323)
    assert set(energy) == {night, noon, noon + timedelta(hours=2)}
    assert energy[night] == 0
    # By hand: sun at 20.5° nearly south, direct normal 200 / sin(20.5°)
    # = 571 W/m², 0.77 of it on the plane: 441.  Diffuse after Hay and
    # Davies: 571 / 1401 = 0.41 of it from the sun's direction, 2.2 times
    # stronger on the plane than on the ground, the rest from 0.93 of the
    # sky: 145.  Plus 4 from the ground: 590 W/m², times 10 kWp and 0.8.
    assert energy[noon] == pytest.approx(4718, rel=0.01)
    # No diffuse radiation: all of it counts as diffuse.
    all_diffuse = (
        200 * (1 + math.cos(math.radians(30))) / 2
        + 200 * 0.2 * (1 - math.cos(math.radians(30))) / 2
    )
    assert energy[noon + timedelta(hours=2)] == pytest.approx(10 * 0.8 * all_diffuse)


def test_plane_forecast_uses_the_temperature_of_the_hour() -> None:
    plane = PVPlane(
        peak_power=10,
        tilt=30,
        azimuth=180,
        performance_ratio=0.8,
        temperature_correction=True,
    )
    noon = datetime(2026, 7, 5, 11, 0, tzinfo=UTC)
    radiation = {noon: Radiation(800.0, 100.0, 60.0)}
    cold = plane_forecast(plane, radiation, 47.2, 7.5, {noon: 0.0})
    hot = plane_forecast(plane, radiation, 47.2, 7.5, {noon: 35.0})
    other_hour = plane_forecast(
        plane, radiation, 47.2, 7.5, {noon - timedelta(hours=1): 35.0}
    )
    unknown = plane_forecast(plane, radiation, 47.2, 7.5)
    assert hot[noon] < cold[noon]
    assert other_hour[noon] == unknown[noon]
