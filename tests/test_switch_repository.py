"""Switch from the upstream repository: delete the entry, add it again.

The Marketplace neither uninstalls an integration that is still set up
nor installs a second repository with the same domain, so users of
Rudd-O/homeassistant-meteoswiss delete their entries before they
install this fork (README, "Upgrade notes").  Unique IDs hold the ID of
the config entry, but entity IDs come from the names of the entry: with
the same postal code, stations and names the new entry gets the entity
IDs of the deleted one, and the recorder continues their history.
"""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

import pytest
from homeassistant.components.recorder import history
from homeassistant.components.recorder.util import session_scope
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.meteoswiss.const import DOMAIN

from .conftest import FIXTURES, RECORDED_AT, SOLOTHURN_ENTRY_DATA, MeteoSwissAPI
from .helpers import load_recorded_registries

TITLE = "Solothurn / Grenchen / Riedholz"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(
    recorder_mock: Any, enable_custom_integrations: None
) -> None:
    """Start the recorder before Home Assistant, as these tests need it."""


async def _add_entry(hass: HomeAssistant, entry_id: str) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN, data=SOLOTHURN_ENTRY_DATA, title=TITLE, entry_id=entry_id
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)
    return entry


def _history(hass: HomeAssistant, entity_ids: list[str]) -> dict[str, list[Any]]:
    start = dt_util.parse_datetime(RECORDED_AT)
    assert start is not None
    with session_scope(hass=hass, read_only=True) as session:
        return history.get_significant_states_with_session(
            hass,
            session,
            start - timedelta(minutes=1),
            None,
            entity_ids,
            significant_changes_only=False,
        )


@pytest.mark.parametrize("load_registries", [False])
@pytest.mark.parametrize("language", ["en", "de"])
async def test_entry_added_again_keeps_entity_ids_and_history(
    hass: HomeAssistant,
    meteoswiss_api: MeteoSwissAPI,
    hass_storage: dict[str, Any],
    freezer: Any,
    language: str,
) -> None:
    """An installation of the released version, deleted and added again."""
    freezer.move_to(RECORDED_AT)
    hass.config.language = language
    recorded = json.loads((FIXTURES / "release_metric.json").read_text())
    hass_storage["core.entity_registry"] = recorded["entity_registry"]
    await load_recorded_registries(hass)
    registry = er.async_get(hass)
    released = sorted(e.entity_id for e in registry.entities.values())

    old = await _add_entry(hass, "01KTESTENTRY")
    freezer.tick(timedelta(minutes=30))
    await hass.config_entries.async_remove(old.entry_id)
    await hass.async_block_till_done()
    assert not registry.entities
    freezer.tick(timedelta(minutes=5))
    new = await _add_entry(hass, "01KNEWENTRY")

    entities = {
        e.entity_id: e
        for e in er.async_entries_for_config_entry(registry, new.entry_id)
    }
    assert set(released) <= set(entities)
    # Recorded before the deletion and after the new entry: one history.
    states = _history(hass, released)
    for entity_id in released:
        if entities[entity_id].disabled_by is not None:
            # New entries disable what a precipitation station does not
            # measure; the README says to enable them again.
            assert entity_id.startswith("sensor.riedholz_"), entity_id
            continue
        times = [s.last_updated for s in states[entity_id]]
        assert min(times) <= old.created_at + timedelta(minutes=1), entity_id
        assert max(times) >= new.created_at, entity_id


async def test_renamed_entity_id_keeps_its_history_when_renamed_again(
    hass: HomeAssistant, meteoswiss_api: MeteoSwissAPI, freezer: Any
) -> None:
    """An entity ID the user chose comes back by renaming the new entity."""
    freezer.move_to(RECORDED_AT)
    registry = er.async_get(hass)
    old = await _add_entry(hass, "01KOLDENTRY")
    registry.async_update_entity(
        "sensor.grenchen_temperature", new_entity_id="sensor.garden"
    )
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)
    freezer.tick(timedelta(minutes=30))
    await hass.config_entries.async_remove(old.entry_id)
    await hass.async_block_till_done()
    freezer.tick(timedelta(minutes=5))
    await _add_entry(hass, "01KNEWENTRY")
    # The new entity starts with the ID made from its name.
    assert registry.async_get("sensor.garden") is None
    registry.async_update_entity(
        "sensor.grenchen_temperature", new_entity_id="sensor.garden"
    )
    await hass.async_block_till_done()
    freezer.tick(timedelta(minutes=5))
    hass.states.async_set("sensor.garden", "1.5")
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)

    states = _history(hass, ["sensor.garden"])["sensor.garden"]
    assert states[0].state == "-0.2"  # recorded before the deletion
    assert states[-1].state == "1.5"  # recorded after the rename
