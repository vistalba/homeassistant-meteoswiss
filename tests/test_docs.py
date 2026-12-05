"""The README documents the defaults and limits the code uses."""

from __future__ import annotations

import re
from pathlib import Path

from hamsclientfork.client import REQUEST_TIMEOUT

from custom_components.meteoswiss import (
    const,
    coordinator,
    downloads,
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
    ratio = _row("Performance ratio")
    assert f"| {const.DEFAULT_PERFORMANCE_RATIO:g} |" in ratio
    assert (
        f"{const.MIN_PERFORMANCE_RATIO:g} to {const.MAX_PERFORMANCE_RATIO:g}" in ratio
    )
    assert f"at most {const.MAX_PV_PLANES}" in _row("PV planes of an entry")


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
    assert f"| {solar_coordinator.HISTORY.days} days |" in _row(
        "Past hours of the solar forecast kept"
    )
    assert downloads.POINTS_TTL.days == 1
    assert "for one day" in _row("Forecast point list kept")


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
