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
    PERCENTAGE,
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

from .calibration import (
    ACCURACY_DAYS,
    DashboardAccuracy,
    PlantComparison,
    dashboard_accuracy,
    energy_error,
    plant_comparison,
)
from .const import DOMAIN
from .correction import (
    CLASSES,
    LEADS,
    MORNING,
    PRODUCTION,
    Factor,
    ForecastError,
    Sample,
    forecast_error,
)
from .entity import pv_plane_device, solar_device
from .solar_coordinator import (
    SolarData,
    SolarForecastCoordinator,
    hours_between,
    pv_subentries,
    solar_subentry,
)

ATTR_FORECAST = "forecast"
ATTR_UNCORRECTED = "uncorrected"
ATTR_CORRECTION = "correction"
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


def _raw_energy(data: SolarData, subentry_id: str | None) -> dict[datetime, float]:
    if subentry_id is None:
        return data.total_energy(raw=True)
    return data.raw_energy.get(subentry_id, {})


@dataclass(frozen=True, kw_only=True)
class SolarSensorEntityDescription(SensorEntityDescription):
    """Describes a sensor of the solar forecast."""

    # English name; entity IDs are made of it in any language.
    object_id_name: str
    values: Values
    value: Callable[[dict[datetime, float], datetime], float | None]
    # Whether the attribute "forecast" lists the hours ahead.
    has_forecast: bool = False
    # The local day (0 today, 1 tomorrow) of an energy sensor whose
    # attributes give the value without correction and the factor.
    day: int | None = None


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
        day=0,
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
        day=1,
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
        day=0,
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

CORRECTION_SENSORS = (
    SensorEntityDescription(
        key="correction_today",
        translation_key="correction_today",
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=2,
    ),
    SensorEntityDescription(
        key="correction_tomorrow",
        translation_key="correction_tomorrow",
        entity_category=EntityCategory.DIAGNOSTIC,
        suggested_display_precision=2,
    ),
)
RECORDED_DAYS_SENSOR = SensorEntityDescription(
    key="recorded_days",
    translation_key="recorded_days",
    entity_category=EntityCategory.DIAGNOSTIC,
    native_unit_of_measurement="d",
)
FORECAST_ERROR_SENSOR = SensorEntityDescription(
    key="forecast_error",
    translation_key="forecast_error",
    entity_category=EntityCategory.DIAGNOSTIC,
    native_unit_of_measurement=PERCENTAGE,
    suggested_display_precision=0,
)
RECORD_SENSORS = (*CORRECTION_SENSORS, RECORDED_DAYS_SENSOR, FORECAST_ERROR_SENSOR)
PLANT_FACTOR_SENSOR = SensorEntityDescription(
    key="plant_factor",
    translation_key="plant_factor",
    entity_category=EntityCategory.DIAGNOSTIC,
    suggested_display_precision=2,
)
ENERGY_ERROR_SENSOR = SensorEntityDescription(
    key="energy_forecast_error",
    translation_key="energy_forecast_error",
    entity_category=EntityCategory.DIAGNOSTIC,
    native_unit_of_measurement=PERCENTAGE,
    suggested_display_precision=0,
)
# The dashboard forecast against the production: (description, days,
# value: "bias" or "error").
ACCURACY_SENSORS = tuple(
    (
        SensorEntityDescription(
            key=f"dashboard_forecast_{value}_{days}_days",
            translation_key=f"dashboard_forecast_{value}_{days}_days",
            entity_category=EntityCategory.DIAGNOSTIC,
            native_unit_of_measurement=PERCENTAGE,
            state_class=SensorStateClass.MEASUREMENT,
            suggested_display_precision=0,
        ),
        days,
        value,
    )
    for value in ("bias", "error")
    for days in ACCURACY_DAYS
)
PRODUCTION_SENSORS = (
    PLANT_FACTOR_SENSOR,
    ENERGY_ERROR_SENSOR,
    *(description for description, _, _ in ACCURACY_SENSORS),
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
        if solar.records:
            entities.extend(
                CorrectionSensor(solar, device, description, f"{entry_id}-solar", day)
                for day, description in enumerate(CORRECTION_SENSORS)
            )
            entities.append(RecordedDaysSensor(solar, device, f"{entry_id}-solar"))
            entities.append(ForecastErrorSensor(solar, device, f"{entry_id}-solar"))
        else:
            # Without a weather station nothing is recorded.
            _remove_entities(hass, entry_id, RECORD_SENSORS)
        if solar.records and solar.production_sensor and solar.planes:
            entities.append(PlantFactorSensor(solar, device, f"{entry_id}-solar"))
            entities.append(EnergyErrorSensor(solar, device, f"{entry_id}-solar"))
            entities.extend(
                DashboardAccuracySensor(
                    solar, device, description, f"{entry_id}-solar", days, value
                )
                for description, days, value in ACCURACY_SENSORS
            )
        else:
            _remove_entities(hass, entry_id, PRODUCTION_SENSORS)
        if solar.planes:
            # The planes together, as the energy dashboard shows them.
            entities.extend(
                SolarSensor(solar, device, description, f"{entry_id}-solar")
                for description in ENERGY_SENSORS
            )
        else:
            # The last plane was removed: so are the sums of the planes.
            _remove_entities(hass, entry_id, ENERGY_SENSORS)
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


def _remove_entities(
    hass: HomeAssistant,
    entry_id: str,
    descriptions: tuple[SensorEntityDescription, ...],
) -> None:
    """Remove sensors of the solar device that are no longer provided."""
    registry = er.async_get(hass)
    for description in descriptions:
        if entity_id := registry.async_get_entity_id(
            SENSOR_DOMAIN, DOMAIN, f"{entry_id}-solar-{description.key}"
        ):
            registry.async_remove(entity_id)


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
        data = self.coordinator.data
        if data is None:
            return None
        now = dt_util.utcnow()
        description = self.entity_description
        if description.day is not None:
            factor = data.factors.get(
                dt_util.as_local(_local_day(now, description.day)[0]).date()
            )
            return {
                ATTR_UNCORRECTED: description.value(
                    _raw_energy(data, self._subentry_id), now
                ),
                ATTR_CORRECTION: factor.value if factor else None,
            }
        if not description.has_forecast:
            return None
        start = _hour_start(now)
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


def _station_samples(coordinator: SolarForecastCoordinator) -> list[Sample]:
    """Return the samples of the measured radiation only."""
    return coordinator.history.samples(dt_util.get_default_time_zone())


class CorrectionSensor(_SolarEntity):
    """The correction factor of the forecast of a day (beta)."""

    def __init__(
        self,
        coordinator: SolarForecastCoordinator,
        device: DeviceInfo,
        description: SensorEntityDescription,
        unique_prefix: str,
        day: int,
    ) -> None:
        super().__init__(coordinator, device, description, unique_prefix)
        self._day = day

    @property
    def suggested_object_id(self) -> str | None:
        return f"forecast correction {('today', 'tomorrow')[self._day]}"

    def _factor(self) -> Factor | None:
        data = self.coordinator.data
        if data is None:
            return None
        start, _ = _local_day(dt_util.utcnow(), self._day)
        return data.factors.get(dt_util.as_local(start).date())

    @property
    def available(self) -> bool:
        return super().available and self._factor() is not None

    @property
    def native_value(self) -> float | None:
        factor = self._factor()
        return factor.value if factor else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        factor = self._factor()
        if factor is None:
            return None
        forecast = factor.forecast
        return {
            "setting": self.coordinator.correction,
            "weather_class": factor.day_class,
            "lead": factor.lead,
            **factor.quantiles,
            "effective_days": factor.effective_days,
            "days": factor.days,
            # What the run shown forecasts, which decides the class.
            "forecast_irradiation": round(forecast.total / 1000, 2)
            if forecast
            else None,
            "low_cloud_cover": forecast.low_cloud if forecast else None,
            "fog_symbols": forecast.fog_symbols if forecast else None,
        }


class RecordedDaysSensor(_SolarEntity):
    """How many complete days the correction learns from."""

    def __init__(
        self,
        coordinator: SolarForecastCoordinator,
        device: DeviceInfo,
        unique_prefix: str,
    ) -> None:
        super().__init__(coordinator, device, RECORDED_DAYS_SENSOR, unique_prefix)

    @property
    def suggested_object_id(self) -> str | None:
        return "recorded days"

    @property
    def available(self) -> bool:
        """Records do not depend on the forecast shown."""
        return True

    @property
    def native_value(self) -> int:
        return len({s.day for s in self.coordinator.learning_samples()})

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        history = self.coordinator.history
        all_samples = self.coordinator.learning_samples()
        counts = {
            f"{lead}_{day_class}": round(
                sum(
                    s.share
                    for s in all_samples
                    if s.lead == lead and s.day_class == day_class
                ),
                1,
            )
            for lead in LEADS
            for day_class in CLASSES
        }
        return {
            "first_day": min(history.records).isoformat() if history.records else None,
            "days_with_records": len(history.records),
            "forecast_runs": sum(len(r.runs) for r in history.records.values()),
            # Days learned from the production instead of the station.
            "production_days": len(
                {s.day for s in all_samples if s.source == PRODUCTION}
            ),
            # Days learned from the station as snow may have lowered the
            # production.
            "snow_days": len(self.coordinator.snow_days()),
            **counts,
        }


class ForecastErrorSensor(_SolarEntity):
    """The error of the morning forecasts of the last 30 days."""

    def __init__(
        self,
        coordinator: SolarForecastCoordinator,
        device: DeviceInfo,
        unique_prefix: str,
    ) -> None:
        super().__init__(coordinator, device, FORECAST_ERROR_SENSOR, unique_prefix)

    @property
    def suggested_object_id(self) -> str | None:
        return "forecast error"

    @property
    def available(self) -> bool:
        return True

    @property
    def native_value(self) -> float | None:
        return self._error().corrected_error

    def _error(self) -> ForecastError:
        return forecast_error(
            _station_samples(self.coordinator), dt_util.now().date(), MORNING
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        error = self._error()
        return {
            "days": error.days,
            "uncorrected_error": error.raw_error,
            "corrected_forecast_reached": error.reached,
        }


class PlantFactorSensor(_SolarEntity):
    """The production against the energy expected from the measured radiation."""

    def __init__(
        self,
        coordinator: SolarForecastCoordinator,
        device: DeviceInfo,
        unique_prefix: str,
    ) -> None:
        super().__init__(coordinator, device, PLANT_FACTOR_SENSOR, unique_prefix)

    @property
    def suggested_object_id(self) -> str | None:
        return "plant factor"

    @property
    def available(self) -> bool:
        """Records do not depend on the forecast shown."""
        return True

    def _comparison(self) -> PlantComparison:
        coordinator = self.coordinator
        return plant_comparison(
            coordinator.history.records.values(),
            coordinator.planes,
            self.hass.config.latitude,
            self.hass.config.longitude,
            dt_util.now().date(),
            coordinator.horizon,
        )

    @property
    def native_value(self) -> float | None:
        return self._comparison().factor

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        comparison = self._comparison()
        return {
            "days": comparison.days,
            "hours": comparison.hours,
            "produced_energy": round(comparison.produced / 1000, 2),
            "expected_energy": round(comparison.expected / 1000, 2),
        }


class EnergyErrorSensor(_SolarEntity):
    """The error of the morning energy forecasts against the production."""

    def __init__(
        self,
        coordinator: SolarForecastCoordinator,
        device: DeviceInfo,
        unique_prefix: str,
    ) -> None:
        super().__init__(coordinator, device, ENERGY_ERROR_SENSOR, unique_prefix)

    @property
    def suggested_object_id(self) -> str | None:
        return "energy forecast error"

    @property
    def available(self) -> bool:
        """Records do not depend on the forecast shown."""
        return True

    def _error(self) -> ForecastError:
        return energy_error(
            self.coordinator.history.records.values(),
            dt_util.get_default_time_zone(),
            dt_util.now().date(),
            MORNING,
        )

    @property
    def native_value(self) -> float | None:
        return self._error().corrected_error

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        error = self._error()
        return {
            "days": error.days,
            "uncorrected_error": error.raw_error,
            "corrected_forecast_reached": error.reached,
        }


class DashboardAccuracySensor(_SolarEntity):
    """The dashboard forecast of the last days against the production."""

    def __init__(
        self,
        coordinator: SolarForecastCoordinator,
        device: DeviceInfo,
        description: SensorEntityDescription,
        unique_prefix: str,
        days: int,
        value: str,
    ) -> None:
        super().__init__(coordinator, device, description, unique_prefix)
        self._days = days
        self._value = value

    @property
    def suggested_object_id(self) -> str | None:
        return f"dashboard forecast {self._value} {self._days} days"

    @property
    def available(self) -> bool:
        """Records do not depend on the forecast shown."""
        return True

    def _accuracy(self) -> DashboardAccuracy:
        return dashboard_accuracy(
            self.coordinator.history.records.values(),
            dt_util.now().date(),
            self._days,
            self.coordinator.snow_days(),
        )

    @property
    def native_value(self) -> float | None:
        accuracy = self._accuracy()
        return accuracy.bias if self._value == "bias" else accuracy.error

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        accuracy = self._accuracy()
        return {
            "days": accuracy.days,
            "forecast_energy": round(accuracy.forecast / 1000, 2),
            "produced_energy": round(accuracy.produced / 1000, 2),
        }
