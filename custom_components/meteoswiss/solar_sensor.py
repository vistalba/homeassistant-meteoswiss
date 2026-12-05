"""Sensors of the solar forecast and of the PV planes.

The radiation sensors show the forecast of the hour in progress and list
the hours ahead in the attribute ``forecast``; the PV sensors show the
expected energy of today, tomorrow, the rest of today and of single hours.
Forecasts are not measurements: the sensors have no state class, so Home
Assistant does not keep long-term statistics of them.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.sensor import (
    DOMAIN as SENSOR_DOMAIN,
)
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    EntityCategory,
    UnitOfEnergy,
    UnitOfIrradiance,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.typing import StateType
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .entity import pv_plane_device, solar_device
from .solar_coordinator import (
    SolarData,
    SolarForecastCoordinator,
    hours_between,
    pv_subentries,
    solar_subentry,
)

ATTR_FORECAST = "forecast"
IRRADIATION = "kWh/m²"


def _hour_start(now: datetime) -> datetime:
    return now.replace(minute=0, second=0, microsecond=0)


def _local_day(now: datetime, days: int) -> tuple[datetime, datetime]:
    """Return the UTC start and end of a local day: 0 today, 1 tomorrow."""
    start = dt_util.start_of_local_day(dt_util.as_local(now).date()) + timedelta(
        days=days
    )
    # Midnight of the next day in local time, whatever its length (DST).
    end = dt_util.start_of_local_day((start + timedelta(days=1, hours=2)).date())
    return dt_util.as_utc(start), dt_util.as_utc(end)


type Values = Callable[[SolarData, str | None], dict[datetime, float]]


def _radiation(attribute: str) -> Values:
    def values(data: SolarData, _: str | None) -> dict[datetime, float]:
        return {
            start: value
            for start, hour in data.radiation.items()
            if (value := getattr(hour, attribute)) is not None
        }

    return values


def _energy(data: SolarData, subentry_id: str | None) -> dict[datetime, float]:
    if subentry_id is None:
        return data.total_energy()
    return data.energy.get(subentry_id, {})


@dataclass(frozen=True, kw_only=True)
class SolarSensorEntityDescription(SensorEntityDescription):
    """Describes a sensor of the solar forecast."""

    # English name; entity IDs are made of it in any language.
    object_id_name: str
    values: Values
    value: Callable[[dict[datetime, float], datetime], float | None]
    # Whether the attribute "forecast" lists the hours ahead.
    has_forecast: bool = False


def _hour(offset: int) -> Callable[[dict[datetime, float], datetime], float | None]:
    def value(series: dict[datetime, float], now: datetime) -> float | None:
        value = series.get(_hour_start(now) + timedelta(hours=offset))
        return None if value is None else round(value, 1)

    return value


def _day(
    days: int, scale: float, from_now: bool = False
) -> Callable[[dict[datetime, float], datetime], float | None]:
    def value(series: dict[datetime, float], now: datetime) -> float | None:
        start, end = _local_day(now, days)
        if from_now:
            start = max(start, _hour_start(now))
        if not series or max(series) < start:
            return None  # The forecast does not reach the day.
        return round(hours_between(series, start, end) * scale, 3)

    return value


RADIATION_SENSORS: tuple[SolarSensorEntityDescription, ...] = (
    SolarSensorEntityDescription(
        key="global_radiation",
        translation_key="global_radiation",
        object_id_name="global radiation",
        native_unit_of_measurement=UnitOfIrradiance.WATTS_PER_SQUARE_METER,
        device_class=SensorDeviceClass.IRRADIANCE,
        state_class=SensorStateClass.MEASUREMENT,
        values=_radiation("global_radiation"),
        value=_hour(0),
        has_forecast=True,
    ),
    SolarSensorEntityDescription(
        key="diffuse_radiation",
        translation_key="diffuse_radiation",
        object_id_name="diffuse radiation",
        native_unit_of_measurement=UnitOfIrradiance.WATTS_PER_SQUARE_METER,
        device_class=SensorDeviceClass.IRRADIANCE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_registry_enabled_default=False,
        values=_radiation("diffuse_radiation"),
        value=_hour(0),
    ),
    SolarSensorEntityDescription(
        key="sunshine_duration",
        translation_key="sunshine_duration",
        object_id_name="sunshine duration",
        native_unit_of_measurement=UnitOfTime.MINUTES,
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.MEASUREMENT,
        entity_registry_enabled_default=False,
        values=_radiation("sunshine"),
        value=_hour(0),
    ),
    SolarSensorEntityDescription(
        key="irradiation_today",
        translation_key="irradiation_today",
        object_id_name="irradiation today",
        native_unit_of_measurement=IRRADIATION,
        suggested_display_precision=2,
        values=_radiation("global_radiation"),
        value=_day(0, 1 / 1000),
    ),
    SolarSensorEntityDescription(
        key="irradiation_tomorrow",
        translation_key="irradiation_tomorrow",
        object_id_name="irradiation tomorrow",
        native_unit_of_measurement=IRRADIATION,
        suggested_display_precision=2,
        values=_radiation("global_radiation"),
        value=_day(1, 1 / 1000),
    ),
)

ENERGY_SENSORS: tuple[SolarSensorEntityDescription, ...] = (
    SolarSensorEntityDescription(
        key="energy_today",
        translation_key="energy_today",
        object_id_name="energy production today",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        suggested_display_precision=2,
        values=_energy,
        value=_day(0, 1 / 1000),
    ),
    SolarSensorEntityDescription(
        key="energy_tomorrow",
        translation_key="energy_tomorrow",
        object_id_name="energy production tomorrow",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        suggested_display_precision=2,
        values=_energy,
        value=_day(1, 1 / 1000),
    ),
    SolarSensorEntityDescription(
        key="energy_remaining_today",
        translation_key="energy_remaining_today",
        object_id_name="energy production remaining today",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        suggested_display_precision=2,
        values=_energy,
        value=_day(0, 1 / 1000, from_now=True),
    ),
    SolarSensorEntityDescription(
        key="energy_current_hour",
        translation_key="energy_current_hour",
        object_id_name="energy production this hour",
        native_unit_of_measurement=UnitOfEnergy.WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        suggested_display_precision=0,
        values=_energy,
        value=_hour(0),
        has_forecast=True,
    ),
    SolarSensorEntityDescription(
        key="energy_next_hour",
        translation_key="energy_next_hour",
        object_id_name="energy production next hour",
        native_unit_of_measurement=UnitOfEnergy.WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        suggested_display_precision=0,
        values=_energy,
        value=_hour(1),
    ),
)

RUN_SENSOR = SensorEntityDescription(
    key="forecast_run",
    translation_key="forecast_run",
    device_class=SensorDeviceClass.TIMESTAMP,
    entity_category=EntityCategory.DIAGNOSTIC,
)


def async_add_solar_entities(
    hass: HomeAssistant,
    entry: ConfigEntry,
    solar: SolarForecastCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors of the solar subentry and of each PV plane."""
    entry_id = entry.entry_id
    if (subentry := solar_subentry(entry)) is not None:
        device = solar_device(entry_id, subentry.title)
        entities: list[SensorEntity] = [
            SolarSensor(solar, device, description, f"{entry_id}-solar")
            for description in RADIATION_SENSORS
        ]
        entities.append(SolarRunSensor(solar, device, f"{entry_id}-solar"))
        if solar.planes:
            # The planes together, as the energy dashboard shows them.
            entities.extend(
                SolarSensor(solar, device, description, f"{entry_id}-solar")
                for description in ENERGY_SENSORS
            )
        else:
            # The last plane was removed: so are the sums of the planes.
            registry = er.async_get(hass)
            for description in ENERGY_SENSORS:
                if entity_id := registry.async_get_entity_id(
                    SENSOR_DOMAIN, DOMAIN, f"{entry_id}-solar-{description.key}"
                ):
                    registry.async_remove(entity_id)
        async_add_entities(entities, config_subentry_id=subentry.subentry_id)
    for plane in pv_subentries(entry):
        device = pv_plane_device(entry_id, plane.subentry_id, plane.title)
        async_add_entities(
            [
                SolarSensor(
                    solar,
                    device,
                    description,
                    f"{entry_id}-pv-{plane.subentry_id}",
                    plane.subentry_id,
                )
                for description in ENERGY_SENSORS
            ],
            config_subentry_id=plane.subentry_id,
        )


class _SolarEntity(CoordinatorEntity[SolarForecastCoordinator], SensorEntity):
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: SolarForecastCoordinator,
        device: DeviceInfo,
        description: SensorEntityDescription,
        unique_prefix: str,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_device_info = device
        self._attr_unique_id = f"{unique_prefix}-{description.key}"

    @property
    def available(self) -> bool:
        """Return True while a recent enough forecast is known."""
        data = self.coordinator.data
        return data is not None and data.is_current(dt_util.utcnow())


class SolarSensor(_SolarEntity):
    """A value of the radiation or PV forecast."""

    entity_description: SolarSensorEntityDescription
    # The forecast of nine days would grow the database every hour.
    _unrecorded_attributes = frozenset({ATTR_FORECAST})

    def __init__(
        self,
        coordinator: SolarForecastCoordinator,
        device: DeviceInfo,
        description: SolarSensorEntityDescription,
        unique_prefix: str,
        subentry_id: str | None = None,
    ) -> None:
        super().__init__(coordinator, device, description, unique_prefix)
        self._subentry_id = subentry_id

    @property
    def suggested_object_id(self) -> str | None:
        """Keep entity IDs in English in any language."""
        return self.entity_description.object_id_name

    def _series(self) -> dict[datetime, float]:
        return self.entity_description.values(self.coordinator.data, self._subentry_id)

    @property
    def native_value(self) -> StateType:
        if self.coordinator.data is None:
            return None
        return self.entity_description.value(self._series(), dt_util.utcnow())

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if not self.entity_description.has_forecast or self.coordinator.data is None:
            return None
        start = _hour_start(dt_util.utcnow())
        data = self.coordinator.data
        if self.entity_description.values is _energy:
            return {
                ATTR_FORECAST: [
                    {"datetime": hour.isoformat(), "energy": round(value)}
                    for hour, value in self._series().items()
                    if hour >= start
                ]
            }
        return {
            ATTR_FORECAST: [
                {
                    "datetime": hour.isoformat(),
                    "global_radiation": values.global_radiation,
                    "diffuse_radiation": values.diffuse_radiation,
                    "sunshine_duration": values.sunshine,
                }
                for hour, values in data.radiation.items()
                if hour >= start
            ]
        }


class SolarRunSensor(_SolarEntity):
    """When MeteoSwiss computed the forecast shown, and for which point."""

    def __init__(
        self,
        coordinator: SolarForecastCoordinator,
        device: DeviceInfo,
        unique_prefix: str,
    ) -> None:
        super().__init__(coordinator, device, RUN_SENSOR, unique_prefix)

    @property
    def suggested_object_id(self) -> str | None:
        return "forecast run"

    @property
    def available(self) -> bool:
        """Also shown when outdated: it tells since when."""
        return self.coordinator.data is not None

    @property
    def native_value(self) -> datetime | None:
        return self.coordinator.data.run if self.coordinator.data else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        data = self.coordinator.data
        if data is None:
            return None
        point = data.point
        return {
            "point": point["name"],
            "point_type": {1: "station", 2: "postal_code", 3: "mountain"}.get(
                point["point_type"], str(point["point_type"])
            ),
            "elevation": point["elevation"],
            "substitute": data.substitute,
        }
