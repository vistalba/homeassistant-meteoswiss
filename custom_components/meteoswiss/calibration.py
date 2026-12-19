"""Comparison of the PV production with the measured radiation (beta).

No I/O and nothing of Home Assistant: functions of records and numbers.

With a sensor of the produced energy, each hour of the records has the
energy produced and the global radiation measured at the weather station.
From the measured radiation, the planes as configured give the energy
expected; the plant factor is the energy produced over that expected, in
the hours both are known of the last COMPARISON_DAYS days.

The energy forecast error compares the energy each run forecast for a
day, as recorded, with the energy produced that day, for the days with
every sunny hour produced.  It shows what
the weather station cannot see: shade, snow, soiling, ageing, or a
performance ratio set too high or too low.  Without temperatures of the
past, the expected energy is without the loss of hot cells.

With a sensor of the production, the correction learns from it: a
sample of a day is the energy produced over the energy a run forecast,
uncorrected.  This holds the local weather, which the station may not
see, and what the model of the planes misses.  Days without the
production of every sunny hour, and runs recorded without energy, give
samples of the station instead.

Snow on the modules lowers the production for a reason the weather
forecast does not hold.  From a day with snow (measured or forecast, see
DayRecord.snowy) on, until the system produces again at least
SNOW_CLEAR_SHARE of its usual plant factor, the days learn from the
station too.  Days without snow always learn from the production, also
when it is low: that is the local weather.
"""

from __future__ import annotations

import statistics
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta, tzinfo

from .const import DEFAULT_SNOW_CLEAR_POWER
from .correction import (
    ERROR_DAYS,
    MIN_HOUR_VALUES,
    MORNING,
    PRODUCTION,
    STATION,
    DayRecord,
    ForecastError,
    Sample,
    error_of,
)
from .solar import (
    Horizon,
    PVPlane,
    diffuse_share,
    hour_energy,
    plane_irradiance,
    sun_position,
    sun_share,
)

COMPARISON_DAYS = 30
# Energy expected (Wh) below which no factor is given: night and fog
# hours alone say little.
MIN_EXPECTED = 1000.0
# Share of the usual plant factor (the median of the days without snow
# of the last COMPARISON_DAYS days, else 1) from which the modules of a
# day are free of snow.  Relative: the plant factor of a system is far
# from 1 when the station sees other weather or the planes are set up
# too high or too low.
SNOW_CLEAR_SHARE = 0.5
# Days after the last snow a cover ends without either: a long fog, with
# too little expected for a plant factor, must not cover a whole winter.
SNOW_MAX_DAYS = 14


@dataclass(frozen=True)
class PlantComparison:
    """Produced and expected energy of the last days."""

    days: int
    hours: int
    produced: float  # Wh
    expected: float  # Wh

    @property
    def factor(self) -> float | None:
        """Return produced / expected, None with too little expected."""
        if self.expected < MIN_EXPECTED:
            return None
        return round(self.produced / self.expected, 3)


@dataclass(frozen=True)
class Plant:
    """The PV planes and their place, to compare production with."""

    planes: tuple[PVPlane, ...]
    latitude: float
    longitude: float
    # Mean power of an hour, as a share of the peak power of the planes,
    # that modules under snow cannot give (see snow_days).
    snow_clear_power: float = DEFAULT_SNOW_CLEAR_POWER / 100
    # The terrain horizon of the home (horizon.py), None without.
    horizon: Horizon | None = None


def expected_energy(
    planes: Iterable[PVPlane],
    global_radiation: float,
    start: datetime,
    latitude: float,
    longitude: float,
    horizon: Horizon | None = None,
) -> float:
    """Return the energy in Wh the planes give in an hour of a measured radiation.

    start is the start of the hour (UTC); the sun is taken at its middle.
    The terrain horizon of the home hides the sun.
    """
    elevation, sun_azimuth = sun_position(
        start + timedelta(minutes=30), latitude, longitude
    )
    diffuse = global_radiation * diffuse_share(
        global_radiation, elevation, start.timetuple().tm_yday
    )
    share = sun_share(start, latitude, longitude, horizon)
    total = 0.0
    for plane in planes:
        irradiance = plane_irradiance(
            global_radiation,
            diffuse,
            elevation,
            sun_azimuth,
            plane.tilt,
            plane.azimuth,
            start.timetuple().tm_yday,
            share,
        )
        # The plane as configured, without temperature.
        total += hour_energy(plane, irradiance)
    return total


def _compare(
    record: DayRecord,
    planes: list[PVPlane],
    latitude: float,
    longitude: float,
    horizon: Horizon | None = None,
) -> tuple[int, float, float]:
    """Return the hours, produced and expected energy of a day.

    Only hours with the production and at least MIN_HOUR_VALUES
    measurements count.
    """
    hours = 0
    produced = expected = 0.0
    for start, energy in record.production.items():
        values = record.measured.get(start)
        if values is None or values[1] < MIN_HOUR_VALUES:
            continue
        produced += energy
        expected += expected_energy(
            planes, values[0] / values[1], start, latitude, longitude, horizon
        )
        hours += 1
    return hours, produced, expected


def plant_comparison(
    records: Iterable[DayRecord],
    planes: Mapping[str, PVPlane] | Iterable[PVPlane],
    latitude: float,
    longitude: float,
    today: date,
    horizon: Horizon | None = None,
) -> PlantComparison:
    """Return the produced and the expected energy of the last days.

    Only hours with the production and at least MIN_HOUR_VALUES
    measurements count; the day in progress does not.
    """
    plane_list = list(planes.values() if isinstance(planes, Mapping) else planes)
    first = today - timedelta(days=COMPARISON_DAYS)
    days: set[date] = set()
    hours = 0
    produced = expected = 0.0
    for record in records:
        if not first <= record.day < today or not plane_list:
            continue
        day_hours, day_produced, day_expected = _compare(
            record, plane_list, latitude, longitude, horizon
        )
        if day_hours:
            days.add(record.day)
        hours += day_hours
        produced += day_produced
        expected += day_expected
    return PlantComparison(len(days), hours, round(produced, 1), round(expected, 1))


def day_factor(record: DayRecord, plant: Plant) -> float | None:
    """Return the plant factor of a day, None with too little expected."""
    hours, produced, expected = _compare(
        record, list(plant.planes), plant.latitude, plant.longitude, plant.horizon
    )
    return PlantComparison(1, hours, produced, expected).factor


def snow_days(records: Iterable[DayRecord], plant: Plant) -> set[date]:
    """Return the days snow may have lowered the production on.

    A day is covered when snow fell on it or the day before, or the day
    before was covered; a covered day counts unless its plant factor is
    at least SNOW_CLEAR_SHARE of the usual one, which ends the cover.  So
    does an hour of at least the plant's snow_clear_power of the peak
    power, after its day: the snow slid off, but the day may have begun
    covered.  A cover
    ends at the latest SNOW_MAX_DAYS after the last snow.
    """
    peak = plant.snow_clear_power * sum(p.peak_power for p in plant.planes) * 1000
    ordered = sorted(records, key=lambda r: r.day)
    factors: dict[date, float | None] = {}

    def factor_of(record: DayRecord) -> float | None:
        if record.day not in factors:
            factors[record.day] = day_factor(record, plant)
        return factors[record.day]

    result: set[date] = set()
    covered = False
    last_snow: date | None = None
    for index, record in enumerate(ordered):
        if record.snowy():
            last_snow = record.day
        since = None if last_snow is None else (record.day - last_snow).days
        if since is None or since > SNOW_MAX_DAYS:
            covered = False
        if since is not None and since <= 1 or covered:
            first = record.day - timedelta(days=COMPARISON_DAYS)
            usual = [
                factor
                for earlier in ordered[:index]
                if earlier.day >= first
                and earlier.day not in result
                and not earlier.snowy()
                and (factor := factor_of(earlier)) is not None
            ]
            limit = SNOW_CLEAR_SHARE * (statistics.median(usual) if usual else 1.0)
            factor = factor_of(record)
            free = factor is not None and factor >= limit
            if not free:
                result.add(record.day)
            covered = not free and max(record.production.values(), default=0.0) < peak
    return result


def produced_total(record: DayRecord) -> float | None:
    """Return the energy produced on a day (Wh), None if an hour is missing.

    Every hour a forecast expected sun in must have its production.
    """
    if not record.sunny or not record.sunny <= set(record.production):
        return None
    return sum(record.production.values())


def energy_error(
    records: Iterable[DayRecord], zone: tzinfo, today: date, lead: str = MORNING
) -> ForecastError:
    """Return the error of the energy forecasts of a lead of the last days."""
    first = today - timedelta(days=ERROR_DAYS)
    chosen: list[Sample] = []
    for record in records:
        if not first <= record.day < today:
            continue
        produced = produced_total(record)
        if produced is None:
            continue
        chosen.extend(
            Sample(
                record.day,
                forecast.lead,
                forecast.forecast.day_class,
                forecast.energy,
                produced,
                forecast.factor,
                forecast.share,
            )
            for forecast in record.lead_forecasts(zone)
            if forecast.lead == lead and forecast.energy
        )
    return error_of(chosen)


# Days the accuracy of the dashboard forecast is computed over.
ACCURACY_DAYS = (7, 30)


@dataclass(frozen=True)
class DashboardAccuracy:
    """How well the forecast of the energy dashboard met the production."""

    days: int
    # Energy forecast and produced on those days, in Wh.
    forecast: float
    produced: float
    # (forecast - produced) / produced, in %: above 0 the forecast was
    # too high.
    bias: float | None
    # Sum of the daily absolute errors / produced, in %.
    error: float | None


def dashboard_accuracy(
    records: Iterable[DayRecord], today: date, days: int, excluded: set[date]
) -> DashboardAccuracy:
    """Return the accuracy of the dashboard forecast of the last days.

    Compares the forecast the energy dashboard showed for each day, kept
    as it was taken, with the production of the day.  Days without it,
    without the production of every hour with sun, and the excluded days
    (snow on the modules, see snow_days) are left out.
    """
    first = today - timedelta(days=days)
    count = 0
    forecast_sum = produced_sum = error_sum = 0.0
    for record in records:
        if (
            not first <= record.day < today
            or record.day in excluded
            or record.dashboard is None
        ):
            continue
        produced = produced_total(record)
        if produced is None:
            continue
        forecast = sum(record.dashboard.energy.values())
        count += 1
        forecast_sum += forecast
        produced_sum += produced
        error_sum += abs(forecast - produced)
    if produced_sum <= 0:
        return DashboardAccuracy(count, forecast_sum, produced_sum, None, None)
    return DashboardAccuracy(
        days=count,
        forecast=forecast_sum,
        produced=produced_sum,
        bias=round(100 * (forecast_sum - produced_sum) / produced_sum, 1),
        error=round(100 * error_sum / produced_sum, 1),
    )


def learning_samples(
    records: Iterable[DayRecord], zone: tzinfo, plant: Plant | None = None
) -> list[Sample]:
    """Return the samples the correction learns from.

    With a plant, a lead's sample of a day with every sunny hour produced
    compares the production with the energy forecast; else, for runs
    recorded without energy, and on days of snow (snow_days), the
    measured with the forecast radiation.
    """
    result: list[Sample] = []
    record_list = list(records)
    learn = plant is not None and bool(plant.planes)
    snow = snow_days(record_list, plant) if plant and learn else set()
    for record in record_list:
        produced = produced_total(record) if learn and record.day not in snow else None
        measured = record.measured_total()
        for lead in record.lead_forecasts(zone):
            if produced is not None and lead.energy:
                forecast, actual, source = lead.energy, produced, PRODUCTION
            elif measured is not None:
                forecast, actual, source = lead.forecast.total, measured, STATION
            else:
                continue
            result.append(
                Sample(
                    record.day,
                    lead.lead,
                    lead.forecast.day_class,
                    forecast,
                    actual,
                    lead.factor,
                    lead.share,
                    source,
                )
            )
    return result
