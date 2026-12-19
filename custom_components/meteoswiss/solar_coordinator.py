"""Coordinator of the solar forecast of a config entry.

Downloads the radiation forecast of one point of the MeteoSwiss local
forecasts from the start of the local day, computes the PV yield of the
planes, and records forecasts, measurements and production for the
correction of the forecast (solar_history.py).

MeteoSwiss publishes a run every hour, a few minutes after the hour, and
often with the same files as the run before.  The coordinator checks for a
new run only when one is due, and downloads only files whose checksum
changed.  The data is stored, so it is shown right after a restart.
"""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

import aiohttp
from hamsclientfork import ForecastPoint, PointType
from hamsclientfork.local_forecast import (
    LOW_CLOUD_COVER,
    RADIATION_PARAMETERS,
    WEATHER_SYMBOL,
    parse_point_values,
    point_for_postcode,
    points_by_distance,
)
from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_utc_time_change
from homeassistant.helpers.issue_registry import IssueSeverity
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .backfill import backfill
from .calibration import Plant, snow_days
from .const import (
    AUTOMATIC_POINT,
    CONF_AZIMUTH,
    CONF_CORRECTION,
    CONF_DASHBOARD_DAYS,
    CONF_DASHBOARD_FORECAST_DAY,
    CONF_DASHBOARD_FORECAST_TIME,
    CONF_MODULE_HEIGHT,
    CONF_PEAK_POWER,
    CONF_PERFORMANCE_RATIO,
    CONF_PRODUCTION_SENSOR,
    CONF_SNOW_CLEAR_POWER,
    CONF_SOLAR_POINT,
    CONF_TEMPERATURE_CORRECTION,
    CONF_TERRAIN_HORIZON,
    CONF_TILT,
    DASHBOARD_DAY_BEFORE,
    DEFAULT_DASHBOARD_DAYS,
    DEFAULT_DASHBOARD_FORECAST_DAY,
    DEFAULT_DASHBOARD_FORECAST_TIME,
    DEFAULT_MODULE_HEIGHT,
    DEFAULT_SNOW_CLEAR_POWER,
    DEFAULT_TERRAIN_HORIZON,
    DOMAIN,
    MAX_MODULE_HEIGHT,
    MIN_MODULE_HEIGHT,
    SUBENTRY_PV_PLANE,
    SUBENTRY_SOLAR,
    dashboard_time,
)
from .correction import (
    CORRECTION_OFF,
    DEFAULT_CORRECTION,
    RECORD_HOURS,
    SNOW_MAX_TEMPERATURE,
    DashboardForecast,
    Factor,
    RunRecord,
    Sample,
    Snapshot,
    correction_factor,
    dashboard_due,
    day_forecast,
    day_start,
    due_profile,
    lead_of,
    measurement_hour,
    snow_hours,
)
from .downloads import async_get_downloads
from .horizon import (
    HorizonError,
    Terrain,
    async_get_horizon_cache,
    covers,
)
from .solar import Horizon, PVPlane, Radiation, plane_forecast
from .solar_history import SolarHistory

if TYPE_CHECKING:
    from .coordinator import MeteoSwissDataUpdateCoordinator

_LOGGER = logging.getLogger(__package__)

# How often the coordinator looks whether a new run is due.
CHECK_INTERVAL = timedelta(minutes=15)
# A run appears some minutes after its hour; look for it after this delay.
PUBLICATION_DELAY = timedelta(minutes=10)
# A forecast whose run is older is no longer shown.
FORECAST_MAX_AGE = timedelta(hours=6)
# Time for all downloads of an update: each request has ten seconds, and
# a binary search in a file may take some fifteen requests.
SOLAR_UPDATE_TIMEOUT = 180
STORAGE_VERSION = 1
# Parameters downloaded only for the forecast correction, and their place
# in the values of an hour (after the three of the radiation).
CORRECTION_PARAMETERS = (LOW_CLOUD_COVER, WEATHER_SYMBOL)
# A failed download of the terrain horizon is tried again after this.
HORIZON_RETRY = timedelta(hours=6)
# Units of the sensor of the produced energy, in Wh.
ENERGY_UNITS = {"Wh": 1.0, "kWh": 1000.0, "MWh": 1_000_000.0}


def radiation_of(values: list[float | None]) -> Radiation:
    """Return the forecast of an hour from its stored values."""
    global_radiation, diffuse, sunshine, *extra = values
    low_cloud = extra[0] if extra else None
    symbol = extra[1] if len(extra) > 1 else None
    return Radiation(
        global_radiation,
        diffuse,
        sunshine,
        low_cloud,
        None if symbol is None else int(symbol),
    )


def values_of(hour: Radiation) -> list[float | None]:
    """Return the values of an hour to store."""
    return [
        hour.global_radiation,
        hour.diffuse_radiation,
        hour.sunshine,
        hour.low_cloud,
        None if hour.symbol is None else float(hour.symbol),
    ]


def format_point(point: ForecastPoint) -> str:
    """Return the value that stores a chosen point."""
    return f"{point['point_type']}:{point['point_id']}"


def find_point(points: list[ForecastPoint], value: str) -> ForecastPoint | None:
    """Return the point stored as value, None if there is none such."""
    point_type, _, point_id = value.partition(":")
    for point in points:
        if f"{point['point_type']}" == point_type and f"{point['point_id']}" == (
            point_id
        ):
            return point
    return None


def plane_of(subentry: ConfigSubentry) -> PVPlane:
    """Return the PV plane of a subentry."""
    return PVPlane(
        peak_power=float(subentry.data[CONF_PEAK_POWER]),
        tilt=float(subentry.data[CONF_TILT]),
        azimuth=float(subentry.data[CONF_AZIMUTH]),
        performance_ratio=float(subentry.data[CONF_PERFORMANCE_RATIO]),
        temperature_correction=bool(
            subentry.data.get(CONF_TEMPERATURE_CORRECTION, False)
        ),
    )


def pv_subentries(entry: ConfigEntry) -> list[ConfigSubentry]:
    """Return the PV plane subentries of an entry."""
    return [
        s for s in entry.subentries.values() if s.subentry_type == SUBENTRY_PV_PLANE
    ]


def solar_subentry(entry: ConfigEntry) -> ConfigSubentry | None:
    """Return the solar forecast subentry of an entry, if it has one."""
    return next(
        (s for s in entry.subentries.values() if s.subentry_type == SUBENTRY_SOLAR),
        None,
    )


@dataclass
class SolarData:
    """The solar forecast of an entry."""

    point: ForecastPoint
    # Whether the point is a stand-in: the postal code has no point, or the
    # chosen point no longer exists.
    substitute: bool
    run: datetime
    # By the start of the hour (UTC), sorted.
    radiation: dict[datetime, Radiation]
    # Energy in Wh by subentry ID, then by the start of the hour (UTC),
    # with the correction by the weather situation.
    energy: dict[str, dict[datetime, float]] = field(default_factory=dict)
    # The same without the correction.
    raw_energy: dict[str, dict[datetime, float]] = field(default_factory=dict)
    # The correction of the local days from today on.
    factors: dict[date, Factor] = field(default_factory=dict)

    def is_current(self, now: datetime) -> bool:
        """Return whether the run is recent enough to be shown."""
        return now - self.run <= FORECAST_MAX_AGE

    def total_energy(self, raw: bool = False) -> dict[datetime, float]:
        """Return the energy of all planes by the start of the hour."""
        total: dict[datetime, float] = {}
        for hours in (self.raw_energy if raw else self.energy).values():
            for start, value in hours.items():
                total[start] = total.get(start, 0.0) + value
        return dict(sorted(total.items()))


class SolarForecastCoordinator(DataUpdateCoordinator[SolarData]):
    """Keep the solar forecast of an entry up to date."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        main: MeteoSwissDataUpdateCoordinator,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} solar",
            update_interval=CHECK_INTERVAL,
        )
        self._main = main
        self._entry_id = entry.entry_id
        self._downloads = async_get_downloads(hass)
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.solar.{entry.entry_id}"
        )
        solar = solar_subentry(entry)
        self.choice = (
            str(solar.data.get(CONF_SOLAR_POINT, AUTOMATIC_POINT))
            if solar
            else AUTOMATIC_POINT
        )
        self.planes = {s.subentry_id: plane_of(s) for s in pv_subentries(entry)}
        self.has_solar_device = solar is not None
        # Records and correction need the solar forecast device and a
        # weather station measuring the global radiation.
        self.station: str | None = main.weather_station if solar else None
        self.correction = (
            str(solar.data.get(CONF_CORRECTION, DEFAULT_CORRECTION))
            if solar
            else CORRECTION_OFF
        )
        self.production_sensor: str | None = (
            solar.data.get(CONF_PRODUCTION_SENSOR) or None if solar else None
        )
        self.snow_clear_power = (
            float(solar.data.get(CONF_SNOW_CLEAR_POWER, DEFAULT_SNOW_CLEAR_POWER))
            if solar
            else DEFAULT_SNOW_CLEAR_POWER
        )
        # Days before today the energy dashboard shows (see energy.py).
        self.dashboard_days = (
            int(solar.data.get(CONF_DASHBOARD_DAYS, DEFAULT_DASHBOARD_DAYS))
            if solar
            else DEFAULT_DASHBOARD_DAYS
        )
        # When the forecast the dashboard shows for a day is taken.
        self.dashboard_day_before = (
            solar.data.get(CONF_DASHBOARD_FORECAST_DAY, DEFAULT_DASHBOARD_FORECAST_DAY)
            if solar
            else DEFAULT_DASHBOARD_FORECAST_DAY
        ) == DASHBOARD_DAY_BEFORE
        try:
            self.dashboard_time = dashboard_time(
                str(
                    solar.data.get(
                        CONF_DASHBOARD_FORECAST_TIME, DEFAULT_DASHBOARD_FORECAST_TIME
                    )
                )
                if solar
                else DEFAULT_DASHBOARD_FORECAST_TIME
            )
        except ValueError:
            # Not set through the flow, which checks it.
            self.dashboard_time = dashboard_time(DEFAULT_DASHBOARD_FORECAST_TIME)
        # The terrain horizon of the home hides the sun; downloaded in the
        # background, the forecast goes without until it is there.
        self.terrain_horizon = bool(
            solar.data.get(CONF_TERRAIN_HORIZON, DEFAULT_TERRAIN_HORIZON)
            if solar
            else DEFAULT_TERRAIN_HORIZON
        )
        # The height of the modules above the ground, the eye of the horizon.
        try:
            height = float(
                solar.data.get(CONF_MODULE_HEIGHT, DEFAULT_MODULE_HEIGHT)
                if solar
                else DEFAULT_MODULE_HEIGHT
            )
        except (TypeError, ValueError):
            height = math.nan
        # Not set through the flow, which checks it.
        self.module_height = (
            height
            if MIN_MODULE_HEIGHT <= height <= MAX_MODULE_HEIGHT
            else DEFAULT_MODULE_HEIGHT
        )
        self.horizon: Horizon | None = None
        self._horizon_retry: datetime | None = None
        self._horizon_task: asyncio.Task[None] | None = None
        self._horizon_failed = False
        self.history = SolarHistory(hass, entry.entry_id)
        self._checksums: dict[str, str | None] = {}
        self._failing = False

    @property
    def _outdated_issue_id(self) -> str:
        return f"{self._entry_id}_solar_forecast_outdated_{DOMAIN}"

    @property
    def _point_issue_id(self) -> str:
        return f"{self._entry_id}_solar_point_missing_{DOMAIN}"

    def issue_ids(self) -> set[str]:
        """Return the IDs of the repair issues this coordinator may raise."""
        return {self._outdated_issue_id, self._point_issue_id}

    @property
    def records(self) -> bool:
        """Return whether forecasts and measurements are recorded."""
        return self.station is not None

    @property
    def plant(self) -> Plant | None:
        """Return the planes to learn from the production, None without."""
        if not self.production_sensor or not self.planes:
            return None
        return Plant(
            tuple(self.planes.values()),
            self.hass.config.latitude,
            self.hass.config.longitude,
            self.snow_clear_power / 100,
            self.horizon,
        )

    def learning_samples(self) -> list[Sample]:
        """Return the samples the correction learns from."""
        return self.history.samples(dt_util.get_default_time_zone(), self.plant)

    def snow_days(self) -> set[date]:
        """Return the days learned from the station for snow."""
        plant = self.plant
        if plant is None:
            return set()
        return snow_days(self.history.records.values(), plant)

    async def async_load(self) -> None:
        """Restore the records, the horizon and the last forecast of the point."""
        if self.terrain_horizon:
            self._set_terrain(await async_get_horizon_cache(self.hass).stored())
        if self.records:
            await self.history.async_load(
                dt_util.now().date(), dt_util.get_default_time_zone()
            )
            # TEMPORARY, for testing 1.7.0: see backfill.py.
            for day in backfill(
                self.history.records.values(),
                self.planes.values(),
                self.hass.config.latitude,
                self.hass.config.longitude,
                self.dashboard_day_before,
                self.dashboard_time,
                dt_util.utcnow(),
                dt_util.get_default_time_zone(),
            ):
                self.history.changed(day)
        stored = await self._store.async_load()
        if not stored or stored.get("choice") != self.choice:
            return
        try:
            point: ForecastPoint = stored["point"]
            radiation = {
                datetime.fromisoformat(start): radiation_of(values)
                for start, values in stored["hours"].items()
            }
            data = SolarData(
                point=point,
                substitute=bool(stored["substitute"]),
                run=datetime.fromisoformat(stored["run"]),
                radiation=dict(sorted(radiation.items())),
            )
            self._checksums = dict(stored["checksums"])
        except (KeyError, TypeError, ValueError) as exc:
            _LOGGER.warning("Ignoring the stored solar forecast: %r", exc)
            return
        self._compute_energy(data, dt_util.utcnow())
        self.data = data

    @callback
    def async_start_hourly_updates(self) -> CALLBACK_TYPE:
        """Update the entities at the start of each hour, for the current hour.

        Record the measurements of the weather station as they come.
        Return the function that stops both.
        """
        stop_hourly = async_track_utc_time_change(
            self.hass, self._hourly, minute=0, second=1
        )
        if not self.records:
            return stop_hourly
        stop_listening = self._main.async_add_listener(self._record_measurement)
        self._record_measurement()

        @callback
        def stop() -> None:
            stop_hourly()
            stop_listening()

        return stop

    @callback
    def _hourly(self, now: datetime) -> None:
        if self.records:
            self._record_production(now)
            self.history.compact(
                dt_util.as_local(now).date(), dt_util.get_default_time_zone()
            )
        if self.data is not None:
            self._compute_energy(self.data, now)
            self._record_forecasts(now, self.data)
        self.async_update_listeners()

    @callback
    def _record_measurement(self) -> None:
        """Record what the weather station measured last.

        The global radiation, and the precipitation as snow when the air
        was cold enough.
        """
        data = self._main.data
        if not data or self.station is None:
            return
        condition = (data.get("condition_by_station") or {}).get(self.station)
        if not condition:
            return
        try:
            measured = datetime.strptime(str(condition["date"]), "%Y%m%d%H%M").replace(
                tzinfo=dt_util.UTC
            )
        except (KeyError, TypeError, ValueError):
            return
        radiation = _measured_value(condition, "gre000z0")
        precipitation = _measured_value(condition, "rre150z0")
        if radiation is None and precipitation is None:
            return
        history = self.history
        if history.last_measurement is not None and measured <= (
            history.last_measurement
        ):
            return  # Recorded already.
        hour = measurement_hour(measured)
        day = dt_util.as_local(hour).date()
        record = history.record(day, self.station)
        if radiation is not None:
            values = record.measured.setdefault(hour, [0, 0])
            values[0] += max(radiation, 0.0)
            values[1] += 1
        if precipitation is not None:
            temperature = _measured_value(condition, "tre200s0")
            snow = (
                max(precipitation, 0.0)
                if temperature is not None and temperature <= SNOW_MAX_TEMPERATURE
                else 0.0
            )
            record.snowfall = round((record.snowfall or 0.0) + snow, 1)
        history.last_measurement = measured
        history.changed(day)

    def _record_production(self, now: datetime) -> None:
        """Record the energy produced in the hour that just ended."""
        if not self.production_sensor:
            return
        hour = now.replace(minute=0, second=0, microsecond=0)
        state = self.hass.states.get(self.production_sensor)
        if state is None:
            return  # No reading: the hour is not recorded.
        scale = ENERGY_UNITS.get(str(state.attributes.get("unit_of_measurement")))
        try:
            reading = float(state.state) * scale  # type: ignore[operator]
        except (TypeError, ValueError):
            return
        history = self.history
        last = history.last_production
        history.last_production = (hour, reading)
        if last is None or last[0] != hour - timedelta(hours=1):
            history.changed(dt_util.as_local(hour).date())
            return
        produced = reading - last[1]
        if produced < 0:
            produced = reading  # The meter was reset.
        previous = hour - timedelta(hours=1)
        day = dt_util.as_local(previous).date()
        history.record(day, self.station).production[previous] = round(produced, 1)
        history.changed(day)

    def _icon(self, day: date) -> int | None:
        """Return the weather symbol of the app forecast of a local day."""
        data = self._main.data
        forecast = data.get("forecast") if data else None
        if not forecast:
            return None
        for forecast_day in forecast.get("regionForecast") or []:
            if forecast_day.get("dayDate") == day.isoformat():
                icon = forecast_day.get("iconDay")
                return icon if isinstance(icon, int) else None
        return None

    def _days(
        self, data: SolarData, now: datetime
    ) -> dict[date, dict[datetime, Radiation]]:
        """Return the hours of the local days from today on."""
        today = dt_util.as_local(now).date()
        days: dict[date, dict[datetime, Radiation]] = {}
        for start, hour in data.radiation.items():
            day = dt_util.as_local(start).date()
            if day >= today:
                days.setdefault(day, {})[start] = hour
        return days

    def _factors(self, data: SolarData, now: datetime) -> dict[date, Factor]:
        """Return the factor of each day, for the lead and class of its run."""
        if not self.records:
            return {}
        zone = dt_util.get_default_time_zone()
        today = dt_util.as_local(now).date()
        all_samples = self.learning_samples()
        factors: dict[date, Factor] = {}
        for day, hours in self._days(data, now).items():
            forecast = day_forecast(
                hours,
                data.point["latitude"],
                data.point["longitude"],
                self._icon(day),
            )
            factors[day] = correction_factor(
                all_samples,
                day,
                today,
                forecast.day_class,
                lead_of(day, data.run, zone),
                self.correction,
                forecast,
            )
        return factors

    def _record_forecasts(self, now: datetime, data: SolarData) -> None:
        """Record the forecast of the run shown for the days it is due for.

        Each run once per day, from 48 hours before the day to its end.
        Also the profiles of the evening before and of the morning.
        """
        if not self.records or not data.is_current(now):
            return
        zone = dt_util.get_default_time_zone()
        local_now = dt_util.as_local(now)
        for day, hours in self._days(data, now).items():
            start = day_start(day, zone)
            if (start - data.run).total_seconds() > RECORD_HOURS * 3600:
                continue
            end = day_start(day + timedelta(days=1), zone)
            if len(hours) != round((end - start).total_seconds() / 3600):
                continue  # The forecast does not cover the whole day.
            factor = data.factors.get(day)
            if factor is None or factor.forecast is None:
                continue
            record = self.history.record(day, self.station)
            changed = data.run not in record.runs
            if changed:
                energy = data.total_energy(raw=True)
                record.runs[data.run] = RunRecord(
                    factor.forecast,
                    factor.value,
                    round(sum(energy.get(h, 0.0) for h in hours), 1)
                    if self.planes
                    else None,
                )
            if changed:
                snow = snow_hours(hours, self._icon(day))
                if snow is not None:
                    record.snow_forecast = snow
            sunny = {
                start
                for start, hour in hours.items()
                if (hour.global_radiation or 0) > 0
            }
            if not sunny <= record.sunny:
                record.sunny |= sunny
                changed = True
            profile = due_profile(day, local_now)
            if profile is not None and profile not in record.profiles:
                record.profiles[profile] = Snapshot(
                    taken_at=now,
                    run=data.run,
                    icon=self._icon(day),
                    day_class=factor.day_class,
                    factor=factor.value,
                    hours={
                        start: hour.global_radiation
                        for start, hour in hours.items()
                        if hour.global_radiation is not None
                    },
                    low_cloud={
                        start: hour.low_cloud
                        for start, hour in hours.items()
                        if hour.low_cloud is not None
                    },
                )
                changed = True
            if (
                self.planes
                and record.dashboard is None
                and dashboard_due(
                    day, local_now, self.dashboard_day_before, self.dashboard_time
                )
            ):
                energy = data.total_energy()
                record.dashboard = DashboardForecast(
                    taken_at=now,
                    run=data.run,
                    energy={start: round(energy.get(start, 0.0)) for start in hours},
                )
                changed = True
            if changed:
                self.history.changed(day)

    def temperatures(self) -> dict[datetime, float]:
        """Return the forecast air temperature by the start of the hour (UTC)."""
        data = self._main.data
        forecast = data.get("forecast") if data else None
        if not forecast:
            return {}
        temperatures: dict[datetime, float] = {}
        for hour in forecast.get("regionHourlyForecast") or []:
            value = hour.get("temperatureMean")
            if isinstance(value, int | float):
                temperatures[hour["time"]] = float(value)
        return temperatures

    def _compute_energy(self, data: SolarData, now: datetime) -> None:
        temperatures = (
            self.temperatures()
            if any(p.temperature_correction for p in self.planes.values())
            else None
        )
        data.raw_energy = {
            subentry_id: plane_forecast(
                plane,
                data.radiation,
                data.point["latitude"],
                data.point["longitude"],
                temperatures,
                self.horizon,
            )
            for subentry_id, plane in self.planes.items()
        }
        data.factors = self._factors(data, now)
        data.energy = {}
        for subentry_id, hours in data.raw_energy.items():
            peak = self.planes[subentry_id].peak_power * 1000
            corrected: dict[datetime, float] = {}
            for start, value in hours.items():
                factor = data.factors.get(dt_util.as_local(start).date())
                corrected[start] = min(value * factor.value, peak) if factor else value
            data.energy[subentry_id] = corrected

    def _set_terrain(self, terrain: Terrain | None) -> None:
        """Take the horizon of the terrain seen from the modules."""
        self.horizon = None if terrain is None else terrain.horizon(self.module_height)

    def _check_horizon(self, now: datetime) -> None:
        """Download the terrain horizon in the background if it is missing."""
        if (
            not self.terrain_horizon
            or self.horizon is not None
            or (self._horizon_task is not None and not self._horizon_task.done())
            or (self._horizon_retry is not None and now < self._horizon_retry)
            or not covers(self.hass.config.latitude, self.hass.config.longitude)
        ):
            return
        assert self.config_entry is not None
        self._horizon_task = self.config_entry.async_create_background_task(
            self.hass, self._async_download_horizon(), f"{DOMAIN} terrain horizon"
        )

    async def _async_download_horizon(self) -> None:
        try:
            terrain = await async_get_horizon_cache(self.hass).get()
        except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
            self._horizon_retry = dt_util.utcnow() + HORIZON_RETRY
            # HorizonError is a ValueError, like invalid JSON.
            log = _LOGGER.debug if self._horizon_failed else _LOGGER.warning
            log(
                "Cannot download the terrain horizon from swisstopo, "
                "forecasting without it until a later try: %s",
                exc if not isinstance(exc, HorizonError) else str(exc),
            )
            self._horizon_failed = True
            return
        self._horizon_failed = False
        self._set_terrain(terrain)
        if self.data is not None:
            self._compute_energy(self.data, dt_util.utcnow())
            self.async_set_updated_data(self.data)

    def _due(self, now: datetime) -> bool:
        """Return whether a newer run than the one shown may be published."""
        if self.data is None:
            return True
        return now >= self.data.run + timedelta(hours=1) + PUBLICATION_DELAY

    async def _async_update_data(self) -> SolarData:
        now = dt_util.utcnow()
        self._check_horizon(now)
        if not self._due(now):
            self._check_outdated(now, self.data)
            if self.data is not None:
                self._record_forecasts(now, self.data)
            return self.data
        try:
            async with asyncio.timeout(SOLAR_UPDATE_TIMEOUT):
                data = await self._download(now)
        except Exception as exc:  # Kept below, or reported by the coordinator.
            if self.data is None or not self.data.is_current(now):
                self._check_outdated(now, self.data)
                raise UpdateFailed(
                    translation_domain=DOMAIN,
                    translation_key="solar_update_failed",
                    translation_placeholders={"error": str(exc) or repr(exc)},
                ) from exc
            if not self._failing:
                _LOGGER.warning(
                    "Cannot update the solar forecast from MeteoSwiss, "
                    "showing the last one: %s",
                    exc,
                )
                self._failing = True
            return self.data
        if self._failing:
            _LOGGER.info("The solar forecast from MeteoSwiss is available again")
            self._failing = False
        self._check_outdated(now, data)
        self._record_forecasts(now, data)
        return data

    async def _resolve_point(self) -> tuple[ForecastPoint, bool]:
        """Return the point to forecast and whether it is a stand-in."""
        points = await self._downloads.forecast_points()
        missing = False
        if self.choice != AUTOMATIC_POINT:
            chosen = find_point(points, self.choice)
            if chosen is not None:
                self._set_point_issue(False)
                return chosen, False
            missing = True
        self._set_point_issue(missing)
        point = point_for_postcode(points, self._main.postcode)
        if point is not None:
            return point, missing
        # A postal code without forecast point: the closest postal code point
        # to the home of Home Assistant.
        closest = points_by_distance(
            points,
            self.hass.config.latitude,
            self.hass.config.longitude,
            PointType.POSTAL_CODE,
        )
        if not closest:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="solar_no_point"
            )
        _LOGGER.debug("Postal code %s has no forecast point", self._main.postcode)
        return closest[0][1], True

    async def _download(self, now: datetime) -> SolarData:
        point, substitute = await self._resolve_point()
        previous = self.data
        same_point = previous is not None and format_point(
            previous.point
        ) == format_point(point)
        if not same_point:
            self._checksums = {}
        run = await self._downloads.latest_run()
        if run is None:
            raise UpdateFailed(
                translation_domain=DOMAIN, translation_key="solar_no_run"
            )
        if previous is not None and same_point and run["time"] <= previous.run:
            return previous  # Nothing new yet.

        hours: dict[datetime, list[float | None]] = {}
        if previous is not None and same_point:
            for start, hour in previous.radiation.items():
                hours[start] = values_of(hour)
        checksums = dict(self._checksums)
        # Clouds and symbols only for the correction, and only if the run
        # has them: the forecast of the energy does not need them.
        parameters = [
            *RADIATION_PARAMETERS,
            *(p for p in CORRECTION_PARAMETERS if self.records and p in run["assets"]),
        ]
        for parameter in parameters:
            index = (*RADIATION_PARAMETERS, *CORRECTION_PARAMETERS).index(parameter)
            asset = run["assets"][parameter]
            if asset["checksum"] and checksums.get(parameter) == asset["checksum"]:
                continue  # MeteoSwiss repeated the file of an earlier run.
            text = await self._downloads.point_rows(asset["url"], parameter, point)
            values = parse_point_values(
                text, parameter, point["point_id"], point["point_type"]
            )
            if not values and parameter in CORRECTION_PARAMETERS:
                continue  # The correction does without.
            if not values:
                raise UpdateFailed(
                    translation_domain=DOMAIN,
                    translation_key="solar_point_without_data",
                    translation_placeholders={"point": point["name"]},
                )
            for end, value in values.items():
                hours.setdefault(end - timedelta(hours=1), [None] * 5)[index] = value
            checksums[parameter] = asset["checksum"]

        # The hours of today are needed for the day totals; older ones,
        # nothing reads: the records keep what the correction needs.
        oldest = dt_util.as_utc(dt_util.start_of_local_day(dt_util.as_local(now)))
        radiation = {
            start: radiation_of(values)
            for start, values in sorted(hours.items())
            if start >= oldest
        }
        data = SolarData(
            point=point, substitute=substitute, run=run["time"], radiation=radiation
        )
        self._checksums = checksums
        self._compute_energy(data, now)
        await self._save(data)
        return data

    async def _save(self, data: SolarData) -> None:
        await self._store.async_save(
            {
                "choice": self.choice,
                "point": data.point,
                "substitute": data.substitute,
                "run": data.run.isoformat(),
                "checksums": self._checksums,
                "hours": {
                    start.isoformat(): values_of(hour)
                    for start, hour in data.radiation.items()
                },
            }
        )

    def _check_outdated(self, now: datetime, data: SolarData | None) -> None:
        """Raise a repair issue while the forecast is too old to be shown."""
        if data is not None and not data.is_current(now):
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                self._outdated_issue_id,
                is_fixable=False,
                is_persistent=False,
                severity=IssueSeverity.WARNING,
                translation_key="solar_forecast_outdated",
                translation_placeholders={
                    "run": dt_util.as_local(data.run).strftime("%Y-%m-%d %H:%M")
                },
            )
        else:
            ir.async_delete_issue(self.hass, DOMAIN, self._outdated_issue_id)

    def _set_point_issue(self, missing: bool) -> None:
        if missing:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                self._point_issue_id,
                is_fixable=False,
                is_persistent=False,
                severity=IssueSeverity.WARNING,
                translation_key="solar_point_missing",
            )
        else:
            ir.async_delete_issue(self.hass, DOMAIN, self._point_issue_id)


def _measured_value(condition: Mapping[str, Any], key: str) -> float | None:
    """Return a measured value, None if it is missing."""
    try:
        return float(condition[key])
    except (KeyError, TypeError, ValueError):
        return None


def hours_between(
    series: Mapping[datetime, float], start: datetime, end: datetime
) -> float:
    """Return the sum of the hours that start in [start, end)."""
    return sum(value for hour, value in series.items() if start <= hour < end)
