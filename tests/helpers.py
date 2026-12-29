"""Helpers shared by the tests."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import category_registry as cr
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import floor_registry as fr
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers import label_registry as lr
from pytest_homeassistant.common import MockConfigEntry

from custom_components.meteoswiss.const import DOMAIN

from .conftest import SOLOTHURN_ENTRY_DATA

TRANSLATIONS = (
    Path(__file__).parent.parent / "custom_components" / DOMAIN / "translations"
)


def assert_errors_translated(result: dict[str, Any]) -> None:
    """Every error a form shows must be a field of the form with a translation."""
    english = json.loads((TRANSLATIONS / "en.json").read_text())
    fields = {str(field) for field in result["data_schema"].schema}
    for field, error in (result.get("errors") or {}).items():
        assert field in fields | {"base"}, f"error for unknown field {field}"
        assert error in english["config"]["error"], f"untranslated error {error}"


async def setup_entry(
    hass: HomeAssistant,
    data: dict[str, Any] | None = None,
    **kwargs: Any,
) -> MockConfigEntry:
    """Add a config entry (default: Solothurn with GRE and WHF) and set it up."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=SOLOTHURN_ENTRY_DATA if data is None else data,
        title=kwargs.pop("title", "Solothurn / Grenchen / Riedholz"),
        **kwargs,
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


STATION_FIELDS = ("station", "precipitation_station")


def station_options(result: dict[str, Any], key: str) -> list[str]:
    """Return the labels of a station list of a form, in their order."""
    for field, validator in result["data_schema"].schema.items():
        if field == key:
            return list(validator.container)
    raise KeyError(key)


def with_station_labels(
    result: dict[str, Any], user_input: dict[str, Any]
) -> dict[str, Any]:
    """Replace "Name (CODE)" by the label the form shows for that station.

    The closest stations carry their distance in their label.
    """
    replaced = dict(user_input)
    for key in STATION_FIELDS:
        match = re.search(r"\(([A-Z0-9]+)\)$", str(replaced.get(key) or ""))
        if match:
            (replaced[key],) = [
                label
                for label in station_options(result, key)
                if f"({match.group(1)})" in label
            ]
    return replaced


async def load_recorded_registries(hass: HomeAssistant) -> None:
    """Load the registries from the test storage, as Home Assistant starts.

    The ``hass`` fixture of pytest-homeassistant starts with empty
    registries that do not read the storage, and Home Assistant 2026.12
    refuses to load one a second time; tests of a recorded installation
    start without registries and load them here.
    """
    # As the fixture does: set up while not running, so the cleanup of the
    # device registry waits for the start and is cancelled at the stop.
    state = hass.state
    hass.set_state(CoreState.not_running)
    dr.async_setup(hass)
    for registry in (ar, cr, dr, er, fr, ir, lr):
        await registry.async_load(hass)
    hass.set_state(state)
