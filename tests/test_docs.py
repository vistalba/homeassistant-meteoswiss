"""The README documents the defaults and limits the code uses."""

from __future__ import annotations

import re
from pathlib import Path

from hamsclientfork.client import REQUEST_TIMEOUT

from custom_components.meteoswiss import (
    calibration,
    const,
    coordinator,
    correction,
    downloads,
    horizon,
    pollen_coordinator,
    solar,
    solar_coordinator,
)

README = (Path(__file__).parent.parent / "README.md").read_text()


def _row(setting: str) -> str:
    match = re.search(rf"^\| {re.escape(setting)} \|.*$", README, re.M)
    assert match, setting
    return match.group(0)


def test_settings_of_an_entry() -> None:
    interval = _row("Update interval")
    assert f"| {const.DEFAULT_UPDATE_INTERVAL} minutes |" in interval
    assert f"at least {const.MIN_UPDATE_INTERVAL} minutes" in interval
    max_age = _row("Maximum age of measurements")
    assert f"| {const.DEFAULT_MAX_AGE} minutes |" in max_age
    assert f"{const.MIN_MAX_AGE} to {const.MAX_MAX_AGE} minutes" in max_age


def test_fixed_values() -> None:
    timeouts = _row("Time a download may take")
    assert f"{REQUEST_TIMEOUT} seconds per request" in timeouts
    assert f"{coordinator.UPDATE_TIMEOUT} seconds per update" in timeouts
    hours = coordinator.FORECAST_KEEP.total_seconds() / 3600
    assert f"up to {hours:g} hours" in _row("Forecast shown while it cannot be updated")
    seconds = downloads.DATA_TTL.total_seconds()
    assert f"for {seconds:g} seconds" in _row(
        "Measurement files shared between entries"
    )
    minutes = downloads.PLZ_DETAIL_TTL.total_seconds() / 60
    assert f"for {minutes:g} minutes" in _row(
        "Detailed forecast (hourly conditions) kept"
    )
    assert downloads.STATIONS_TTL.days == 1
    assert "for one day" in _row("Station list kept")
    assert coordinator.MAX_CONTINUOUS_ERROR_TIME.total_seconds() == 3600
    assert "| 1 hour |" in _row(
        "Station without data, or postal code without forecast, before a repair issue"
    )


def test_settings_of_the_solar_forecast() -> None:
    assert f"one of the {const.POINT_CHOICES} closest points within " in _row(
        "Forecast point"
    )
    assert f"within {const.POINT_CHOICES_RADIUS_KM:g} km" in _row("Forecast point")
    assert f"{const.MIN_PEAK_POWER:g} to {const.MAX_PEAK_POWER:g} kWp" in _row(
        "Peak power"
    )
    tilt = _row("Tilt")
    assert f"| {const.DEFAULT_TILT}° |" in tilt
    assert f"{const.MIN_TILT}° (flat) to {const.MAX_TILT}° (vertical)" in tilt
    azimuth = _row("Azimuth")
    assert f"| {const.DEFAULT_AZIMUTH}° (south) |" in azimuth
    assert f"{const.MIN_AZIMUTH}° to {const.MAX_AZIMUTH}°" in azimuth
    snow = _row("Snow gone at")
    assert f"| {const.DEFAULT_SNOW_CLEAR_POWER} % |" in snow
    assert f"{const.MIN_SNOW_CLEAR_POWER} to {const.MAX_SNOW_CLEAR_POWER} %" in snow
    assert f"({const.DEFAULT_SNOW_CLEAR_POWER} % by\ndefault)" in README
    days = _row("Days in the energy dashboard")
    assert f"| {const.DEFAULT_DASHBOARD_DAYS} |" in days
    assert f"{const.MIN_DASHBOARD_DAYS} to {const.MAX_DASHBOARD_DAYS} days" in days
    assert (
        f"({const.DEFAULT_DASHBOARD_DAYS} by default, up to {const.MAX_DASHBOARD_DAYS})"
        in README
    )
    assert f"| {const.DEFAULT_DASHBOARD_FORECAST_TIME} |" in _row(
        "Dashboard forecast taken at"
    )
    assert const.DEFAULT_DASHBOARD_FORECAST_DAY == const.DASHBOARD_DAY_BEFORE
    assert "| the day before |" in _row("Dashboard forecast taken on")
    assert const.DEFAULT_TERRAIN_HORIZON is True
    assert "| on |" in _row("Terrain horizon")
    height = _row("Height of the modules above the ground")
    assert f"| {const.DEFAULT_MODULE_HEIGHT:g} m |" in height
    assert f"{const.MIN_MODULE_HEIGHT:g} to {const.MAX_MODULE_HEIGHT:g} m" in height
    assert f"({const.DEFAULT_MODULE_HEIGHT:g} m unless\nyou set it)" in README
    ratio = _row("Performance ratio")
    assert f"| {const.DEFAULT_PERFORMANCE_RATIO:g} |" in ratio
    assert (
        f"{const.MIN_PERFORMANCE_RATIO:g} to {const.MAX_PERFORMANCE_RATIO:g}" in ratio
    )
    assert f"at most {const.MAX_PV_PLANES}" in _row("PV planes of an entry")


def test_fixed_values_of_the_pollen() -> None:
    minutes = pollen_coordinator.POLLEN_UPDATE_INTERVAL.total_seconds() / 60
    assert f"| every {minutes:g} minutes |" in _row("Pollen checked")
    minutes = downloads.POLLEN_TTL.total_seconds() / 60
    assert f"| for {minutes:g} minutes |" in _row("Pollen shared between entries")
    hours = pollen_coordinator.POLLEN_MAX_AGE.total_seconds() / 3600
    assert f"| until their hour is {hours:g} hours old |" in _row("Pollen shown")
    assert "for one day" in _row("Pollen station list kept")
    assert "three hours old" in README


def test_fixed_values_of_the_solar_forecast() -> None:
    check = _row("Solar forecast checked for a new run")
    minutes = solar_coordinator.CHECK_INTERVAL.total_seconds() / 60
    assert f"every {minutes:g} minutes" in check
    delay = solar_coordinator.PUBLICATION_DELAY.total_seconds() / 60
    assert f"from {delay:g} minutes after the hour" in check
    assert f"{solar_coordinator.SOLAR_UPDATE_TIMEOUT} seconds per update" in _row(
        "Time the downloads of the solar forecast may take"
    )
    hours = solar_coordinator.FORECAST_MAX_AGE.total_seconds() / 3600
    assert f"until its run is {hours:g} hours old" in _row("Solar forecast shown")
    assert "| from the start of the local day |" in _row(
        "Past hours of the solar forecast kept"
    )
    assert downloads.POINTS_TTL.days == 1
    assert "for one day" in _row("Forecast point list kept")
    terrain = _row("Terrain horizon of the home").split("|")[2]
    assert f"{solar.HORIZON_DIRECTIONS} directions" in terrain
    assert (
        f"from {horizon.NEAR_DISTANCE:g} m to {horizon.HORIZON_DISTANCE / 1000:g} km"
        in terrain
    )
    spacing = 2 * horizon.NEAR_LINE_DISTANCE / (horizon.NEAR_PROFILE_POINTS - 1)
    assert (
        f"within {horizon.NEAR_LINE_DISTANCE:g} m a point every {spacing:g} m"
        in terrain
    )
    assert f"more than {horizon.MOVED_DISTANCE:g} m" in terrain
    retry = solar_coordinator.HORIZON_RETRY.total_seconds() / 3600
    assert f"tried again after {retry:g} hours" in terrain
    assert f"tried again after {retry:g} hours" in README.split("### Fixed")[0]


def test_yaml_keys() -> None:
    from custom_components.meteoswiss import CONFIG_SCHEMA

    keys = {str(key) for key in CONFIG_SCHEMA.schema[const.DOMAIN].schema}
    for key in keys:
        assert f"`{key}`" in README, key


def test_marketplace_link_opens_this_repository() -> None:
    import json

    manifest = json.loads(
        (
            Path(__file__).parent.parent / "custom_components/meteoswiss/manifest.json"
        ).read_text()
    )
    owner, repository = manifest["documentation"].split("github.com/")[1].split("/")
    link = (
        "https://my.home-assistant.io/redirect/marketplace_repository/"
        f"?owner={owner}&repository={repository}&category=integration"
    )
    assert link in README
    assert f"`{owner}/{repository}`" in README


def test_values_of_the_forecast_correction() -> None:
    assert correction.KEEP_DAYS // 365 == 10
    assert "| 10 years |" in _row("Records of the forecast correction kept")
    assert f"from {correction.RECORD_HOURS} hours before the day" in _row(
        "Forecasts of a day recorded"
    )
    assert f"| {correction.RUNS_KEEP_DAYS} days, then their medians" in _row(
        "Single forecasts of a day kept"
    )
    assert f"After {correction.RUNS_KEEP_DAYS} days only" in README
    assert f"until {correction.MORNING_UNTIL}:00 of the day" in _row("Lead *Morning*")
    assert f"the day itself, until {correction.MORNING_UNTIL}:00" in README
    evening = _row("Forecast of the evening before recorded hour by hour")
    assert f"from {correction.EVENING_HOURS[0]}:00 until midnight" in evening
    assert correction.EVENING_HOURS[1] == 24
    morning = _row("Forecast of the morning recorded hour by hour")
    assert f"from {correction.MORNING_HOURS[0]:02}:00 until " in morning
    assert f"until {correction.MORNING_HOURS[1]:02}:00" in morning
    fog = _row("Fog in the forecast")
    assert f"low cloud cover from {correction.FOG_LOW_CLOUD * 100:g} %" in fog
    assert f"fog symbols from {correction.FOG_SYMBOL_SHARE * 100:g} %" in fog
    weighting = _row("Weighting of recorded days")
    assert f"{correction.SEASON_SIGMA_DAYS:g} days standard deviation" in weighting
    assert f"half every {correction.AGE_HALF_LIFE_YEARS:g} years" in weighting
    plant = _row("Plant factor")
    assert f"the last {calibration.COMPARISON_DAYS} days" in plant
    assert f"from {calibration.MIN_EXPECTED / 1000:g} kWh expected" in plant
    assert f"No factor below {calibration.MIN_EXPECTED / 1000:g} kWh" in README
    snow = _row("Snow on the modules")
    assert f"{correction.SNOW_MIN_PRECIPITATION:g} mm of precipitation" in snow
    assert f"at {correction.SNOW_MAX_TEMPERATURE:g} °C or less" in snow
    assert f"{correction.SNOW_MIN_HOURS} hours of snow symbols" in snow
    share = f"{calibration.SNOW_CLEAR_SHARE * 100:g} %"
    assert f"until {share} of the usual plant factor" in snow
    assert f"least {share} of its usual one" in README
    assert "an hour of *Snow gone at* of the peak power" in snow
    assert f"at most {calibration.SNOW_MAX_DAYS} days after the snow" in snow
    assert f"{calibration.SNOW_MAX_DAYS} days after\nthe last snow" in README
    assert f"of the\nlast {calibration.COMPARISON_DAYS} days, or 1" in README
    factor = _row("Correction factor")
    assert f"n / (n + {correction.SHRINK_DAYS:g})" in factor
    assert f"{correction.MIN_FACTOR:g} to {correction.MAX_FACTOR:g}" in factor
    classes = README.split("| Class | When |")[1].split("\n\n")[0]
    assert f"below {correction.OVERCAST_BELOW * 100:g} % of a clear sky" in classes
    assert f"at least {correction.SUNNY_FROM * 100:g} % of a clear sky" in classes
    assert f"less than {correction.MIN_FORECAST / 1000:g} kWh/m²" in README
    default = _row("Correction by the weather situation (beta)")
    assert f"| *{correction.DEFAULT_CORRECTION.capitalize()}* |" in default
    for name, quantile in correction.QUANTILES.items():
        label = name.capitalize()
        if name == correction.DEFAULT_CORRECTION:
            label += " (default)"
        assert f"| {quantile * 100:g} %" in _row(label)


def test_changelog_names_the_installed_library() -> None:
    """The library the manifest installs is the one the changelog requires."""
    from hamsclientfork import __version__

    changelog = (Path(__file__).parent.parent / "CHANGELOG.md").read_text()
    newest = changelog.split("\n## ")[1]
    assert f"Requires hamsclientfork {__version__}," in newest


def test_links_open_the_repository_of_the_release() -> None:
    """Users get help where they got the integration from."""
    import json
    import os

    manifest = json.loads(
        (
            Path(__file__).parent.parent / "custom_components/meteoswiss/manifest.json"
        ).read_text()
    )
    documentation = manifest["documentation"]
    assert manifest["issue_tracker"] == f"{documentation}/issues"
    assert f"[this repository]({documentation}/issues)" in README
    # In GitHub Actions: the repository that builds is the one released.
    if repository := os.environ.get("GITHUB_REPOSITORY"):
        assert documentation == f"https://github.com/{repository}"


def test_version_is_the_newest_release_of_the_changelog() -> None:
    """The manifest's version names the newest release of the changelog."""
    import json

    manifest = json.loads(
        (
            Path(__file__).parent.parent / "custom_components/meteoswiss/manifest.json"
        ).read_text()
    )
    changelog = (Path(__file__).parent.parent / "CHANGELOG.md").read_text()
    releases = [
        line[3:].split()[0]
        for line in changelog.splitlines()
        if line.startswith("## ") and line != "## Unreleased"
    ]
    assert releases[0] == manifest["version"]


def test_upgrade_notes_name_the_version_and_repository() -> None:
    """Users of the upstream repository learn how to get this version."""
    import json

    manifest = json.loads(
        (
            Path(__file__).parent.parent / "custom_components/meteoswiss/manifest.json"
        ).read_text()
    )
    repository = manifest["documentation"].split("github.com/")[1]
    notes = README.split("## Upgrade notes")[1].split("\n## ")[0]
    assert f"Version {manifest['version']} is released" in notes
    assert f"`{repository}`" in notes


def test_tests_use_the_test_package_of_home_assistant() -> None:
    """Install the test package Home Assistant releases with each version.

    pytest-homeassistant replaced pytest-homeassistant-custom-component in
    Home Assistant 2026.11; both supply the same fixtures and must not be
    installed together.  It no longer brings pytest-cov, which CI needs,
    and Home Assistant has to alias httpx before the respx plugin loads.
    """
    root = Path(__file__).parent.parent
    requirements = (root / "requirements_test.txt").read_text().split()
    assert "pytest-homeassistant" in requirements
    assert "pytest-cov" in requirements
    assert "pytest-homeassistant-custom-component" not in requirements
    assert '"-p no:respx"' in (root / "pyproject.toml").read_text()
    for name in ("AGENTS.md", "CONTRIBUTING.md"):
        text = (root / name).read_text()
        assert "pytest-homeassistant" in text, name
    old = "pytest_homeassistant" + "_custom_component"
    for path in (root / "tests").glob("*.py"):
        assert old not in path.read_text(), path
