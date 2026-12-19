"""Tests of the terrain horizon from swisstopo."""

from __future__ import annotations

import logging
import math
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import (
    async_fire_time_changed,
)

from custom_components.meteoswiss.calibration import Plant, expected_energy
from custom_components.meteoswiss.const import (
    CONF_MODULE_HEIGHT,
    CONF_TERRAIN_HORIZON,
    DEFAULT_MODULE_HEIGHT,
    DOMAIN,
)
from custom_components.meteoswiss.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.meteoswiss.horizon import (
    HORIZON_DISTANCE,
    NEAR_DISTANCE,
    NEAR_LINE_DISTANCE,
    NEAR_PROFILE_POINTS,
    PROFILE_POINTS,
    PROFILE_URL,
    HorizonError,
    Terrain,
    async_get_horizon_cache,
    covers,
    horizon_from_profiles,
    profile_lines,
    terrain_from_profiles,
    to_lv95,
)
from custom_components.meteoswiss.solar import (
    PVPlane,
    Radiation,
    angular_loss,
    diffuse_angular_losses,
    horizon_elevation,
    plane_forecast,
    plane_irradiance,
    sun_position,
    sun_share,
)

from .conftest import PROFILE_RE, MeteoSwissAPI, horizon_recording
from .solar_helpers import (
    SOLAR_NOW,
    plane_subentry_data,
    setup_solar_entry,
    solar_subentry_data,
)

SOLOTHURN = (47.2088, 7.5323)
SION = (46.2331, 7.3606)
SOUTH = PVPlane(peak_power=10, tilt=30, azimuth=180, performance_ratio=0.8)


def profile_calls(api: MeteoSwissAPI) -> list[Any]:
    return [c for c in api.calls if c.request.url.startswith(PROFILE_URL)]


# Requests of a download: 18 long lines, then 18 lines of the terrain nearby.
DOWNLOAD_CALLS = 36


def recorded_terrain(place: str) -> Terrain:
    recording = horizon_recording(place)
    return terrain_from_profiles(recording["profiles"], recording["near_profiles"])


def recorded_horizon(place: str, module_height: float = 5.0) -> tuple[float, ...]:
    return recorded_terrain(place).horizon(module_height)


def flat_profile(
    heights: dict[float, float | None],
    home: float = 400.0,
    length: float = HORIZON_DISTANCE,
) -> list:
    """Return a profile of the service with the home in its middle.

    heights maps the distance from the home (negative: the second half of
    the line) to the height there; the rest is at the height of the home.
    """
    points = [{"alts": {"COMB": home}, "dist": length}]
    for offset, height in heights.items():
        points.append({"alts": {"COMB": height}, "dist": length + offset})
    return sorted(points, key=lambda p: p["dist"])


# The geometry.


def test_lv95_of_the_example_of_swisstopo() -> None:
    """The example of swisstopo's approximate formulas.

    Its exact transformation (REFRAME) gives 2 700 000.01 / 1 100 000.03.
    """
    easting, northing = to_lv95(46 + 2 / 60 + 38.87 / 3600, 8 + 43 / 60 + 49.79 / 3600)
    assert easting == pytest.approx(2_699_999.76, abs=0.01)
    assert northing == pytest.approx(1_099_999.97, abs=0.01)


def test_profile_lines_cross_at_the_home() -> None:
    easting, northing = to_lv95(*SOLOTHURN)
    lines = profile_lines(*SOLOTHURN)
    assert len(lines) == 18
    for index, (start, end) in enumerate(lines):
        assert (start[0] + end[0]) / 2 == pytest.approx(easting, abs=0.1)
        assert (start[1] + end[1]) / 2 == pytest.approx(northing, abs=0.1)
        assert math.dist(start, end) == pytest.approx(2 * HORIZON_DISTANCE, abs=0.2)
        # Toward 10° × index from north, clockwise.
        direction = math.degrees(math.atan2(end[0] - start[0], end[1] - start[1]))
        assert direction % 360 == pytest.approx(10 * index, abs=0.01)


@pytest.mark.parametrize(
    ("place", "inside"),
    [
        (SOLOTHURN, True),
        (SION, True),
        ((47.1410, 9.5209), True),  # Vaduz
        ((46.0037, 8.9511), True),  # Lugano
        ((48.8566, 2.3522), False),  # Paris
        ((32.87336, -117.22743), False),  # The default home of the tests
        ((-46.2, 7.4), False),
    ],
)
def test_covers_switzerland_and_liechtenstein(
    place: tuple[float, float], inside: bool
) -> None:
    assert covers(*place) is inside


def test_horizon_of_solothurn() -> None:
    """The Jura (Weissenstein) rises in the north, the Plateau lies south."""
    horizon = recorded_horizon("Solothurn")
    assert len(horizon) == 36
    assert horizon[0] == 9.4  # North
    assert horizon[18] == 2.0  # South
    assert max(horizon[33:] + horizon[:3]) > 8
    assert max(horizon[12:24]) < 2.5


def test_horizon_of_sion() -> None:
    """In the valley of the Rhône, open only down the valley (west-southwest)."""
    horizon = recorded_horizon("Sion")
    assert min(horizon) == horizon[24] == 0.0  # 240°
    assert max(horizon) == horizon[7] == 17.0  # 70°
    assert sum(1 for angle in horizon if angle >= 8) >= 30


def test_terrain_nearby_of_sion() -> None:
    """The slope north-east of the home, within 300 m, stands higher in
    the fine lines than in the long ones."""
    recording = horizon_recording("Sion")
    without = horizon_from_profiles(recording["profiles"])
    horizon = recorded_horizon("Sion")
    assert without[3] == 9.9
    assert horizon[3] == 10.6
    # Elsewhere the fine lines change nothing.
    assert without[12:36] == horizon[12:36]


def test_module_height() -> None:
    """Modules higher up see more of the sky over the terrain nearby."""
    low, usual, high = (recorded_horizon("Sion", h) for h in (0.0, 5.0, 20.0))
    assert low[3] == 11.9
    assert usual[3] == 10.6
    assert high[3] == 7.1
    assert all(a >= b >= c for a, b, c in zip(low, usual, high, strict=True))
    # The mountains far away barely change.
    assert abs(low[17] - high[17]) <= 0.3


def test_hull_gives_the_highest_terrain_at_any_height() -> None:
    """The stored hull holds the highest point for every module height."""
    import random

    generator = random.Random(4)
    heights = {
        generator.uniform(-25_000, 25_000): 400 + generator.uniform(-50, 300)
        for _ in range(300)
    }
    profile = flat_profile(heights)
    terrain = terrain_from_profiles([profile] + [flat_profile({})] * 17)
    drop = 0.87 / 12.742e6
    for module_height in (0.0, 1.0, 5.0, 30.0, 100.0, 500.0):
        for direction, sign in ((0, 1), (18, -1)):
            best = max(
                0.0,
                *(
                    math.degrees(
                        math.atan2(
                            h - offset**2 * drop - 400 - module_height,
                            abs(offset),
                        )
                    )
                    for offset, h in heights.items()
                    if offset * sign > 0 and abs(offset) >= NEAR_DISTANCE
                ),
            )
            assert terrain.horizon(module_height)[direction] == pytest.approx(
                best, abs=0.06
            )


def test_hill_and_earth_curvature() -> None:
    """A hill 100 m above the modules at 1 km rises 5.7°, at 20 km it hides."""
    near = flat_profile({1000.0: 505.0, -20_000.0: 505.0 + 20_000**2 * 0.87 / 12.742e6})
    profiles = [near] + [flat_profile({}) for _ in range(17)]
    horizon = horizon_from_profiles(profiles)
    assert horizon[0] == pytest.approx(math.degrees(math.atan(0.1)), abs=0.05)
    # The far hill is 100 m above the modules, but behind the curvature.
    assert horizon[18] == pytest.approx(math.degrees(math.atan(100 / 20_000)), abs=0.05)
    # Flat land falls away behind the curvature: no horizon below 0.
    assert horizon[1:18] == (0.0,) * 17


def test_terrain_close_to_the_home_is_left_out() -> None:
    """The plot of the home is no horizon; a hill 100 m away is."""
    profiles = [flat_profile({20.0: 450.0, -100.0: 415.0})] + [
        flat_profile({}) for _ in range(17)
    ]
    horizon = horizon_from_profiles(profiles)
    assert horizon[0] == 0.0
    # 15 m above the ground, 10 m above the modules.
    assert horizon[18] == pytest.approx(math.degrees(math.atan(0.1)), abs=0.05)


def test_ground_of_the_home_from_the_fine_lines() -> None:
    """The fine lines give the height of the home, with a point at it."""
    far = [flat_profile({1000.0: 505.0}, home=401.0)] + [
        flat_profile({}, home=401.0) for _ in range(17)
    ]
    near = [flat_profile({100.0: 415.0}, length=NEAR_LINE_DISTANCE) for _ in range(18)]
    horizon = horizon_from_profiles(far, near)
    # Seen from 400 + 5 m: the hill 1 km away and 10 m over the modules at
    # 100 m in every direction of the fine lines.
    assert horizon[0] == pytest.approx(math.degrees(math.atan(0.1)), abs=0.05)
    assert horizon[1] == pytest.approx(math.degrees(math.atan(0.1)), abs=0.05)
    assert horizon[18] == 0.0
    # Fine lines without the home: the ground of the long lines.
    broken = [
        [point for point in profile if point["dist"] != NEAR_LINE_DISTANCE]
        for profile in near
    ]
    # Seen from 401 + 5 m: the hill 1 km away is 99 m over the modules,
    # less 7 cm of curvature; rounded to tenths.
    assert horizon_from_profiles(far, broken)[0] == pytest.approx(
        math.degrees(math.atan(98.93 / 1000)), abs=0.06
    )


def test_points_without_height_are_left_out() -> None:
    """Outside the elevation model the service gives no height."""
    profile = flat_profile({1000.0: None, 2000.0: 610.0})
    profile[1]["alts"] = {"COMB": None, "DTM2": None, "DTM25": None}
    profile.append({"alts": None, "dist": HORIZON_DISTANCE + 3000})
    profiles = [profile] + [flat_profile({}) for _ in range(17)]
    horizon = horizon_from_profiles(profiles)
    assert horizon[0] == pytest.approx(math.degrees(math.atan(205 / 2000)), abs=0.1)


def test_other_models_stand_in_for_the_combined_one() -> None:
    profile = flat_profile({1000.0: 505.0})
    profile[-1]["alts"] = {"DTM25": 505.0}
    horizon = horizon_from_profiles([profile] + [flat_profile({})] * 17)
    assert horizon[0] > 5


@pytest.mark.parametrize(
    ("profiles", "message"),
    [
        ([], "0 profiles"),
        ([[{"alts": {"COMB": None}, "dist": HORIZON_DISTANCE}]] * 18, "no height"),
        ([[{"alts": {"COMB": 400.0}}]] * 18, "without distance"),
    ],
)
def test_unusable_profiles(profiles: list[Any], message: str) -> None:
    with pytest.raises(HorizonError, match=message):
        horizon_from_profiles(profiles)


# The sun behind the horizon.


def test_horizon_between_directions() -> None:
    horizon = tuple(float(i) for i in range(36))
    assert horizon_elevation(horizon, 0) == 0
    assert horizon_elevation(horizon, 15) == pytest.approx(1.5)
    assert horizon_elevation(horizon, 355) == pytest.approx(35 * 0.5)
    assert horizon_elevation(horizon, 360) == 0
    assert horizon_elevation(horizon, -5) == pytest.approx(17.5)


def test_sun_share() -> None:
    noon = datetime(2026, 12, 5, 11, 0, tzinfo=UTC)
    assert sun_share(noon, *SOLOTHURN, None) == 1.0
    assert sun_share(noon, *SOLOTHURN, (0.0,) * 36) == 1.0
    assert sun_share(noon, *SOLOTHURN, (90.0,) * 36) == 0.0
    # At night nothing to hide.
    night = datetime(2026, 12, 5, 1, 0, tzinfo=UTC)
    assert sun_share(night, *SOLOTHURN, (90.0,) * 36) == 1.0


def test_sun_rises_late_in_sion() -> None:
    """On 5 December the sun rises before 07:30 UTC behind the mountains.

    It stays behind them in the hour from 07:00, comes out at 08:20 and
    sets behind them before 15:30, while still above the sea horizon.
    """
    horizon = recorded_horizon("Sion")
    day = datetime(2026, 12, 5, 0, 0, tzinfo=UTC)
    elevation, _ = sun_position(day + timedelta(hours=7, minutes=30), *SION)
    assert 0 < elevation < 10
    shares = {
        hour: sun_share(day + timedelta(hours=hour), *SION, horizon)
        for hour in range(7, 16)
    }
    assert shares[7] == 0.0
    assert shares[8] == pytest.approx(4 / 6)
    assert all(shares[hour] == 1.0 for hour in range(9, 15))
    elevation, _ = sun_position(day + timedelta(hours=15, minutes=25), *SION)
    assert elevation > 0
    assert shares[15] == pytest.approx(1 / 4)


def test_hidden_sun_leaves_the_diffuse_light() -> None:
    """Behind the horizon only the even sky and the ground remain."""
    cos_tilt = math.cos(math.radians(30))
    sky_loss, ground_loss = diffuse_angular_losses(30)
    direct_normal = 300 / math.sin(math.radians(20))
    anisotropy = direct_normal / 1361
    hidden = plane_irradiance(400, 100, 20, 180, 30, 180, None, 0.0)
    assert hidden == pytest.approx(
        100 * (1 - anisotropy) * (1 + cos_tilt) / 2 * sky_loss
        + 400 * 0.2 * (1 - cos_tilt) / 2 * ground_loss
    )
    half = plane_irradiance(400, 100, 20, 180, 30, 180, None, 0.5)
    full = plane_irradiance(400, 100, 20, 180, 30, 180)
    assert half == pytest.approx((hidden + full) / 2)
    assert angular_loss(math.cos(math.radians(40))) > 0.99


def test_plane_forecast_with_the_horizon_of_sion() -> None:
    """The mountains take the first and last hours of the sun in winter."""
    day = datetime(2026, 12, 5, 0, 0, tzinfo=UTC)
    radiation = {
        day + timedelta(hours=h): Radiation(150.0, 50.0, None) for h in range(7, 16)
    }
    horizon = recorded_horizon("Sion")
    free = plane_forecast(SOUTH, radiation, *SION)
    hidden = plane_forecast(SOUTH, radiation, *SION, horizon=horizon)
    hour = {h: day + timedelta(hours=h) for h in range(7, 16)}
    assert hidden[hour[7]] < 0.5 * free[hour[7]]
    assert hidden[hour[8]] < free[hour[8]]
    assert hidden[hour[11]] == free[hour[11]]
    # At 15:30 the sun stands below 3°: all light counts as diffuse anyway.
    assert hidden[hour[15]] == free[hour[15]]


def test_expected_energy_with_the_horizon() -> None:
    """The plant factor compares the production with the sun the home sees."""
    morning = datetime(2026, 12, 5, 8, 0, tzinfo=UTC)
    horizon = (90.0,) * 36
    free = expected_energy([SOUTH], 200.0, morning, *SION)
    hidden = expected_energy([SOUTH], 200.0, morning, *SION, horizon)
    assert hidden < free
    assert Plant((SOUTH,), *SION, horizon=horizon).horizon == horizon


# Download and store.


async def _set_home(hass: HomeAssistant, place: tuple[float, float]) -> None:
    hass.config.latitude, hass.config.longitude = place


async def test_horizon_is_downloaded_once_and_stored(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    hass_storage: dict[str, Any],
) -> None:
    await _set_home(hass, SOLOTHURN)
    cache = async_get_horizon_cache(hass)
    assert await cache.stored() is None
    terrain = await cache.get()
    assert terrain == recorded_terrain("Solothurn")
    calls = profile_calls(meteoswiss_api)
    assert len(calls) == DOWNLOAD_CALLS
    assert [f"nb_points={PROFILE_POINTS}" in c.request.url for c in calls] == [
        True
    ] * 18 + [False] * 18
    assert all(f"nb_points={NEAR_PROFILE_POINTS}" in c.request.url for c in calls[18:])
    assert await cache.get() == terrain
    assert len(profile_calls(meteoswiss_api)) == DOWNLOAD_CALLS
    stored = hass_storage[f"{DOMAIN}.horizon"]["data"]
    assert Terrain.from_list(stored["terrain"]) == terrain
    # The hulls are small: some hundred points in all.
    assert sum(len(hull) for hull in stored["terrain"]) < 400


async def test_stored_horizon_is_used_after_a_restart(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    hass_storage: dict[str, Any],
) -> None:
    await _set_home(hass, SION)
    terrain = recorded_terrain("Sion")
    hass_storage[f"{DOMAIN}.horizon"] = {
        "version": 1,
        "key": f"{DOMAIN}.horizon",
        "data": {
            "latitude": SION[0],
            "longitude": SION[1],
            "terrain": terrain.as_list(),
        },
    }
    assert await async_get_horizon_cache(hass).get() == terrain
    assert profile_calls(meteoswiss_api) == []


async def test_horizon_of_an_older_version_is_downloaded_again(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    hass_storage: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """1.7.0b14 and earlier stored only the angles seen from 5 m."""
    await _set_home(hass, SION)
    hass_storage[f"{DOMAIN}.horizon"] = {
        "version": 1,
        "key": f"{DOMAIN}.horizon",
        "data": {"latitude": SION[0], "longitude": SION[1], "angles": [1.0] * 36},
    }
    cache = async_get_horizon_cache(hass)
    assert await cache.stored() is None
    assert await cache.get() == recorded_terrain("Sion")
    assert len(profile_calls(meteoswiss_api)) == DOWNLOAD_CALLS
    # No warning: nothing is wrong.
    assert "Ignoring" not in caplog.text
    assert "terrain" in hass_storage[f"{DOMAIN}.horizon"]["data"]


async def test_a_move_downloads_the_horizon_again(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    hass_storage: dict[str, Any],
) -> None:
    terrain = Terrain((((NEAR_DISTANCE, 10.0),),) * 36)
    hass_storage[f"{DOMAIN}.horizon"] = {
        "version": 1,
        "key": f"{DOMAIN}.horizon",
        "data": {
            "latitude": SION[0],
            "longitude": SION[1],
            "terrain": terrain.as_list(),
        },
    }
    # 90 m away is the same place; 110 m away another.
    await _set_home(hass, (SION[0] + 90 / 111_195, SION[1]))
    cache = async_get_horizon_cache(hass)
    assert await cache.stored() == terrain
    await _set_home(hass, (SION[0] + 110 / 111_195, SION[1]))
    assert await cache.stored() is None
    # Not recorded there: the service answers 404 in the tests.
    with pytest.raises(Exception, match="404"):
        await cache.get()
    await _set_home(hass, SOLOTHURN)
    assert await cache.get() == recorded_terrain("Solothurn")


@pytest.mark.parametrize(
    "data",
    [
        {"latitude": 47.0, "terrain": [[]] * 36},
        {"latitude": "x", "longitude": 7.0, "terrain": [[]] * 36},
        {"latitude": 47.0, "longitude": 7.0, "terrain": [[]] * 35},
        {"latitude": 47.0, "longitude": 7.0, "terrain": None},
        {"latitude": 47.0, "longitude": 7.0, "terrain": [[[1.0]]] * 36},
        {"latitude": 47.0, "longitude": 7.0, "terrain": [[["a", 1.0]]] * 36},
    ],
)
async def test_broken_stored_horizon_is_ignored(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
    data: dict[str, Any],
) -> None:
    await _set_home(hass, (47.0, 7.0))
    hass_storage[f"{DOMAIN}.horizon"] = {
        "version": 1,
        "key": f"{DOMAIN}.horizon",
        "data": data,
    }
    assert await async_get_horizon_cache(hass).stored() is None
    assert "Ignoring the stored terrain horizon" in caplog.text


async def test_answer_that_is_no_profile(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    await _set_home(hass, SOLOTHURN)
    meteoswiss_api.replace(
        PROFILE_RE, body=b'{"error": "too many points"}', content_type="text/json"
    )
    with pytest.raises(HorizonError, match="not a list"):
        await async_get_horizon_cache(hass).get()


# The solar forecast with the horizon.


def _energy(entry: Any) -> float:
    return sum(entry.runtime_data.solar.data.total_energy().values())


@pytest.mark.freeze_time(SOLAR_NOW)
async def test_solar_forecast_downloads_the_horizon(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The forecast comes at once; the horizon follows in the background."""
    await _set_home(hass, SOLOTHURN)
    entry = await setup_solar_entry(hass)
    solar = entry.runtime_data.solar
    assert solar.terrain_horizon
    assert solar.horizon == recorded_horizon("Solothurn")
    assert len(profile_calls(meteoswiss_api)) == DOWNLOAD_CALLS
    assert _energy(entry) > 0
    # The plant factor compares the production with the same horizon.
    solar.production_sensor = "sensor.pv_energy"
    assert solar.plant is not None
    assert solar.plant.horizon == solar.horizon
    # The position of the home is not logged above debug level.
    for record in caplog.records:
        if record.levelno > logging.DEBUG:
            assert "47.2088" not in record.getMessage()
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["solar"]["terrain_horizon"] == {
        "setting": True,
        "module_height": 5.0,
        "loaded": True,
    }


@pytest.mark.freeze_time(SOLAR_NOW)
async def test_horizon_lowers_the_forecast_in_sion(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    """Same forecast point and plane: the forecast of Sion with and without."""
    await _set_home(hass, SION)
    entry = await setup_solar_entry(hass)
    with_horizon = _energy(entry)
    solar = entry.runtime_data.solar
    assert solar.horizon == recorded_horizon("Sion")
    solar.horizon = None
    solar._compute_energy(solar.data, datetime.fromisoformat(SOLAR_NOW))
    assert with_horizon < _energy(entry)


@pytest.mark.freeze_time(SOLAR_NOW)
@pytest.mark.parametrize(
    ("setting", "height"),
    [
        (20.0, 20.0),
        (0, 0.0),
        # Not set through the flow, which checks it: the default.
        (100.5, DEFAULT_MODULE_HEIGHT),
        ("roof", DEFAULT_MODULE_HEIGHT),
        (None, DEFAULT_MODULE_HEIGHT),
    ],
)
async def test_horizon_seen_from_the_module_height(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    setting: object,
    height: float,
) -> None:
    """One download for every height: the stored terrain gives the horizon."""
    await _set_home(hass, SION)
    subentry = solar_subentry_data()
    subentry["data"] = {**subentry["data"], CONF_MODULE_HEIGHT: setting}
    entry = await setup_solar_entry(hass, subentries=[subentry, plane_subentry_data()])
    solar = entry.runtime_data.solar
    assert solar.module_height == height
    assert solar.horizon == recorded_horizon("Sion", height)
    assert len(profile_calls(meteoswiss_api)) == DOWNLOAD_CALLS
    # After a restart from the store, with another height: no download.
    await hass.config_entries.async_unload(entry.entry_id)
    subentry_id = next(iter(entry.subentries))
    hass.config_entries.async_update_subentry(
        entry,
        entry.subentries[subentry_id],
        data={**entry.subentries[subentry_id].data, CONF_MODULE_HEIGHT: 12.0},
    )
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.solar.horizon == recorded_horizon("Sion", 12.0)
    assert len(profile_calls(meteoswiss_api)) == DOWNLOAD_CALLS


@pytest.mark.freeze_time(SOLAR_NOW)
async def test_horizon_switched_off(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    await _set_home(hass, SOLOTHURN)
    subentry = solar_subentry_data()
    subentry["data"] = {**subentry["data"], CONF_TERRAIN_HORIZON: False}
    entry = await setup_solar_entry(hass, subentries=[subentry, plane_subentry_data()])
    assert not entry.runtime_data.solar.terrain_horizon
    assert entry.runtime_data.solar.horizon is None
    assert profile_calls(meteoswiss_api) == []


@pytest.mark.freeze_time(SOLAR_NOW)
async def test_no_horizon_outside_switzerland(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    """The default home of the tests is in California."""
    entry = await setup_solar_entry(hass)
    assert entry.runtime_data.solar.horizon is None
    assert profile_calls(meteoswiss_api) == []


@pytest.mark.freeze_time(SOLAR_NOW)
async def test_horizon_without_planes_and_without_solar_device(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    """Planes alone also get the horizon, on by default."""
    await _set_home(hass, SOLOTHURN)
    entry = await setup_solar_entry(hass, subentries=[plane_subentry_data()])
    assert entry.runtime_data.solar.horizon == recorded_horizon("Solothurn")


@pytest.mark.freeze_time(SOLAR_NOW)
async def test_failed_horizon_is_tried_again_later(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Without the horizon the forecast goes on; a warning, then quiet retries."""
    await _set_home(hass, SOLOTHURN)
    meteoswiss_api.replace(PROFILE_RE, status=500, body=b"error")
    entry = await setup_solar_entry(hass)
    solar = entry.runtime_data.solar
    assert solar.horizon is None
    assert solar.data is not None
    without = _energy(entry)
    assert caplog.text.count("Cannot download the terrain horizon") == 1
    assert len(profile_calls(meteoswiss_api)) == 1

    # Not before six hours.
    freezer.tick(timedelta(hours=5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert len(profile_calls(meteoswiss_api)) == 1

    # Again failing: only a debug message.
    freezer.tick(timedelta(hours=1, minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert len(profile_calls(meteoswiss_api)) == 2
    assert caplog.text.count("Cannot download the terrain horizon") == 2
    warnings = [
        r
        for r in caplog.records
        if "terrain horizon" in r.getMessage() and r.levelno >= logging.WARNING
    ]
    assert len(warnings) == 1

    # The service is back: the forecast is computed again with it.
    meteoswiss_api.restore(PROFILE_RE)
    freezer.tick(timedelta(hours=6, minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert solar.horizon == recorded_horizon("Solothurn")
    assert len(profile_calls(meteoswiss_api)) == 2 + DOWNLOAD_CALLS
    # The hours of the sun behind the Jura and the Alps.
    assert _energy(entry) < without


@pytest.mark.freeze_time(SOLAR_NOW)
async def test_entries_share_one_download(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    await _set_home(hass, SOLOTHURN)
    await setup_solar_entry(hass)
    second = await setup_solar_entry(hass, unique_id="second")
    assert second.runtime_data.solar.horizon == recorded_horizon("Solothurn")
    assert len(profile_calls(meteoswiss_api)) == DOWNLOAD_CALLS
