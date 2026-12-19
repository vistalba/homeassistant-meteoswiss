"""Sensors of the pollen measured at a station of the pollen network."""

from __future__ import annotations

from hamsclientfork.pollen import POLLEN_PARAMETERS
from homeassistant.components.sensor import (
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import CONCENTRATION_PARTS_PER_CUBIC_METER
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import MeteoSwissConfigEntry
from .entity import pollen_device
from .pollen_coordinator import PollenCoordinator

# Shown by default: the plants that cause most of the allergies in
# Switzerland.  Beech and oak pollen rarely cause any.
DISABLED_BY_DEFAULT = {"beech", "oak"}

POLLEN_DESCRIPTIONS = tuple(
    SensorEntityDescription(
        key=plant,
        translation_key=f"pollen_{plant}",
        native_unit_of_measurement=CONCENTRATION_PARTS_PER_CUBIC_METER,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        entity_registry_enabled_default=plant not in DISABLED_BY_DEFAULT,
    )
    for plant in POLLEN_PARAMETERS
)


def async_add_pollen_entities(
    entry: MeteoSwissConfigEntry,
    pollen: PollenCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors of the pollen station of an entry."""
    async_add_entities(
        (
            PollenSensor(entry.entry_id, pollen, description)
            for description in POLLEN_DESCRIPTIONS
        ),
        config_subentry_id=pollen.subentry_id,
    )


class PollenSensor(CoordinatorEntity[PollenCoordinator], SensorEntity):
    """The pollen of a plant in the latest hour, per m³ of air."""

    _attr_has_entity_name = True

    def __init__(
        self,
        entry_id: str,
        coordinator: PollenCoordinator,
        description: SensorEntityDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"sensor.{entry_id}-pollen-{description.key}"
        self._attr_device_info = pollen_device(
            entry_id, coordinator.station, coordinator.name_of_device
        )

    @property
    def suggested_object_id(self) -> str | None:
        """Keep entity IDs in English in any language, like the others."""
        return self.entity_description.key

    @property
    def available(self) -> bool:
        """Unavailable without pollen of the last POLLEN_MAX_AGE."""
        return super().available and self.coordinator.is_recent()

    @property
    def native_value(self) -> float | None:
        if (data := self.coordinator.data) is None:
            return None
        return data["values"].get(self.entity_description.key)
