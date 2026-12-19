"""Base entity and devices of MeteoSwiss."""

from __future__ import annotations

from hamsclientfork.client import StationType
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import MeteoSwissDataUpdateCoordinator

MANUFACTURER = "MeteoSwiss"
WEBSITE = "https://www.meteoswiss.admin.ch"


def forecast_identifier(entry_id: str) -> tuple[str, str]:
    """Return the identifier of the forecast device of an entry."""
    return (DOMAIN, f"{entry_id}_forecast")


def station_identifier(
    entry_id: str,
    coordinator: MeteoSwissDataUpdateCoordinator,
    station_type: StationType,
) -> tuple[str, str]:
    """Return the identifier of the device of a station of an entry."""
    code = (
        coordinator.precipitation_station
        if station_type == StationType.PRECIPITATION
        else coordinator.weather_station
    )
    return (DOMAIN, f"{entry_id}_{station_type.value}_{code}")


def forecast_device(
    entry_id: str, coordinator: MeteoSwissDataUpdateCoordinator
) -> DeviceInfo:
    """Return the device of the forecast for a postal code."""
    return DeviceInfo(
        identifiers={forecast_identifier(entry_id)},
        name=coordinator.forecast_name,
        manufacturer=MANUFACTURER,
        model="Local forecast",
        serial_number=str(coordinator.postcode),
        entry_type=DeviceEntryType.SERVICE,
        configuration_url=WEBSITE,
    )


def station_device(
    entry_id: str,
    coordinator: MeteoSwissDataUpdateCoordinator,
    station_type: StationType,
) -> DeviceInfo:
    """Return the device of a real-time weather or precipitation station."""
    if station_type == StationType.PRECIPITATION:
        code = coordinator.precipitation_station
        name = coordinator.real_time_precipitation_station_name
        model = "Precipitation station"
    else:
        code = coordinator.weather_station
        name = coordinator.real_time_weather_station_name
        model = "Weather station"
    return DeviceInfo(
        identifiers={station_identifier(entry_id, coordinator, station_type)},
        name=name,
        manufacturer=MANUFACTURER,
        model=model,
        serial_number=code,
        entry_type=DeviceEntryType.SERVICE,
        configuration_url=WEBSITE,
    )


def solar_identifier(entry_id: str) -> tuple[str, str]:
    """Return the identifier of the solar forecast device of an entry."""
    return (DOMAIN, f"{entry_id}_solar")


def pv_plane_identifier(entry_id: str, subentry_id: str) -> tuple[str, str]:
    """Return the identifier of the device of a PV plane."""
    return (DOMAIN, f"{entry_id}_pv_{subentry_id}")


def solar_device(entry_id: str, name: str) -> DeviceInfo:
    """Return the device of the solar forecast."""
    return DeviceInfo(
        identifiers={solar_identifier(entry_id)},
        name=name,
        manufacturer=MANUFACTURER,
        model="Solar forecast",
        entry_type=DeviceEntryType.SERVICE,
        configuration_url=WEBSITE,
    )


def pv_plane_device(entry_id: str, subentry_id: str, name: str) -> DeviceInfo:
    """Return the device of a PV plane."""
    return DeviceInfo(
        identifiers={pv_plane_identifier(entry_id, subentry_id)},
        name=name,
        manufacturer=MANUFACTURER,
        model="PV forecast",
        entry_type=DeviceEntryType.SERVICE,
        configuration_url=WEBSITE,
    )


def pollen_identifier(entry_id: str, station: str) -> tuple[str, str]:
    """Return the identifier of the device of a pollen station of an entry."""
    return (DOMAIN, f"{entry_id}_pollen_{station}")


def pollen_device(entry_id: str, station: str, name: str) -> DeviceInfo:
    """Return the device of a pollen station."""
    return DeviceInfo(
        identifiers={pollen_identifier(entry_id, station)},
        name=name,
        manufacturer=MANUFACTURER,
        model="Pollen station",
        serial_number=station,
        entry_type=DeviceEntryType.SERVICE,
        configuration_url=WEBSITE,
    )


def current_identifiers(
    entry_id: str, coordinator: MeteoSwissDataUpdateCoordinator
) -> set[tuple[str, str]]:
    """Return the identifiers of the forecast and the configured stations.

    Also those of the solar forecast, the PV planes and the pollen station
    the entry has.
    Built directly rather than read from DeviceInfo, which Home Assistant
    2026.12 turned from a dict into a dataclass.
    """
    identifiers = {forecast_identifier(entry_id)}
    if (solar := coordinator.solar) is not None:
        if solar.has_solar_device:
            identifiers.add(solar_identifier(entry_id))
        identifiers.update(
            pv_plane_identifier(entry_id, subentry_id) for subentry_id in solar.planes
        )
    if (pollen := coordinator.pollen) is not None:
        identifiers.add(pollen_identifier(entry_id, pollen.station))
    if coordinator.weather_station:
        identifiers.add(station_identifier(entry_id, coordinator, StationType.WEATHER))
    if coordinator.precipitation_station:
        identifiers.add(
            station_identifier(entry_id, coordinator, StationType.PRECIPITATION)
        )
    return identifiers


class MeteoSwissEntity(CoordinatorEntity[MeteoSwissDataUpdateCoordinator]):
    """An entity whose data comes from the MeteoSwiss coordinator."""
