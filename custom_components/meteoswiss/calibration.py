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
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, tzinfo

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
from .solar import PVPlane, diffuse_share, hour_energy, plane_irradiance, sun_position

COMPARISON_DAYS = 30
# Energy expected (Wh) below which no factor is given: night and fog
# hours alone say little.
MIN_EXPECTED = 1000.0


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


def expected_energy(
    planes: Iterable[PVPlane],
    global_radiation: float,
    start: datetime,
    latitude: float,
    longitude: float,
) -> float:
    """Return the energy in Wh the planes give in an hour of a measured radiation.

    start is the start of the hour (UTC); the sun is taken at its middle.
    """
    elevation, sun_azimuth = sun_position(
        start + timedelta(minutes=30), latitude, longitude
    )
    diffuse = global_radiation * diffuse_share(
        global_radiation, elevation, start.timetuple().tm_yday
    )
    total = 0.0
    for plane in planes:
        irradiance = plane_irradiance(
            global_radiation, diffuse, elevation, sun_azimuth, plane.tilt, plane.azimuth
        )
        # The plane as configured, without a correction learned from it.
        total += hour_energy(replace(plane, correction=1.0), irradiance)
    return total


def plant_comparison(
    records: Iterable[DayRecord],
    planes: Mapping[str, PVPlane] | Iterable[PVPlane],
    latitude: float,
    longitude: float,
    today: date,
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
        for start, energy in record.production.items():
            values = record.measured.get(start)
            if values is None or values[1] < MIN_HOUR_VALUES:
                continue
            produced += energy
            expected += expected_energy(
                plane_list, values[0] / values[1], start, latitude, longitude
            )
            hours += 1
            days.add(record.day)
    return PlantComparison(len(days), hours, round(produced, 1), round(expected, 1))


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


def learning_samples(
    records: Iterable[DayRecord], zone: tzinfo, plant: Plant | None = None
) -> list[Sample]:
    """Return the samples the correction learns from.

    With a plant, a lead's sample of a day with every sunny hour produced
    compares the production with the energy forecast; else, or for runs
    recorded without energy, the measured with the forecast radiation.
    """
    result: list[Sample] = []
    for record in records:
        produced = produced_total(record) if plant and plant.planes else None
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
