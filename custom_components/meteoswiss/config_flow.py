"""Config flow to configure the Meteo-Swiss integration."""

import logging
import math
import re
from collections.abc import Mapping
from typing import Any

import aiohttp
import voluptuous as vol
from hamsclientfork import (
    ForecastPoint,
    MeteoSwissFormatError,
    PollenStation,
    StationType,
)
from hamsclientfork.client import Station
from hamsclientfork.local_forecast import point_for_postcode, points_by_distance
from homeassistant import config_entries
from homeassistant.const import CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.issue_registry import IssueSeverity
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TimeSelector,
)
from homeassistant.util import location

from .const import (
    AUTOMATIC_POINT,
    CONF_AZIMUTH,
    CONF_CORRECTION,
    CONF_DASHBOARD_DAYS,
    CONF_DASHBOARD_FORECAST_DAY,
    CONF_DASHBOARD_FORECAST_TIME,
    CONF_FORECAST_NAME,
    CONF_LAT,
    CONF_LON,
    CONF_MAX_AGE,
    CONF_MODULE_HEIGHT,
    CONF_PEAK_POWER,
    CONF_PERFORMANCE_RATIO,
    CONF_POLLEN_STATION,
    CONF_POSTCODE,
    CONF_PRECIPITATION_NAME,
    CONF_PRECIPITATION_STATION,
    CONF_PRODUCTION_SENSOR,
    CONF_REAL_TIME_NAME,
    CONF_REAL_TIME_PRECIPITATION_NAME,
    CONF_SNOW_CLEAR_POWER,
    CONF_SOLAR_POINT,
    CONF_STATION,
    CONF_TEMPERATURE_CORRECTION,
    CONF_TERRAIN_HORIZON,
    CONF_TILT,
    CONF_UPDATE_INTERVAL,
    DASHBOARD_FORECAST_DAYS,
    DEFAULT_AZIMUTH,
    DEFAULT_DASHBOARD_DAYS,
    DEFAULT_DASHBOARD_FORECAST_DAY,
    DEFAULT_DASHBOARD_FORECAST_TIME,
    DEFAULT_MODULE_HEIGHT,
    DEFAULT_PERFORMANCE_RATIO,
    DEFAULT_SNOW_CLEAR_POWER,
    DEFAULT_TERRAIN_HORIZON,
    DEFAULT_TILT,
    DEFAULT_UPDATE_INTERVAL,
    DOMAIN,
    MAX_AZIMUTH,
    MAX_DASHBOARD_DAYS,
    MAX_MAX_AGE,
    MAX_MODULE_HEIGHT,
    MAX_PEAK_POWER,
    MAX_PERFORMANCE_RATIO,
    MAX_PV_PLANES,
    MAX_SNOW_CLEAR_POWER,
    MAX_TILT,
    MIN_AZIMUTH,
    MIN_DASHBOARD_DAYS,
    MIN_MAX_AGE,
    MIN_MODULE_HEIGHT,
    MIN_PEAK_POWER,
    MIN_PERFORMANCE_RATIO,
    MIN_SNOW_CLEAR_POWER,
    MIN_TILT,
    MIN_UPDATE_INTERVAL,
    POINT_CHOICES,
    POINT_CHOICES_RADIUS_KM,
    STATION_URL,
    SUBENTRY_POLLEN,
    SUBENTRY_PV_PLANE,
    SUBENTRY_SOLAR,
    USER_AGENT,
    dashboard_time,
    entry_unique_id,
    max_age,
    update_interval,
)
from .correction import CORRECTIONS, DEFAULT_CORRECTION
from .downloads import SharedDownloads, async_get_downloads
from .solar_coordinator import find_point, format_point

_LOGGER = logging.getLogger(__name__)


NO_STATION = "No real-time weather station"
NO_PRECIPITATION_STATION = "No real-time precipitation station"


# The settings of an entry the reconfiguration flow replaces.
_RECONFIGURABLE = (
    CONF_POSTCODE,
    CONF_FORECAST_NAME,
    CONF_STATION,
    CONF_REAL_TIME_NAME,
    CONF_PRECIPITATION_STATION,
    CONF_REAL_TIME_PRECIPITATION_NAME,
)


# The stations listed first, with their distance, in the station lists.
CLOSEST_STATIONS = 3


def _distance_km(near: tuple[float, float], station: Station) -> float | None:
    """Return the distance of a station in km, or None if it has no position."""
    try:
        meters = location.distance(
            near[0], near[1], float(station["lat"]), float(station["lon"])
        )
    except ValueError:
        return None
    return None if meters is None else meters / 1000


def _label(choices: dict[str, str], code: str | None) -> str:
    """Return the label of a station; the first (no station) if it is gone."""
    for label, value in choices.items():
        if code and value == code:
            return label
    return next(iter(choices))


def _validate_stations(
    user_input: dict[str, Any],
    weather_stations: dict[str, str],
    precipitation_stations: dict[str, str],
    errors: dict[str, str],
) -> tuple[str | None, str | None, str | None, str | None]:
    """Check the chosen stations and their names.

    Return weather station, its name, precipitation station and its name;
    None for a station that is not used.  Problems are added to errors.
    """
    weather_station = weather_stations.get(user_input[CONF_STATION])
    real_time_weather_name = None
    if weather_station is None:
        errors[CONF_STATION] = "invalid_station_name"
    elif weather_station:
        real_time_weather_name = user_input.get(CONF_REAL_TIME_NAME, "").strip()
        if not real_time_weather_name:
            errors[CONF_REAL_TIME_NAME] = "empty_name"
        # Weather station codes have three characters.
        if not re.match(r"^\w{3}$", weather_station):
            errors[CONF_STATION] = "invalid_station_name"
    precipitation_station = precipitation_stations.get(
        user_input[CONF_PRECIPITATION_STATION]
    )
    real_time_precipitation_name = None
    if precipitation_station is None:
        errors[CONF_PRECIPITATION_STATION] = "invalid_station_name"
    elif precipitation_station:
        # Precipitation station codes have three or five characters
        # (e.g. WHF, AGSTE); membership in the list was checked above.
        real_time_precipitation_name = user_input.get(
            CONF_REAL_TIME_PRECIPITATION_NAME, ""
        ).strip()
        if not real_time_precipitation_name:
            errors[CONF_REAL_TIME_PRECIPITATION_NAME] = "empty_name"
    return (
        weather_station or None,
        real_time_weather_name,
        precipitation_station or None,
        real_time_precipitation_name,
    )


class MeteoSwissFlowHandler(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1
    MINOR_VERSION = 2

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: config_entries.ConfigEntry
    ) -> dict[str, type[config_entries.ConfigSubentryFlow]]:
        """Return the solar forecast, PV planes and pollen an entry may have."""
        return {
            SUBENTRY_SOLAR: SolarForecastSubentryFlow,
            SUBENTRY_PV_PLANE: PVPlaneSubentryFlow,
            SUBENTRY_POLLEN: PollenSubentryFlow,
        }

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        """Return the options flow."""
        return MeteoSwissOptionsFlow()

    def __init__(self) -> None:
        """Init FlowHandler."""
        super().__init__()
        # Set by the steps before the ones that use them.
        self._lat = 0.0
        self._lon = 0.0
        self._postcode = 0
        self._forecast_name = ""
        self._update_interval = DEFAULT_UPDATE_INTERVAL

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Handle a flow initiated by the user.

        In this step, we collect the latitude and longitude.
        """

        _LOGGER.debug(
            "step user: starting with lat %s lon %s post %s",
            self._lat,
            self._lon,
            self._postcode,
        )

        def data_schema(lat: float, lon: float) -> vol.Schema:
            return vol.Schema(
                {
                    vol.Required(
                        CONF_LAT,
                        default=lat,
                    ): float,
                    vol.Required(
                        CONF_LON,
                        default=lon,
                    ): float,
                }
            )

        errors = {}
        if user_input is not None:
            if user_input[CONF_LAT] > 90 or user_input[CONF_LAT] < -90:
                errors[CONF_LAT] = "lat"
            if user_input[CONF_LON] > 180 or user_input[CONF_LON] < -180:
                errors[CONF_LON] = "lon"
            schema = data_schema(user_input[CONF_LAT], user_input[CONF_LON])
        else:
            schema = data_schema(
                self.hass.config.latitude,
                self.hass.config.longitude,
            )

        if errors or user_input is None:
            return self.async_show_form(
                step_id="user", data_schema=schema, errors=errors
            )

        self._lat = user_input[CONF_LAT]
        self._lon = user_input[CONF_LON]
        _LOGGER.debug(
            "step user: continuing with lat %s lon %s post %s",
            self._lat,
            self._lon,
            self._postcode,
        )
        return await self.async_step_user_two()

    async def async_step_user_two(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Handle the second step of setup.

        In this step we collect the postal code, the name of the forecast,
        and the update interval.
        """

        _LOGGER.debug(
            "step user two: starting with lat %s lon %s post %s",
            self._lat,
            self._lon,
            self._postcode,
        )

        def data_schema(postcode: str, name: str, interval: int) -> vol.Schema:
            return vol.Schema(
                {
                    vol.Required(
                        CONF_POSTCODE,
                        default=postcode,
                    ): str,
                    vol.Required(
                        CONF_FORECAST_NAME,
                        default=name,
                    ): str,
                    vol.Required(
                        CONF_UPDATE_INTERVAL,
                        default=interval,
                    ): int,
                }
            )

        client = async_get_downloads(self.hass).client

        errors = {}
        if user_input is not None:
            if not re.match(r"^\d{4}$", str(user_input[CONF_POSTCODE])):
                errors[CONF_POSTCODE] = "invalid_postcode"
            if not str(user_input[CONF_FORECAST_NAME]).strip():
                errors[CONF_FORECAST_NAME] = "forecast_name_empty"
            # check if the station name is 3 character
            if user_input[CONF_UPDATE_INTERVAL] < MIN_UPDATE_INTERVAL:
                errors[CONF_UPDATE_INTERVAL] = "update_interval_too_low"

            schema = data_schema(
                user_input[CONF_POSTCODE],
                user_input[CONF_FORECAST_NAME],
                user_input[CONF_UPDATE_INTERVAL],
            )
        else:
            try:
                geodata = await client.get_geo_data(self._lat, self._lon, USER_AGENT)
                guessed_postal_code = str(
                    geodata.get("address", {}).get(
                        "postcode",
                        "",
                    )
                )
                guessed_address = " ".join(
                    x.strip()
                    for x in str(
                        geodata.get(
                            "display_name",
                            "",
                        )
                    ).split(",")[:3]
                )
            except Exception as exc:  # The user enters them instead.
                # The position is where the user lives: debug level only.
                _LOGGER.warning("Cannot guess the postal code: %r", exc)
                _LOGGER.debug("Position given: %s, %s", self._lat, self._lon)
                errors[CONF_POSTCODE] = "cannot_query_postcode"
                errors[CONF_FORECAST_NAME] = "cannot_query_address"
                guessed_postal_code = ""
                guessed_address = ""

            schema = data_schema(
                guessed_postal_code,
                guessed_address,
                DEFAULT_UPDATE_INTERVAL,
            )

        if errors or user_input is None:
            return self.async_show_form(
                step_id="user_two", data_schema=schema, errors=errors
            )

        self._postcode = int(user_input[CONF_POSTCODE])
        self._forecast_name = user_input[CONF_FORECAST_NAME].strip()
        self._update_interval = int(user_input[CONF_UPDATE_INTERVAL])
        _LOGGER.debug(
            "step user two: continuing with lat %s lon %s post %s name %s",
            self._lat,
            self._lon,
            self._postcode,
            self._forecast_name,
        )
        return await self.async_step_user_three()

    async def _get_all_weather_stations_and_closest_one(
        self, downloads: SharedDownloads, lat: float, lon: float
    ) -> tuple[str | None, str, dict[str, str]]:
        return await self._get_all_stations_and_closest_one(
            downloads, lat, lon, station_type=StationType.WEATHER
        )

    async def _get_all_precipitation_stations_and_closest_one(
        self, downloads: SharedDownloads, lat: float, lon: float
    ) -> tuple[str | None, str, dict[str, str]]:
        return await self._get_all_stations_and_closest_one(
            downloads, lat, lon, station_type=StationType.PRECIPITATION
        )

    async def _get_all_stations_and_closest_one(
        self,
        downloads: SharedDownloads,
        lat: float,
        lon: float,
        station_type: StationType,
    ) -> tuple[str | None, str, dict[str, str]]:
        default_station = await downloads.closest_station(lat, lon, station_type)
        if default_station:
            default_station_name = await downloads.station_name(default_station) or ""
        else:
            default_station_name = ""
        all_stations = await self._station_choices(downloads, station_type, (lat, lon))
        return default_station, default_station_name, all_stations

    async def _station_choices(
        self,
        downloads: SharedDownloads,
        station_type: StationType,
        near: tuple[float, float],
    ) -> dict[str, str]:
        """Return the stations of a type, labels to codes.

        First comes the option of no station, then the stations closest to
        near with their distance, then all others by name.
        """
        stations = await downloads.stations(station_type)
        none_label = (
            NO_PRECIPITATION_STATION
            if station_type == StationType.PRECIPITATION
            else NO_STATION
        )
        choices = {none_label: ""}
        distances = {
            code: km
            for code, station in stations.items()
            if (km := _distance_km(near, station)) is not None
        }
        closest = sorted(distances, key=distances.__getitem__)[:CLOSEST_STATIONS]
        for code in closest:
            label = "%s (%s), %.0f km" % (stations[code]["name"], code, distances[code])
            choices[label] = code
        for code, station in sorted(stations.items(), key=lambda s: s[1]["name"]):
            if code not in closest:
                choices["%s (%s)" % (station["name"], code)] = code
        return choices

    async def async_step_user_three(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Handle the step of setup."""
        _LOGGER.debug(
            "step user three: continuing with lat %s lon %s post %s",
            self._lat,
            self._lon,
            self._postcode,
        )

        def data_schema(
            name: str,
            weather_station: str,
            weather_stations: dict[str, str],
            precipitation_name: str,
            precipitation_station: str,
            precipitation_stations: dict[str, str],
        ) -> vol.Schema:
            return vol.Schema(
                {
                    vol.Required(
                        CONF_STATION,
                        default=weather_station,
                    ): vol.In(list(weather_stations)),
                    vol.Optional(
                        CONF_REAL_TIME_NAME,
                        default=name,
                    ): str,
                    vol.Required(
                        CONF_PRECIPITATION_STATION,
                        default=precipitation_station,
                    ): vol.In(list(precipitation_stations)),
                    vol.Optional(
                        CONF_REAL_TIME_PRECIPITATION_NAME,
                        default=precipitation_name,
                    ): str,
                }
            )

        downloads = async_get_downloads(self.hass)

        try:
            (
                default_weather_station,
                default_weather_station_name,
                weather_stations,
            ) = await self._get_all_weather_stations_and_closest_one(
                downloads,
                self._lat,
                self._lon,
            )

            (
                default_precipitation_station,
                default_precipitation_station_name,
                precipitation_stations,
            ) = await self._get_all_precipitation_stations_and_closest_one(
                downloads,
                self._lat,
                self._lon,
            )
        except (aiohttp.ClientError, TimeoutError) as exc:
            _LOGGER.warning("Cannot download the MeteoSwiss station list: %s", exc)
            return self.async_abort(reason="cannot_connect")
        except MeteoSwissFormatError:
            _LOGGER.exception("Cannot read the MeteoSwiss station list")
            return self.async_abort(reason="invalid_data")
        except Exception:
            _LOGGER.exception("Unexpected error while reading the station list")
            return self.async_abort(reason="unknown")

        errors: dict[str, str] = {}
        if user_input is not None:
            (
                weather_station,
                real_time_weather_name,
                precipitation_station,
                real_time_precipitation_name,
            ) = _validate_stations(
                user_input, weather_stations, precipitation_stations, errors
            )

            schema = data_schema(
                user_input[CONF_REAL_TIME_NAME],
                user_input[CONF_STATION],
                weather_stations,
                user_input[CONF_REAL_TIME_PRECIPITATION_NAME],
                user_input[CONF_PRECIPITATION_STATION],
                precipitation_stations,
            )
        else:
            default_station_selection = _label(
                weather_stations, default_weather_station
            )
            default_precipitation_station_selection = _label(
                precipitation_stations, default_precipitation_station
            )
            default_weather_station_name = default_weather_station_name or ""
            default_precipitation_station_name = (
                default_precipitation_station_name or ""
            )

            schema = data_schema(
                default_weather_station_name,
                default_station_selection,
                weather_stations,
                default_precipitation_station_name,
                default_precipitation_station_selection,
                precipitation_stations,
            )

        if errors or user_input is None:
            return self.async_show_form(
                step_id="user_three",
                data_schema=schema,
                errors=errors,
                description_placeholders={
                    "station_url": STATION_URL,
                },
            )

        data = {
            CONF_POSTCODE: self._postcode,
            CONF_FORECAST_NAME: self._forecast_name,
            CONF_UPDATE_INTERVAL: self._update_interval,
        }
        if weather_station and real_time_weather_name:
            data.update(
                {
                    CONF_STATION: weather_station,
                    CONF_REAL_TIME_NAME: real_time_weather_name,
                }
            )
        if precipitation_station and real_time_precipitation_name:
            data.update(
                {
                    CONF_PRECIPITATION_STATION: precipitation_station,
                    CONF_REAL_TIME_PRECIPITATION_NAME: real_time_precipitation_name,
                }
            )

        title = self._forecast_name
        if real_time_weather_name:
            title += f" / {real_time_weather_name}"
        if real_time_precipitation_name:
            title += f" / {real_time_precipitation_name}"

        _LOGGER.debug(
            "step user three: finishing with %s",
            data,
        )
        await self.async_set_unique_id(entry_unique_id(data))
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=title,
            data=data,
        )

    async def _entry_position(
        self, downloads: SharedDownloads, data: Mapping[str, Any]
    ) -> tuple[float, float]:
        """Return where an entry is: at its stations, else at home."""
        stations = await downloads.stations()
        for key in (CONF_STATION, CONF_PRECIPITATION_STATION):
            station = stations.get(data.get(key) or "")
            if station is not None:
                try:
                    return float(station["lat"]), float(station["lon"])
                except ValueError:
                    pass
        return self.hass.config.latitude, self.hass.config.longitude

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Change the postal code, the stations and their names of an entry.

        The entities and their IDs are kept; their devices follow the stations.
        """
        entry = self._get_reconfigure_entry()
        downloads = async_get_downloads(self.hass)
        try:
            near = await self._entry_position(downloads, entry.data)
            weather_stations = await self._station_choices(
                downloads, StationType.WEATHER, near
            )
            precipitation_stations = await self._station_choices(
                downloads, StationType.PRECIPITATION, near
            )
        except (aiohttp.ClientError, TimeoutError) as exc:
            _LOGGER.warning("Cannot download the MeteoSwiss station list: %s", exc)
            return self.async_abort(reason="cannot_connect")
        except MeteoSwissFormatError:
            _LOGGER.exception("Cannot read the MeteoSwiss station list")
            return self.async_abort(reason="invalid_data")
        except Exception:
            _LOGGER.exception("Unexpected error while reading the station list")
            return self.async_abort(reason="unknown")

        errors: dict[str, str] = {}
        if user_input is not None:
            if not re.match(r"^\d{4}$", str(user_input[CONF_POSTCODE])):
                errors[CONF_POSTCODE] = "invalid_postcode"
            forecast_name = str(user_input[CONF_FORECAST_NAME]).strip()
            if not forecast_name:
                errors[CONF_FORECAST_NAME] = "forecast_name_empty"
            (
                weather_station,
                real_time_weather_name,
                precipitation_station,
                real_time_precipitation_name,
            ) = _validate_stations(
                user_input, weather_stations, precipitation_stations, errors
            )
            if not errors:
                data: dict[str, Any] = {
                    key: value
                    for key, value in entry.data.items()
                    if key not in _RECONFIGURABLE
                }
                data[CONF_POSTCODE] = int(user_input[CONF_POSTCODE])
                data[CONF_FORECAST_NAME] = forecast_name
                if weather_station:
                    data[CONF_STATION] = weather_station
                    data[CONF_REAL_TIME_NAME] = real_time_weather_name
                if precipitation_station:
                    data[CONF_PRECIPITATION_STATION] = precipitation_station
                    data[CONF_REAL_TIME_PRECIPITATION_NAME] = (
                        real_time_precipitation_name
                    )
                unique_id = entry_unique_id(data)
                if unique_id != entry.unique_id:
                    await self.async_set_unique_id(unique_id)
                    self._abort_if_unique_id_configured()
                title = " / ".join(
                    name
                    for name in (
                        forecast_name,
                        real_time_weather_name,
                        real_time_precipitation_name,
                    )
                    if name
                )
                return self.async_update_reload_and_abort(
                    entry, unique_id=unique_id, title=title, data=data
                )
            suggested = user_input
        else:
            suggested = {
                CONF_POSTCODE: str(entry.data[CONF_POSTCODE]),
                # As in async_setup_entry, for entries of older versions.
                CONF_FORECAST_NAME: entry.data.get(CONF_FORECAST_NAME)
                or entry.data.get(CONF_REAL_TIME_NAME)
                or entry.data.get(CONF_NAME, ""),
                CONF_STATION: _label(weather_stations, entry.data.get(CONF_STATION)),
                CONF_REAL_TIME_NAME: entry.data.get(CONF_REAL_TIME_NAME, ""),
                CONF_PRECIPITATION_STATION: _label(
                    precipitation_stations, entry.data.get(CONF_PRECIPITATION_STATION)
                ),
                CONF_REAL_TIME_PRECIPITATION_NAME: entry.data.get(
                    CONF_REAL_TIME_PRECIPITATION_NAME, ""
                ),
            }
        schema = vol.Schema(
            {
                vol.Required(CONF_POSTCODE): str,
                vol.Required(CONF_FORECAST_NAME): str,
                vol.Required(CONF_STATION): vol.In(list(weather_stations)),
                vol.Optional(CONF_REAL_TIME_NAME): str,
                vol.Required(CONF_PRECIPITATION_STATION): vol.In(
                    list(precipitation_stations)
                ),
                vol.Optional(CONF_REAL_TIME_PRECIPITATION_NAME): str,
            }
        )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
            description_placeholders={"station_url": STATION_URL},
        )

    async def async_step_import(
        self, import_config: dict[str, Any]
    ) -> config_entries.ConfigFlowResult:
        """Import a config entry."""
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            "deprecated_yaml",
            is_fixable=False,
            severity=IssueSeverity.WARNING,
            translation_key="deprecated_yaml",
        )

        data = {
            CONF_POSTCODE: import_config[CONF_POSTCODE],
            CONF_UPDATE_INTERVAL: import_config.get(
                CONF_UPDATE_INTERVAL,
                DEFAULT_UPDATE_INTERVAL,
            ),
            CONF_FORECAST_NAME: import_config[CONF_NAME],
        }
        if import_config.get(CONF_STATION):
            data[CONF_STATION] = import_config[CONF_STATION]
            data[CONF_REAL_TIME_NAME] = import_config[CONF_NAME]
        if import_config.get(CONF_PRECIPITATION_STATION):
            data[CONF_PRECIPITATION_STATION] = import_config[CONF_PRECIPITATION_STATION]
            data[CONF_REAL_TIME_PRECIPITATION_NAME] = import_config.get(
                CONF_PRECIPITATION_NAME, import_config[CONF_NAME]
            )

        # The YAML configuration is imported at every start of Home Assistant.
        self._async_abort_entries_match(data)
        await self.async_set_unique_id(entry_unique_id(data))
        self._abort_if_unique_id_configured()

        return self.async_create_entry(
            title=data[CONF_FORECAST_NAME],
            data=data,
        )


class MeteoSwissOptionsFlow(config_entries.OptionsFlow):
    """Change the update interval and the maximum age of measurements."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input[CONF_UPDATE_INTERVAL] < MIN_UPDATE_INTERVAL:
                errors[CONF_UPDATE_INTERVAL] = "update_interval_too_low"
            if not MIN_MAX_AGE <= user_input[CONF_MAX_AGE] <= MAX_MAX_AGE:
                errors[CONF_MAX_AGE] = "max_age_out_of_range"
            if not errors:
                return self.async_create_entry(data=user_input)
            values = user_input
        else:
            values = {
                CONF_UPDATE_INTERVAL: update_interval(self.config_entry),
                CONF_MAX_AGE: max_age(self.config_entry),
            }
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_UPDATE_INTERVAL, default=values[CONF_UPDATE_INTERVAL]
                    ): int,
                    vol.Required(CONF_MAX_AGE, default=values[CONF_MAX_AGE]): int,
                }
            ),
            errors=errors,
            description_placeholders={
                "min_max_age": str(MIN_MAX_AGE),
                "max_max_age": str(MAX_MAX_AGE),
            },
        )


def _point_label(point: ForecastPoint, distance: float | None = None) -> str:
    """Return how a forecast point is shown: name, code, elevation, distance."""
    code = point["station"] or (str(point["postcode"]) if point["postcode"] else "")
    elevation = f"{point['elevation']:.0f} m" if point["elevation"] is not None else ""
    return " · ".join(
        part
        for part in (
            f"{point['name']} ({code})" if code else point["name"],
            elevation,
            f"{distance:.1f} km" if distance is not None else "",
        )
        if part
    )


async def _point_options(
    downloads: SharedDownloads,
    postcode: int,
    current: str,
    home_location: tuple[float, float],
) -> tuple[list[SelectOptionDict], str]:
    """Return the forecast points to choose from and the postal code point.

    The first option follows the postal code of the entry; then the points
    around it (around the home of Home Assistant if the postal code has no
    point), the closest first, and the current choice if it is gone.
    """
    points = await downloads.forecast_points()
    home = point_for_postcode(points, postcode)
    options: list[SelectOptionDict] = []
    automatic = _point_label(home) if home else str(postcode)
    options.append(SelectOptionDict(value=AUTOMATIC_POINT, label=f"Auto: {automatic}"))
    latitude, longitude = (
        (home["latitude"], home["longitude"]) if home else home_location
    )
    nearby = [
        (distance, point)
        for distance, point in points_by_distance(points, latitude, longitude)
        if distance <= POINT_CHOICES_RADIUS_KM
    ][:POINT_CHOICES]
    options.extend(
        SelectOptionDict(value=format_point(point), label=_point_label(point, distance))
        for distance, point in nearby
    )
    values = {option["value"] for option in options}
    if current not in values:
        chosen = find_point(points, current)
        label = _point_label(chosen) if chosen else current
        options.append(SelectOptionDict(value=current, label=label))
    return options, automatic


class SolarForecastSubentryFlow(config_entries.ConfigSubentryFlow):
    """Add or change the solar forecast of an entry: its name and point."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.SubentryFlowResult:
        entry = self._get_entry()
        if any(s.subentry_type == SUBENTRY_SOLAR for s in entry.subentries.values()):
            return self.async_abort(reason="already_configured")
        return await self._form(
            "user",
            user_input,
            {
                CONF_NAME: f"{entry.data.get(CONF_FORECAST_NAME) or entry.title} solar",
                CONF_SOLAR_POINT: AUTOMATIC_POINT,
                CONF_CORRECTION: DEFAULT_CORRECTION,
                CONF_SNOW_CLEAR_POWER: DEFAULT_SNOW_CLEAR_POWER,
                CONF_DASHBOARD_DAYS: DEFAULT_DASHBOARD_DAYS,
                CONF_DASHBOARD_FORECAST_DAY: DEFAULT_DASHBOARD_FORECAST_DAY,
                CONF_DASHBOARD_FORECAST_TIME: DEFAULT_DASHBOARD_FORECAST_TIME,
                CONF_TERRAIN_HORIZON: DEFAULT_TERRAIN_HORIZON,
                CONF_MODULE_HEIGHT: DEFAULT_MODULE_HEIGHT,
            },
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.SubentryFlowResult:
        subentry = self._get_reconfigure_subentry()
        return await self._form(
            "reconfigure",
            user_input,
            {
                CONF_NAME: subentry.title,
                CONF_SOLAR_POINT: subentry.data.get(CONF_SOLAR_POINT, AUTOMATIC_POINT),
                CONF_CORRECTION: subentry.data.get(CONF_CORRECTION, DEFAULT_CORRECTION),
                CONF_SNOW_CLEAR_POWER: subentry.data.get(
                    CONF_SNOW_CLEAR_POWER, DEFAULT_SNOW_CLEAR_POWER
                ),
                CONF_DASHBOARD_DAYS: subentry.data.get(
                    CONF_DASHBOARD_DAYS, DEFAULT_DASHBOARD_DAYS
                ),
                CONF_DASHBOARD_FORECAST_DAY: subentry.data.get(
                    CONF_DASHBOARD_FORECAST_DAY, DEFAULT_DASHBOARD_FORECAST_DAY
                ),
                CONF_DASHBOARD_FORECAST_TIME: subentry.data.get(
                    CONF_DASHBOARD_FORECAST_TIME, DEFAULT_DASHBOARD_FORECAST_TIME
                ),
                CONF_TERRAIN_HORIZON: subentry.data.get(
                    CONF_TERRAIN_HORIZON, DEFAULT_TERRAIN_HORIZON
                ),
                CONF_MODULE_HEIGHT: subentry.data.get(
                    CONF_MODULE_HEIGHT, DEFAULT_MODULE_HEIGHT
                ),
                **(
                    {CONF_PRODUCTION_SENSOR: sensor}
                    if (sensor := subentry.data.get(CONF_PRODUCTION_SENSOR))
                    else {}
                ),
            },
        )

    async def _form(
        self,
        step_id: str,
        user_input: dict[str, Any] | None,
        suggested: dict[str, Any],
    ) -> config_entries.SubentryFlowResult:
        entry = self._get_entry()
        downloads = async_get_downloads(self.hass)
        current = str((user_input or suggested)[CONF_SOLAR_POINT])
        try:
            options, automatic = await _point_options(
                downloads,
                int(entry.data[CONF_POSTCODE]),
                current,
                (self.hass.config.latitude, self.hass.config.longitude),
            )
        except (aiohttp.ClientError, TimeoutError) as exc:
            _LOGGER.warning("Cannot download the MeteoSwiss forecast points: %s", exc)
            return self.async_abort(reason="cannot_connect")
        except MeteoSwissFormatError:
            _LOGGER.exception("Cannot read the MeteoSwiss forecast points")
            return self.async_abort(reason="invalid_data")
        errors: dict[str, str] = {}
        if user_input is not None:
            name = str(user_input[CONF_NAME]).strip()
            if not name:
                errors[CONF_NAME] = "empty_name"
            # The selector allows only the known settings.
            correction = str(user_input[CONF_CORRECTION])
            try:
                snow_clear_power = float(
                    user_input.get(CONF_SNOW_CLEAR_POWER, DEFAULT_SNOW_CLEAR_POWER)
                )
            except (TypeError, ValueError):
                snow_clear_power = math.nan
            if not MIN_SNOW_CLEAR_POWER <= snow_clear_power <= MAX_SNOW_CLEAR_POWER:
                errors[CONF_SNOW_CLEAR_POWER] = "snow_clear_power_out_of_range"
            try:
                dashboard_days = float(
                    user_input.get(CONF_DASHBOARD_DAYS, DEFAULT_DASHBOARD_DAYS)
                )
            except (TypeError, ValueError):
                dashboard_days = math.nan
            if (
                not MIN_DASHBOARD_DAYS <= dashboard_days <= MAX_DASHBOARD_DAYS
                or not dashboard_days.is_integer()
            ):
                errors[CONF_DASHBOARD_DAYS] = "dashboard_days_out_of_range"
            try:
                module_height = float(
                    user_input.get(CONF_MODULE_HEIGHT, DEFAULT_MODULE_HEIGHT)
                )
            except (TypeError, ValueError):
                module_height = math.nan
            if not MIN_MODULE_HEIGHT <= module_height <= MAX_MODULE_HEIGHT:
                errors[CONF_MODULE_HEIGHT] = "module_height_out_of_range"
            # The selector allows only the known days.
            forecast_day = str(
                user_input.get(
                    CONF_DASHBOARD_FORECAST_DAY, DEFAULT_DASHBOARD_FORECAST_DAY
                )
            )
            try:
                forecast_time = dashboard_time(
                    str(
                        user_input.get(
                            CONF_DASHBOARD_FORECAST_TIME,
                            DEFAULT_DASHBOARD_FORECAST_TIME,
                        )
                    )
                ).strftime("%H:%M")
            except ValueError:
                forecast_time = ""
                errors[CONF_DASHBOARD_FORECAST_TIME] = "invalid_time"
            if not errors:
                data: dict[str, Any] = {
                    CONF_SOLAR_POINT: current,
                    CONF_CORRECTION: correction,
                    CONF_SNOW_CLEAR_POWER: snow_clear_power,
                    CONF_DASHBOARD_DAYS: int(dashboard_days),
                    CONF_DASHBOARD_FORECAST_DAY: forecast_day,
                    CONF_DASHBOARD_FORECAST_TIME: forecast_time,
                    CONF_TERRAIN_HORIZON: bool(
                        user_input.get(CONF_TERRAIN_HORIZON, DEFAULT_TERRAIN_HORIZON)
                    ),
                    CONF_MODULE_HEIGHT: module_height,
                }
                if sensor := user_input.get(CONF_PRODUCTION_SENSOR):
                    data[CONF_PRODUCTION_SENSOR] = sensor
                if step_id == "user":
                    return self.async_create_entry(title=name, data=data)
                return self.async_update_and_abort(
                    entry, self._get_reconfigure_subentry(), title=name, data=data
                )
            suggested = user_input
        schema = vol.Schema(
            {
                vol.Required(CONF_NAME): TextSelector(),
                vol.Required(CONF_SOLAR_POINT): SelectSelector(
                    SelectSelectorConfig(
                        options=options, mode=SelectSelectorMode.DROPDOWN
                    )
                ),
                vol.Required(
                    CONF_CORRECTION,
                    default=str(suggested.get(CONF_CORRECTION, DEFAULT_CORRECTION)),
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=list(CORRECTIONS),
                        mode=SelectSelectorMode.DROPDOWN,
                        translation_key=CONF_CORRECTION,
                    )
                ),
                vol.Optional(CONF_PRODUCTION_SENSOR): EntitySelector(
                    EntitySelectorConfig(domain="sensor", device_class="energy")
                ),
                vol.Optional(CONF_SNOW_CLEAR_POWER): _number(1, "%"),
                vol.Optional(CONF_DASHBOARD_DAYS): _number(1, "d"),
                vol.Optional(CONF_DASHBOARD_FORECAST_DAY): SelectSelector(
                    SelectSelectorConfig(
                        options=list(DASHBOARD_FORECAST_DAYS),
                        mode=SelectSelectorMode.DROPDOWN,
                        translation_key=CONF_DASHBOARD_FORECAST_DAY,
                    )
                ),
                vol.Optional(CONF_DASHBOARD_FORECAST_TIME): TimeSelector(),
                vol.Optional(CONF_TERRAIN_HORIZON): BooleanSelector(),
                vol.Optional(CONF_MODULE_HEIGHT): _number(0.5, "m"),
            }
        )
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
            description_placeholders={
                "automatic": automatic,
                "min_snow_clear_power": str(MIN_SNOW_CLEAR_POWER),
                "max_snow_clear_power": str(MAX_SNOW_CLEAR_POWER),
                "min_dashboard_days": str(MIN_DASHBOARD_DAYS),
                "max_dashboard_days": str(MAX_DASHBOARD_DAYS),
                "min_module_height": f"{MIN_MODULE_HEIGHT:g}",
                "max_module_height": f"{MAX_MODULE_HEIGHT:g}",
            },
        )


def _number(step: float, unit: str | None = None) -> NumberSelector:
    """Return a number field; the flow checks the limits to name the field."""
    config = NumberSelectorConfig(step=step, mode=NumberSelectorMode.BOX)
    if unit:
        config["unit_of_measurement"] = unit
    return NumberSelector(config)


PV_PLANE_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_NAME): TextSelector(),
        vol.Required(CONF_PEAK_POWER): vol.All(vol.Coerce(float)),
        vol.Required(CONF_TILT): vol.All(vol.Coerce(float)),
        vol.Required(CONF_AZIMUTH): vol.All(vol.Coerce(float)),
        vol.Required(CONF_PERFORMANCE_RATIO): vol.All(vol.Coerce(float)),
        vol.Required(CONF_TEMPERATURE_CORRECTION): BooleanSelector(),
    }
)

# Limits of the settings of a PV plane: field, minimum, maximum, error.
PV_PLANE_LIMITS = (
    (CONF_PEAK_POWER, MIN_PEAK_POWER, MAX_PEAK_POWER, "peak_power_out_of_range"),
    (CONF_TILT, MIN_TILT, MAX_TILT, "tilt_out_of_range"),
    (CONF_AZIMUTH, MIN_AZIMUTH, MAX_AZIMUTH, "azimuth_out_of_range"),
    (
        CONF_PERFORMANCE_RATIO,
        MIN_PERFORMANCE_RATIO,
        MAX_PERFORMANCE_RATIO,
        "performance_ratio_out_of_range",
    ),
)


def _pv_plane_form_schema() -> vol.Schema:
    """Return the form of a PV plane, with the selectors the frontend shows."""
    return vol.Schema(
        {
            vol.Required(CONF_NAME): TextSelector(),
            vol.Required(CONF_PEAK_POWER): _number(0.01, "kWp"),
            vol.Required(CONF_TILT): _number(1, "°"),
            vol.Required(CONF_AZIMUTH): _number(1, "°"),
            vol.Required(CONF_PERFORMANCE_RATIO): _number(0.01),
            vol.Required(CONF_TEMPERATURE_CORRECTION): BooleanSelector(),
        }
    )


class PVPlaneSubentryFlow(config_entries.ConfigSubentryFlow):
    """Add or change a PV plane: peak power, orientation and losses."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.SubentryFlowResult:
        planes = [
            s
            for s in self._get_entry().subentries.values()
            if s.subentry_type == SUBENTRY_PV_PLANE
        ]
        if len(planes) >= MAX_PV_PLANES:
            return self.async_abort(
                reason="too_many_planes",
                description_placeholders={"max_planes": str(MAX_PV_PLANES)},
            )
        return self._form(
            "user",
            user_input,
            {
                CONF_NAME: f"PV {len(planes) + 1}",
                CONF_TILT: DEFAULT_TILT,
                CONF_AZIMUTH: DEFAULT_AZIMUTH,
                CONF_PERFORMANCE_RATIO: DEFAULT_PERFORMANCE_RATIO,
                CONF_TEMPERATURE_CORRECTION: False,
            },
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.SubentryFlowResult:
        subentry = self._get_reconfigure_subentry()
        return self._form(
            "reconfigure", user_input, {CONF_NAME: subentry.title, **subentry.data}
        )

    def _form(
        self,
        step_id: str,
        user_input: dict[str, Any] | None,
        suggested: dict[str, Any],
    ) -> config_entries.SubentryFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            values = PV_PLANE_SCHEMA(user_input)
            name = str(values.pop(CONF_NAME)).strip()
            if not name:
                errors[CONF_NAME] = "empty_name"
            own = self._reconfigure_subentry_id if step_id == "reconfigure" else None
            if any(
                s.title.strip().casefold() == name.casefold()
                for s in self._get_entry().subentries.values()
                if s.subentry_type == SUBENTRY_PV_PLANE and s.subentry_id != own
            ):
                errors[CONF_NAME] = "name_taken"
            for field, minimum, maximum, error in PV_PLANE_LIMITS:
                if not minimum <= values[field] <= maximum:
                    errors[field] = error
            if not errors:
                if step_id == "user":
                    return self.async_create_entry(title=name, data=values)
                return self.async_update_and_abort(
                    self._get_entry(),
                    self._get_reconfigure_subentry(),
                    title=name,
                    data=values,
                )
            suggested = user_input
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(
                _pv_plane_form_schema(), suggested
            ),
            errors=errors,
            description_placeholders={
                "max_planes": str(MAX_PV_PLANES),
                "min_peak_power": f"{MIN_PEAK_POWER:g}",
                "max_peak_power": f"{MAX_PEAK_POWER:g}",
                "min_performance_ratio": f"{MIN_PERFORMANCE_RATIO:g}",
                "max_performance_ratio": f"{MAX_PERFORMANCE_RATIO:g}",
            },
        )


def _pollen_station_options(
    stations: list[PollenStation], home: tuple[float, float]
) -> list[SelectOptionDict]:
    """Return the pollen stations, the closest to the home first."""

    def distance(station: PollenStation) -> float:
        meters = location.distance(
            home[0], home[1], station["latitude"], station["longitude"]
        )
        return meters if meters is not None else math.inf

    return [
        SelectOptionDict(
            value=station["code"],
            label=f"{station['name']} ({station['canton']}), "
            f"{distance(station) / 1000:.0f} km",
        )
        for station in sorted(stations, key=distance)
    ]


class PollenSubentryFlow(config_entries.ConfigSubentryFlow):
    """Add or change the pollen station of an entry."""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.SubentryFlowResult:
        entry = self._get_entry()
        if any(s.subentry_type == SUBENTRY_POLLEN for s in entry.subentries.values()):
            return self.async_abort(reason="already_configured")
        return await self._form("user", user_input, None)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.SubentryFlowResult:
        subentry = self._get_reconfigure_subentry()
        return await self._form(
            "reconfigure",
            user_input,
            {
                CONF_NAME: subentry.title,
                CONF_POLLEN_STATION: subentry.data[CONF_POLLEN_STATION],
            },
        )

    async def _form(
        self,
        step_id: str,
        user_input: dict[str, Any] | None,
        suggested: dict[str, Any] | None,
    ) -> config_entries.SubentryFlowResult:
        try:
            stations = await async_get_downloads(self.hass).pollen_stations()
        except (aiohttp.ClientError, TimeoutError) as exc:
            _LOGGER.warning("Cannot download the MeteoSwiss pollen stations: %s", exc)
            return self.async_abort(reason="cannot_connect")
        except MeteoSwissFormatError:
            _LOGGER.exception("Cannot read the MeteoSwiss pollen stations")
            return self.async_abort(reason="invalid_data")
        if not stations:
            return self.async_abort(reason="invalid_data")
        options = _pollen_station_options(
            stations, (self.hass.config.latitude, self.hass.config.longitude)
        )
        names = {s["code"]: s["name"] for s in stations}
        errors: dict[str, str] = {}
        if user_input is not None:
            name = str(user_input[CONF_NAME]).strip()
            station = str(user_input[CONF_POLLEN_STATION])
            if not name:
                errors[CONF_NAME] = "empty_name"
            if station not in names:
                errors[CONF_POLLEN_STATION] = "unknown_station"
            if not errors:
                data = {CONF_POLLEN_STATION: station}
                if step_id == "user":
                    return self.async_create_entry(title=name, data=data)
                return self.async_update_and_abort(
                    self._get_entry(),
                    self._get_reconfigure_subentry(),
                    title=name,
                    data=data,
                )
            suggested = user_input
        if suggested is None:
            closest = options[0]["value"]
            suggested = {
                CONF_NAME: f"Pollen {names[closest]}",
                CONF_POLLEN_STATION: closest,
            }
        schema = vol.Schema(
            {
                vol.Required(CONF_NAME): TextSelector(),
                vol.Required(CONF_POLLEN_STATION): SelectSelector(
                    SelectSelectorConfig(
                        options=options, mode=SelectSelectorMode.DROPDOWN
                    )
                ),
            }
        )
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
        )
