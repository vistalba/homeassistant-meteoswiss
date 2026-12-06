"""Correction of the solar forecast by the weather situation (beta).

No I/O and nothing of Home Assistant: functions of records, numbers and
times.

The radiation forecast of MeteoSwiss has errors that depend on the
weather: under fog or low stratus it often expects far too much sun, on
clear days it is close.  The integration records, for each local day,

- the forecast of the day as it was known the evening before ("ahead",
  from 18:00) and in the morning ("morning", from 07:00), with the weather
  symbol of the day and the factor then applied, and
- the global radiation measured by the weather station of the entry.

Each complete day gives a sample: the ratio of the measured to the
forecast radiation of the day, of a lead and a class of weather.  For a
day to forecast, the samples of the same lead and class are weighted by
the distance in the year (a Gaussian of 30 days, across New Year) and by
their age (the weight halves every 2.5 years).  The factor is a weighted
quantile of the ratios: the median (expected), the 30 % quantile
(cautious) or the 10 % quantile (pessimistic).  With few samples it is
drawn towards 1: by n / (n + 8), n the sum of the weights, the effective
number of days (a sample of the same day of the year counts as one, an
older or more distant one less).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from .solar import Radiation, sun_position

# Classes of weather of a day.
FOG = "fog"
OVERCAST = "overcast"
MIXED = "mixed"
SUNNY = "sunny"
CLASSES = (FOG, OVERCAST, MIXED, SUNNY)

# Leads: how long before the day its forecast was taken.
AHEAD = "ahead"
MORNING = "morning"
LEADS = (AHEAD, MORNING)
# Local hours from which the forecast of a lead is taken, and until which
# it may be taken late (after a restart): the evening before, the morning.
AHEAD_HOURS = (18, 24)
MORNING_HOURS = (7, 9)

# Settings of the correction and their quantiles.
CORRECTION_OFF = "off"
CORRECTION_EXPECTED = "expected"
CORRECTION_CAUTIOUS = "cautious"
CORRECTION_PESSIMISTIC = "pessimistic"
QUANTILES = {
    CORRECTION_EXPECTED: 0.5,
    CORRECTION_CAUTIOUS: 0.3,
    CORRECTION_PESSIMISTIC: 0.1,
}
CORRECTIONS = (CORRECTION_OFF, *QUANTILES)
DEFAULT_CORRECTION = CORRECTION_CAUTIOUS

# Weather symbols of MeteoSwiss for fog and low stratus, day and night.
FOG_ICONS = frozenset({27, 28, 127, 128})
# Clearness of the forecast day: global radiation / clear-sky radiation.
OVERCAST_BELOW = 0.35
SUNNY_FROM = 0.65

SEASON_SIGMA_DAYS = 30.0
AGE_HALF_LIFE_YEARS = 2.5
SHRINK_DAYS = 8.0
MIN_FACTOR = 0.1
MAX_FACTOR = 1.5
# Days with less forecast radiation (Wh/m²) give no sample: a ratio of
# tiny numbers says nothing.
MIN_FORECAST = 100.0
# Measurements an hour needs (of six) to count as measured.
MIN_HOUR_VALUES = 2
# Days kept: ten years.
KEEP_DAYS = 3653
# Days of the forecast error.
ERROR_DAYS = 30

YEAR_DAYS = 365.25


def clear_sky(elevation: float) -> float:
    """Return the global radiation of a clear sky in W/m² (Haurwitz)."""
    if elevation <= 0:
        return 0.0
    sine = math.sin(math.radians(elevation))
    return 1098.0 * sine * math.exp(-0.057 / sine)


def classify(
    icon: int | None,
    hours: Mapping[datetime, Radiation],
    latitude: float,
    longitude: float,
) -> str:
    """Return the class of weather of a day from its forecast."""
    if icon in FOG_ICONS:
        return FOG
    forecast = clear = 0.0
    for start, hour in hours.items():
        elevation, _ = sun_position(start + timedelta(minutes=30), latitude, longitude)
        clear += clear_sky(elevation)
        forecast += hour.global_radiation or 0.0
    if clear <= 0:
        return MIXED
    clearness = forecast / clear
    if clearness < OVERCAST_BELOW:
        return OVERCAST
    if clearness >= SUNNY_FROM:
        return SUNNY
    return MIXED


@dataclass
class Snapshot:
    """The forecast of a day as it was known at a time."""

    taken_at: datetime
    run: datetime
    icon: int | None
    day_class: str
    # The factor applied then; 1 without correction.
    factor: float
    # Global radiation (W/m², mean of the hour) by the start of the hour.
    hours: dict[datetime, float]

    @property
    def total(self) -> float:
        """Return the forecast radiation of the day in Wh/m²."""
        return sum(self.hours.values())


@dataclass
class DayRecord:
    """What is known of a local day: forecasts, measurements, production."""

    day: date
    station: str | None = None
    snapshots: dict[str, Snapshot] = field(default_factory=dict)
    # Sum and number of the ten-minute measurements, by the start of the hour.
    measured: dict[datetime, list[float]] = field(default_factory=dict)
    # Produced energy in Wh by the start of the hour.
    production: dict[datetime, float] = field(default_factory=dict)

    def measured_total(self) -> float | None:
        """Return the measured radiation of the day in Wh/m², None if incomplete.

        Every hour the forecasts expected sun in must be measured.
        """
        if not self.snapshots:
            return None
        needed = {
            start
            for snapshot in self.snapshots.values()
            for start, value in snapshot.hours.items()
            if value > 0
        }
        for start in needed:
            values = self.measured.get(start)
            if values is None or values[1] < MIN_HOUR_VALUES:
                return None
        return sum(total / count for total, count in self.measured.values() if count)

    def as_dict(self) -> dict[str, Any]:
        """Return the record as JSON data."""
        return {
            "day": self.day.isoformat(),
            "station": self.station,
            "snapshots": {
                lead: {
                    "taken_at": s.taken_at.isoformat(),
                    "run": s.run.isoformat(),
                    "icon": s.icon,
                    "class": s.day_class,
                    "factor": s.factor,
                    "hours": {k.isoformat(): v for k, v in s.hours.items()},
                }
                for lead, s in self.snapshots.items()
            },
            "measured": {k.isoformat(): v for k, v in self.measured.items()},
            "production": {k.isoformat(): v for k, v in self.production.items()},
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> DayRecord:
        """Return a record from JSON data; raises on invalid data."""
        return cls(
            day=date.fromisoformat(data["day"]),
            station=data.get("station"),
            snapshots={
                str(lead): Snapshot(
                    taken_at=datetime.fromisoformat(s["taken_at"]),
                    run=datetime.fromisoformat(s["run"]),
                    icon=None if s["icon"] is None else int(s["icon"]),
                    day_class=str(s["class"]),
                    factor=float(s["factor"]),
                    hours={
                        datetime.fromisoformat(k): float(v)
                        for k, v in s["hours"].items()
                    },
                )
                for lead, s in data.get("snapshots", {}).items()
            },
            measured={
                datetime.fromisoformat(k): [float(v[0]), float(v[1])]
                for k, v in data.get("measured", {}).items()
            },
            production={
                datetime.fromisoformat(k): float(v)
                for k, v in data.get("production", {}).items()
            },
        )


@dataclass(frozen=True)
class Sample:
    """The error of the forecast of one day and lead."""

    day: date
    lead: str
    day_class: str
    forecast: float  # Wh/m²
    measured: float  # Wh/m²
    # The factor applied when the forecast was taken.
    factor: float

    @property
    def ratio(self) -> float:
        """Return measured / forecast."""
        return self.measured / self.forecast


def samples(records: Iterable[DayRecord]) -> list[Sample]:
    """Return the samples of the complete days of the records."""
    result: list[Sample] = []
    for record in records:
        measured = record.measured_total()
        if measured is None:
            continue
        for lead, snapshot in record.snapshots.items():
            if snapshot.total < MIN_FORECAST:
                continue
            result.append(
                Sample(
                    record.day,
                    lead,
                    snapshot.day_class,
                    snapshot.total,
                    measured,
                    snapshot.factor,
                )
            )
    return result


def weight(sample_day: date, day: date, today: date) -> float:
    """Return the weight of a sample for a day: same season, recent."""
    days = abs(sample_day.timetuple().tm_yday - day.timetuple().tm_yday)
    distance = min(float(days), YEAR_DAYS - days)
    age_years = max((today - sample_day).days, 0) / YEAR_DAYS
    season = math.exp(-0.5 * (distance / SEASON_SIGMA_DAYS) ** 2)
    return float(season * 0.5 ** (age_years / AGE_HALF_LIFE_YEARS))


def weighted_quantile(values: list[float], weights: list[float], q: float) -> float:
    """Return the quantile q of weighted values (interpolated, midpoints)."""
    pairs = sorted((v, w) for v, w in zip(values, weights, strict=True) if w > 0)
    if not pairs:
        raise ValueError("no weights")
    total = sum(w for _, w in pairs)
    positions: list[float] = []
    cumulative = 0.0
    for _, w in pairs:
        positions.append((cumulative + w / 2) / total)
        cumulative += w
    if q <= positions[0]:
        return pairs[0][0]
    for index in range(1, len(pairs)):
        if q <= positions[index]:
            low, high = positions[index - 1], positions[index]
            share = (q - low) / (high - low)
            return pairs[index - 1][0] + share * (pairs[index][0] - pairs[index - 1][0])
    return pairs[-1][0]


@dataclass(frozen=True)
class Factor:
    """The correction of a day."""

    value: float
    day_class: str
    lead: str
    # The weighted quantiles, drawn towards 1.
    quantiles: dict[str, float]
    effective_days: float
    days: int


def _shrink(ratio: float, effective_days: float) -> float:
    share = effective_days / (effective_days + SHRINK_DAYS)
    return min(max(1 + share * (ratio - 1), MIN_FACTOR), MAX_FACTOR)


def correction_factor(
    all_samples: Iterable[Sample],
    day: date,
    today: date,
    day_class: str,
    lead: str,
    correction: str,
) -> Factor:
    """Return the factor for the forecast of a day of a class and lead."""
    chosen = [
        s
        for s in all_samples
        if s.lead == lead and s.day_class == day_class and s.day < today
    ]
    weights = [weight(s.day, day, today) for s in chosen]
    total = sum(weights)
    if total <= 0:
        quantiles = {name: 1.0 for name in QUANTILES}
        effective = 0.0
    else:
        # Not (Σw)² / Σw²: samples of another season, all with tiny
        # weights, must not count as many days.
        effective = total
        ratios = [s.ratio for s in chosen]
        quantiles = {
            name: round(_shrink(weighted_quantile(ratios, weights, q), effective), 3)
            for name, q in QUANTILES.items()
        }
    return Factor(
        value=quantiles.get(correction, 1.0),
        day_class=day_class,
        lead=lead,
        quantiles=quantiles,
        effective_days=round(effective, 1),
        days=len(chosen),
    )


@dataclass(frozen=True)
class ForecastError:
    """How well the forecasts of the last days of a lead met the measurement."""

    days: int
    # Sum of the absolute errors / sum of the measured radiation, in %.
    raw_error: float | None
    corrected_error: float | None
    # Share of the days with at least the corrected forecast measured, in %.
    reached: float | None


def forecast_error(
    all_samples: Iterable[Sample], today: date, lead: str = MORNING
) -> ForecastError:
    """Return the error of the forecasts of the last ERROR_DAYS days."""
    first = today - timedelta(days=ERROR_DAYS)
    chosen = [s for s in all_samples if s.lead == lead and first <= s.day < today]
    measured = sum(s.measured for s in chosen)
    if not chosen or measured <= 0:
        return ForecastError(len(chosen), None, None, None)
    raw = sum(abs(s.forecast - s.measured) for s in chosen)
    corrected = sum(abs(s.forecast * s.factor - s.measured) for s in chosen)
    reached = sum(1 for s in chosen if s.measured >= s.forecast * s.factor)
    return ForecastError(
        days=len(chosen),
        raw_error=round(100 * raw / measured, 1),
        corrected_error=round(100 * corrected / measured, 1),
        reached=round(100 * reached / len(chosen), 1),
    )


def due_lead(day: date, local_now: datetime) -> str | None:
    """Return the lead whose forecast of a day is to be taken now, if any."""
    today = local_now.date()
    if day == today + timedelta(days=1) and AHEAD_HOURS[0] <= local_now.hour:
        return AHEAD
    if day == today and MORNING_HOURS[0] <= local_now.hour < MORNING_HOURS[1]:
        return MORNING
    return None


def lead_of(day: date, local_now: datetime) -> str:
    """Return the lead whose factor applies to the forecast of a day now."""
    today = local_now.date()
    if day < today or (day == today and local_now.hour >= MORNING_HOURS[0]):
        return MORNING
    return AHEAD


def measurement_hour(measured: datetime) -> datetime:
    """Return the start of the hour of a ten-minute measurement.

    A measurement is the mean of the ten minutes before its time: the one
    of 11:00 belongs to the hour from 10:00.
    """
    start = measured - timedelta(minutes=10)
    return start.replace(minute=0, second=0, microsecond=0)
