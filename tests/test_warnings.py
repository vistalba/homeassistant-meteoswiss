"""Warnings of MeteoSwiss for the postal code of an entry."""

from __future__ import annotations

import datetime
from typing import Any

import aiohttp
import pytest
from freezegun.api import FrozenDateTimeFactory
from hamsclientfork.client import WarningDetail
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.meteoswiss.weather_warnings import (
    detail_language,
    most_severe,
    type_key,
    warnings_of,
)

from .conftest import (
    FORECAST_RE,
    LOCATIONS,
    PLZ_DETAIL_RE,
    RECORDED_AT,
    MeteoSwissAPI,
    fixture_bytes,
)
from .helpers import setup_entry

# Forecast and detailed forecast of 6900 (Lugano) recorded on 2026-12-19
# at 11:07 UTC, in English and German: a snow warning from 17:00 UTC and an
# avalanche warning, both of level 2.
WARNINGS_RECORDED_AT = "2026-12-19T11:08:00+00:00"
UTC = datetime.timezone.utc

LUGANO = {
    "postcode": 6900,
    "forecast_name": "Lugano",
    "update_interval": 5,
}


def detail(warn_type: int, level: int, text: str | None = "text") -> WarningDetail:
    return WarningDetail(
        warnType=warn_type,
        warnLevel=level,
        validFrom=datetime.datetime(2026, 12, 19, 17, tzinfo=UTC),
        validTo=None,
        outlook=False,
        text=text,
        links=[{"text": "More", "url": "https://example.org"}],
    )


# Pure functions.


@pytest.mark.parametrize(
    ("language", "asked"),
    [
        ("de", "de"),
        ("de-CH", "de"),
        ("fr", "fr"),
        ("it", "it"),
        ("rm", "de"),
        ("en-GB", "en"),
        ("nb", "en"),
        ("", "en"),
        (None, "en"),
    ],
)
def test_language_of_the_texts(language: str | None, asked: str) -> None:
    assert detail_language(language) == asked


def test_types() -> None:
    assert type_key(0) == "wind"
    assert type_key(8) == "avalanches"
    assert type_key(6) == "unknown"  # Not identified yet.
    assert type_key(99) == "unknown"


def test_warnings_take_the_details_of_the_same_type_and_level() -> None:
    overview = [{"warnType": 8, "warnLevel": 2}, {"warnType": 3, "warnLevel": 3}]
    shown = warnings_of(overview, [detail(3, 3, "snow"), detail(8, 2, None)])  # type: ignore[arg-type]
    assert [(w["type"], w["level"], w["text"]) for w in shown] == [
        ("avalanches", 2, None),
        ("snow", 3, "snow"),
    ]
    assert shown[1]["valid_from"] == "2026-12-19T17:00:00+00:00"
    assert shown[1]["valid_to"] is None
    assert shown[1]["outlook"] is False
    assert shown[1]["links"] == [{"text": "More", "url": "https://example.org"}]
    assert most_severe(shown) == shown[1]


def test_warnings_without_matching_details() -> None:
    """Details of another time, or none: the overview counts alone."""
    overview = [{"warnType": 2, "warnLevel": 3}, {"warnType": 2, "warnLevel": 3}]
    for details in (None, [], [detail(2, 2)], [detail(2, 3)]):
        shown = warnings_of(overview, details)  # type: ignore[arg-type]
        assert [w["level"] for w in shown] == [3, 3]
        assert shown[1] == {
            "type": "rain",
            "type_code": 2,
            "level": 3,
            "valid_from": None,
            "valid_to": None,
            "outlook": None,
            "text": None,
            "links": [],
        }


def test_most_severe_is_the_first_of_the_highest_level() -> None:
    shown = warnings_of(
        [  # type: ignore[list-item]
            {"warnType": 3, "warnLevel": 2},
            {"warnType": 8, "warnLevel": 2},
            {"warnType": 0, "warnLevel": 1},
        ],
        None,
    )
    assert most_severe(shown) == shown[0]
    assert most_severe([]) is None


# The sensors.


@pytest.fixture
def warnings_api(meteoswiss_api: MeteoSwissAPI) -> MeteoSwissAPI:
    meteoswiss_api.replace(
        FORECAST_RE,
        body=fixture_bytes("forecast_6900_warnings.json"),
        content_type="application/json",
    )
    meteoswiss_api.replace(
        PLZ_DETAIL_RE,
        body=fixture_bytes("plzdetail_6900_warnings.json"),
        content_type="application/json",
    )
    return meteoswiss_api


async def _advance(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, minutes: int
) -> None:
    for _ in range(minutes // 5):
        freezer.tick(datetime.timedelta(minutes=5))
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)


def detail_calls(api: MeteoSwissAPI) -> list[Any]:
    return [c for c in api.calls if PLZ_DETAIL_RE.match(c.request.url)]


async def test_warning_sensors(
    hass: HomeAssistant,
    warnings_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
) -> None:
    freezer.move_to(WARNINGS_RECORDED_AT)
    await setup_entry(hass, LUGANO, title="Lugano")
    level = hass.states.get("sensor.lugano_warning_level")
    warning = hass.states.get("sensor.lugano_warning")
    assert level is not None and warning is not None
    assert level.state == "2"
    # Of equal levels, the first MeteoSwiss lists.
    assert warning.state == "snow"
    assert warning.attributes["options"][0] == "none"
    snow, avalanches = level.attributes["warnings"]
    assert warning.attributes["warnings"] == level.attributes["warnings"]
    assert snow["type"] == "snow"
    assert snow["type_code"] == 3
    assert snow["level"] == 2
    assert snow["valid_from"] == "2026-12-19T17:00:00+00:00"
    assert snow["outlook"] is False
    assert snow["text"].startswith("- Warning valid above 1400 m a.s.l.")
    assert snow["links"][0]["url"].startswith("https://www.natural-hazards.ch/")
    assert avalanches["type"] == "avalanches"
    assert avalanches["text"] is None
    assert avalanches["links"][0]["url"] == "https://www.slf.ch/qr/wr"
    (call,) = detail_calls(warnings_api)
    assert call.headers["Accept-Language"] == "en"

    # The detailed forecast is kept for 30 minutes.
    await _advance(hass, freezer, 25)
    assert len(detail_calls(warnings_api)) == 1
    await _advance(hass, freezer, 10)
    assert len(detail_calls(warnings_api)) == 2


async def test_warning_texts_in_the_language_of_home_assistant(
    hass: HomeAssistant,
    warnings_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
) -> None:
    freezer.move_to(WARNINGS_RECORDED_AT)
    hass.config.language = "de"
    warnings_api.replace(
        PLZ_DETAIL_RE,
        body=fixture_bytes("plzdetail_6900_warnings_de.json"),
        content_type="application/json",
    )
    await setup_entry(hass, LUGANO, title="Lugano")
    (call,) = detail_calls(warnings_api)
    assert call.headers["Accept-Language"] == "de"
    state = hass.states.get("sensor.lugano_warning_level")
    assert state is not None
    assert state.attributes["warnings"][0]["text"].startswith(
        "- Warnung gilt oberhalb von 1400 m ü.M."
    )


async def test_no_warnings_download_no_details(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(RECORDED_AT)
    await setup_entry(hass)
    level = hass.states.get("sensor.solothurn_warning_level")
    warning = hass.states.get("sensor.solothurn_warning")
    assert level is not None and warning is not None
    assert (level.state, warning.state) == ("0", "none")
    assert level.attributes["warnings"] == []
    assert detail_calls(meteoswiss_api) == []


@pytest.mark.parametrize(
    "failure",
    [
        {"status": 503},
        {"body": b"<html>no</html>", "content_type": "text/html"},
        {"body": aiohttp.ClientConnectionError("down")},
    ],
)
async def test_warnings_without_the_detailed_forecast(
    hass: HomeAssistant,
    warnings_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
    failure: dict[str, Any],
) -> None:
    """The level and the type are known without the details."""
    freezer.move_to(WARNINGS_RECORDED_AT)
    warnings_api.replace(PLZ_DETAIL_RE, **failure)
    await setup_entry(hass, LUGANO, title="Lugano")
    level = hass.states.get("sensor.lugano_warning_level")
    warning = hass.states.get("sensor.lugano_warning")
    assert level is not None and warning is not None
    assert (level.state, warning.state) == ("2", "snow")
    assert [w["text"] for w in level.attributes["warnings"]] == [None, None]


async def test_warning_of_an_older_recording_without_details(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI, freezer: FrozenDateTimeFactory
) -> None:
    """3988 (recorded 2026-12-03) has an avalanche warning, no detailed forecast."""
    freezer.move_to(RECORDED_AT)
    postcode, _, _, station, rain = LOCATIONS["Ulrichen"]
    await setup_entry(
        hass,
        {"postcode": postcode, "forecast_name": "Ulrichen", "update_interval": 5},
        title="Ulrichen",
    )
    warning = hass.states.get("sensor.ulrichen_warning")
    assert warning is not None
    assert warning.state == "avalanches"


async def test_warnings_follow_the_forecast(
    hass: HomeAssistant,
    warnings_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Kept with the forecast while it fails; unknown once it is dropped."""
    freezer.move_to(WARNINGS_RECORDED_AT)
    await setup_entry(hass, LUGANO, title="Lugano")
    warnings_api.replace(FORECAST_RE, status=500)
    await _advance(hass, freezer, 5)
    state = hass.states.get("sensor.lugano_warning_level")
    assert state is not None
    assert state.state == "2"
    assert len(state.attributes["warnings"]) == 2
    # After three hours the forecast is no longer shown, nor its warnings.
    await _advance(hass, freezer, 180)
    state = hass.states.get("sensor.lugano_warning_level")
    assert state is not None
    assert state.state == "unavailable"

    # The warnings end: the next forecast has none.
    warnings_api.replace(
        FORECAST_RE,
        body=fixture_bytes("forecast_4500.json").replace(
            b'"plz":450000', b'"plz":690000'
        ),
        content_type="application/json",
    )
    await _advance(hass, freezer, 5)
    state = hass.states.get("sensor.lugano_warning")
    assert state is not None
    assert state.state == "none"
