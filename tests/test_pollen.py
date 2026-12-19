"""Pollen of a station of the pollen network, a subentry of an entry."""

from __future__ import annotations

import datetime
from typing import Any

import aiohttp
import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    SOURCE_USER,
    ConfigSubentryData,
)
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.meteoswiss.const import (
    CONF_POLLEN_STATION,
    DOMAIN,
    SUBENTRY_POLLEN,
)
from custom_components.meteoswiss.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.meteoswiss.pollen_coordinator import (
    POLLEN_MAX_AGE,
    POLLEN_UPDATE_INTERVAL,
)

from .conftest import (
    LOCATIONS,
    POLLEN_BASE,
    POLLEN_RE,
    POLLEN_RECORDED_AT,
    POLLEN_STATIONS_URL,
    SOLOTHURN_ENTRY_DATA,
    MeteoSwissAPI,
    fixture_bytes,
)
from .test_solar_config_flow import assert_subentry_errors_translated, options_of

UTC = datetime.timezone.utc
BERN_URL = f"{POLLEN_BASE}/pbe/ogd-pollen_pbe_h_now.csv"
PLANTS = ("hazel", "alder", "birch", "ash", "beech", "oak", "grasses")
HEADER = (
    b"station_abbr;reference_timestamp;"
    b"kabetuh0;khpoach0;kaalnuh0;kacoryh0;kafaguh0;kafraxh0;kaquerh0\r\n"
)


def pollen_subentry_data(
    station: str = "PBE", title: str = "Pollen Bern"
) -> ConfigSubentryData:
    return ConfigSubentryData(
        subentry_type=SUBENTRY_POLLEN,
        title=title,
        data={CONF_POLLEN_STATION: station},
        unique_id=None,
    )


async def setup_pollen_entry(
    hass: HomeAssistant,
    subentries: list[ConfigSubentryData] | None = None,
) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=SOLOTHURN_ENTRY_DATA,
        title="Solothurn / Grenchen / Riedholz",
        subentries_data=[pollen_subentry_data()] if subentries is None else subentries,
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def pollen_device(
    hass: HomeAssistant, entry: MockConfigEntry, station: str
) -> dr.DeviceEntry | None:
    """Return the device of a pollen station of an entry, on any version."""
    identifier = (DOMAIN, f"{entry.entry_id}_pollen_{station}")
    return next(
        (
            device
            for device in dr.async_entries_for_config_entry(
                dr.async_get(hass), entry.entry_id
            )
            if identifier in device.identifiers
        ),
        None,
    )


def pollen_calls(api: MeteoSwissAPI) -> list[str]:
    return [
        call.request.url
        for call in api.calls
        if call.request.url.startswith(POLLEN_BASE)
    ]


def serve_autumn_day(api: MeteoSwissAPI) -> None:
    """Answer with the hours of Bern of 2026-10-02 up to 08:00 UTC."""
    api.replace(
        POLLEN_RE,
        body=fixture_bytes("pollen_pbe_h_recent_20261002.csv"),
        content_type="binary/octet-stream",
    )


@pytest.fixture(autouse=True)
def _home(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(POLLEN_RECORDED_AT)
    _, latitude, longitude, _, _ = LOCATIONS["Solothurn"]
    hass.config.latitude, hass.config.longitude = latitude, longitude


async def _advance(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, delta: datetime.timedelta
) -> None:
    freezer.tick(delta)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


# The flow.


async def _start(hass: HomeAssistant, entry_id: str) -> dict[str, Any]:
    return await hass.config_entries.subentries.async_init(
        (entry_id, SUBENTRY_POLLEN), context={"source": SOURCE_USER}
    )


def suggested(result: dict[str, Any]) -> dict[str, Any]:
    return {
        str(key): (key.description or {}).get("suggested_value")
        for key in result["data_schema"].schema
    }


async def test_add_pollen_station(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    entry = await setup_pollen_entry(hass, subentries=[])
    # Entries without pollen station download nothing of the pollen.
    assert pollen_calls(meteoswiss_api) == []
    result = await _start(hass, entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    options = options_of(result, CONF_POLLEN_STATION)
    assert len(options) == 15
    # The closest to the home first, with its distance.
    assert options[0] == {"value": "PBE", "label": "Bern (BE), 30 km"}
    distances = [int(o["label"].rsplit(", ", 1)[1][:-3]) for o in options]
    assert distances == sorted(distances)
    assert suggested(result) == {"name": "Pollen Bern", CONF_POLLEN_STATION: "PBE"}

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"name": " Pollen ", CONF_POLLEN_STATION: "PBE"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done(wait_background_tasks=True)
    (subentry,) = entry.subentries.values()
    assert subentry.title == "Pollen"
    assert dict(subentry.data) == {CONF_POLLEN_STATION: "PBE"}
    # The entry reloads with the device of the station and its sensors.
    state = hass.states.get("sensor.pollen_birch")
    assert state is not None
    assert state.state == "0.0"
    assert state.attributes["unit_of_measurement"] == "p/m³"
    assert state.attributes["state_class"] == "measurement"
    assert pollen_calls(meteoswiss_api) == [POLLEN_STATIONS_URL, BERN_URL]


async def test_only_one_pollen_station(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    entry = await setup_pollen_entry(hass)
    result = await _start(hass, entry.entry_id)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        ({"body": aiohttp.ClientError("down")}, "cannot_connect"),
        ({"status": 503, "body": b"busy"}, "cannot_connect"),
        ({"body": TimeoutError()}, "cannot_connect"),
        ({"body": b"code;name\nPBE;Bern\n"}, "invalid_data"),
        ({"body": HEADER}, "invalid_data"),
    ],
)
async def test_station_list_unavailable(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    answer: dict[str, Any],
    reason: str,
) -> None:
    entry = await setup_pollen_entry(hass, subentries=[])
    if answer.get("body") is HEADER:
        # A list without stations, in the right format.
        answer = {
            "body": fixture_bytes("pollen_stations.csv").split(b"\r\n", 1)[0] + b"\r\n"
        }
    meteoswiss_api.replace(POLLEN_STATIONS_URL, **answer)
    result = await _start(hass, entry.entry_id)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == reason


@pytest.mark.parametrize(
    ("user_input", "errors"),
    [
        ({"name": "  ", CONF_POLLEN_STATION: "PBE"}, {"name": "empty_name"}),
        (
            {"name": "Pollen", CONF_POLLEN_STATION: "XXX"},
            {CONF_POLLEN_STATION: "unknown_station"},
        ),
    ],
)
async def test_invalid_input(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    user_input: dict[str, Any],
    errors: dict[str, str],
) -> None:
    entry = await setup_pollen_entry(hass, subentries=[])
    result = await _start(hass, entry.entry_id)
    # The selector of the frontend only offers the stations of the list.
    flow = hass.config_entries.subentries._progress[result["flow_id"]]
    result = await flow.async_step_user(user_input)
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == errors
    assert_subentry_errors_translated(SUBENTRY_POLLEN, dict(result))
    # The form keeps what was entered.
    assert suggested(dict(result)) == user_input


async def test_change_the_station(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    entry = await setup_pollen_entry(hass)
    (subentry,) = entry.subentries.values()
    assert pollen_device(hass, entry, "PBE")
    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_POLLEN),
        context={"source": SOURCE_RECONFIGURE, "subentry_id": subentry.subentry_id},
    )
    assert result["step_id"] == "reconfigure"
    assert suggested(result) == {"name": "Pollen Bern", CONF_POLLEN_STATION: "PBE"}
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"name": "Pollen Zürich", CONF_POLLEN_STATION: "PZH"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done(wait_background_tasks=True)
    assert dict(entry.subentries[subentry.subentry_id].data) == {
        CONF_POLLEN_STATION: "PZH"
    }
    # The device of Bern is gone with its sensors; the sensors keep their IDs.
    assert not pollen_device(hass, entry, "PBE")
    device = pollen_device(hass, entry, "PZH")
    assert device is not None
    assert device.name == "Pollen Zürich"
    assert device.serial_number == "PZH"
    entity = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"sensor.{entry.entry_id}-pollen-birch"
    )
    assert entity is not None
    assert er.async_get(hass).async_get(entity).device_id == device.id  # type: ignore[union-attr]


async def test_remove_the_pollen_station(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    entry = await setup_pollen_entry(hass)
    (subentry,) = entry.subentries.values()
    hass.config_entries.async_remove_subentry(entry, subentry.subentry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert not pollen_device(hass, entry, "PBE")
    assert hass.states.get("sensor.pollen_bern_birch") is None
    # The weather stays.
    assert hass.states.get("weather.solothurn") is not None


# The sensors.


async def test_sensors(hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI) -> None:
    entry = await setup_pollen_entry(hass)
    registry = er.async_get(hass)
    for plant in PLANTS:
        entity_id = registry.async_get_entity_id(
            "sensor", DOMAIN, f"sensor.{entry.entry_id}-pollen-{plant}"
        )
        assert entity_id == f"sensor.pollen_bern_{plant}"
        entity = registry.async_get(entity_id)
        assert entity is not None
        # Beech and oak rarely cause allergies.
        assert entity.disabled == (plant in ("beech", "oak"))
        assert entity.config_subentry_id is not None
    state = hass.states.get("sensor.pollen_bern_grasses")
    assert state is not None
    assert state.state == "0.0"
    assert state.attributes["friendly_name"] == "Pollen Bern Grasses"
    device = pollen_device(hass, entry, "PBE")
    assert device is not None
    assert device.model == "Pollen station"


async def test_grass_pollen(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
) -> None:
    freezer.move_to("2026-10-02T08:40:00+00:00")
    serve_autumn_day(meteoswiss_api)
    await setup_pollen_entry(hass)
    assert hass.states.get("sensor.pollen_bern_grasses").state == "3.0"  # type: ignore[union-attr]
    # The hour of 08:00 is too old after 11:00.
    await _advance(hass, freezer, datetime.timedelta(hours=2, minutes=15))
    assert hass.states.get("sensor.pollen_bern_grasses").state == "3.0"  # type: ignore[union-attr]
    await _advance(hass, freezer, datetime.timedelta(minutes=15))
    assert (
        hass.states.get("sensor.pollen_bern_grasses").state  # type: ignore[union-attr]
        == STATE_UNAVAILABLE
    )


@pytest.mark.parametrize(
    "error",
    [
        aiohttp.ClientError("down"),
        TimeoutError(),
        # A format the library does not know.
        b"station_abbr;time\r\nPBE;19.12.2026 10:00\r\n",
    ],
)
async def test_failed_update_keeps_the_last_hour(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
    error: Exception | bytes,
) -> None:
    await setup_pollen_entry(hass)
    state = hass.states.get("sensor.pollen_bern_birch")
    assert state is not None
    assert state.state == "0.0"
    meteoswiss_api.replace(POLLEN_RE, body=error)
    # The hour of 10:00 UTC is shown until 13:00 UTC.
    await _advance(hass, freezer, POLLEN_UPDATE_INTERVAL)
    assert hass.states.get("sensor.pollen_bern_birch").state == "0.0"  # type: ignore[union-attr]
    while datetime.datetime.now(UTC) < datetime.datetime(2026, 12, 19, 13, tzinfo=UTC):
        await _advance(hass, freezer, POLLEN_UPDATE_INTERVAL)
    assert (
        hass.states.get("sensor.pollen_bern_birch").state  # type: ignore[union-attr]
        == STATE_UNAVAILABLE
    )
    # Recovery.
    meteoswiss_api.replace(
        POLLEN_RE,
        body=fixture_bytes("pollen_pbe_h_now.csv").replace(b"10:00", b"13:00"),
        content_type="binary/octet-stream",
    )
    await _advance(hass, freezer, POLLEN_UPDATE_INTERVAL)
    assert hass.states.get("sensor.pollen_bern_birch").state == "0.0"  # type: ignore[union-attr]


async def test_first_update_fails(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    """The weather is set up; the pollen are unavailable."""
    meteoswiss_api.replace(POLLEN_RE, status=500, body=b"error")
    entry = await setup_pollen_entry(hass)
    assert entry.state.name == "LOADED"
    assert (
        hass.states.get("sensor.pollen_bern_birch").state  # type: ignore[union-attr]
        == STATE_UNAVAILABLE
    )
    assert hass.states.get("weather.solothurn") is not None


async def test_new_utc_day_without_hours(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Just after midnight UTC the file has no hour yet: keep the last one."""
    freezer.move_to("2026-12-19T23:50:00+00:00")
    meteoswiss_api.replace(
        POLLEN_RE,
        body=HEADER + b"PBE;19.12.2026 23:00;0;4;0;0;0;0;0\r\n",
        content_type="binary/octet-stream",
    )
    await setup_pollen_entry(hass)
    assert hass.states.get("sensor.pollen_bern_grasses").state == "4.0"  # type: ignore[union-attr]
    meteoswiss_api.replace(POLLEN_RE, body=HEADER, content_type="binary/octet-stream")
    await _advance(hass, freezer, POLLEN_UPDATE_INTERVAL)
    assert hass.states.get("sensor.pollen_bern_grasses").state == "4.0"  # type: ignore[union-attr]
    # Hours without values are not shown either.
    meteoswiss_api.replace(
        POLLEN_RE,
        body=HEADER + b"PBE;20.12.2026 01:00;;;;;;;\r\n",
        content_type="binary/octet-stream",
    )
    await _advance(hass, freezer, POLLEN_UPDATE_INTERVAL)
    assert hass.states.get("sensor.pollen_bern_grasses").state == "4.0"  # type: ignore[union-attr]
    # Until the hour of 23:00 is too old.
    while (
        datetime.datetime.now(UTC)
        <= datetime.datetime(2026, 12, 19, 23, tzinfo=UTC) + POLLEN_MAX_AGE
    ):
        await _advance(hass, freezer, POLLEN_UPDATE_INTERVAL)
    assert (
        hass.states.get("sensor.pollen_bern_grasses").state  # type: ignore[union-attr]
        == STATE_UNAVAILABLE
    )


async def test_missing_value(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    meteoswiss_api.replace(
        POLLEN_RE,
        body=HEADER + b"PBE;19.12.2026 10:00;1;-;;;;;\r\n",
        content_type="binary/octet-stream",
    )
    await setup_pollen_entry(hass)
    assert hass.states.get("sensor.pollen_bern_birch").state == "1.0"  # type: ignore[union-attr]
    assert hass.states.get("sensor.pollen_bern_grasses").state == "unknown"  # type: ignore[union-attr]


async def test_entries_share_the_download(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI
) -> None:
    await setup_pollen_entry(hass)
    second = MockConfigEntry(
        domain=DOMAIN,
        data={**SOLOTHURN_ENTRY_DATA, "station": "", "precipitation_station": ""},
        title="Solothurn",
        subentries_data=[pollen_subentry_data(title="Pollen 2")],
    )
    second.add_to_hass(hass)
    await hass.config_entries.async_setup(second.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get("sensor.pollen_2_birch") is not None
    assert pollen_calls(meteoswiss_api) == [BERN_URL]


async def test_unload_and_reload(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    freezer: FrozenDateTimeFactory,
) -> None:
    entry = await setup_pollen_entry(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    calls = len(pollen_calls(meteoswiss_api))
    # No updates of an unloaded entry.
    await _advance(hass, freezer, 2 * POLLEN_UPDATE_INTERVAL)
    assert len(pollen_calls(meteoswiss_api)) == calls
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get("sensor.pollen_bern_birch").state == "0.0"  # type: ignore[union-attr]


async def test_diagnostics(hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI) -> None:
    entry = await setup_pollen_entry(hass)
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["pollen"] == {
        "station": "PBE",
        "last_update_success": True,
        "last_exception": None,
        "data": {
            "station": "PBE",
            "time": "2026-12-19T10:00:00+00:00",
            "values": dict.fromkeys(PLANTS, 0.0),
        },
    }
    assert {
        "subentry_type": SUBENTRY_POLLEN,
        "data": {CONF_POLLEN_STATION: "PBE"},
    } in diagnostics["subentries"]
