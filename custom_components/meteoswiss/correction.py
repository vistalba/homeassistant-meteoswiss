"""Correction of the solar forecast by the weather situation (beta).

No I/O and nothing of Home Assistant: functions of records, numbers and
times.

The radiation forecast of MeteoSwiss has errors that depend on the
weather: under fog or low stratus it often expects far too much sun, on
clear days it is close; and a forecast made days ahead errs more than
one of the same morning.  The integration records, for each local day,

- every forecast run of the last 48 hours before the day and of the day
  itself: the forecast radiation of the day, its low cloud cover, the
  share of fog symbols, its weather class and the factor then applied;
- the forecast hour by hour as it was the evening before and in the
  morning (profiles, for later analyses);
- the global radiation measured by the weather station of the entry;
- snow: the precipitation the station measured at temperatures of snow,
  and the hours of the day with snow symbols in the last run recorded.

After RUNS_KEEP_DAYS days the runs of a day are reduced to what the
samples need: per lead and class their medians and their share.

Each complete day gives samples: the ratio of the measured to the
forecast radiation of the day (or, with a sensor of the production, of
the produced to the forecast energy, see calibration.py), for a lead
(how long before the day the run was made) and a weather class.  A day
gives at most one sample per lead and class, the median of its runs,
weighted by the share of the runs of the lead in that class: each day
counts once per lead.

For a day to forecast, the samples of the lead and the class of the run
shown are weighted by the distance in the year (a Gaussian of 30 days,
across New Year) and by their age (the weight halves every 2.5 years).
The factor is a weighted quantile of the ratios: the median (expected),
the 30 % quantile (cautious) or the 10 % quantile (pessimistic).  With
few samples it is drawn towards 1: by n / (n + 8), n the sum of the
weights, the effective number of days (a sample of the same day of the
year counts as one, an older or more distant one less).
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import Any

from .const import CODE_TO_CONDITION_MAP, Condition
from .solar import Radiation, sun_position

# What the forecast of a sample is compared with.
STATION = "station"  # The radiation measured at the weather station.
PRODUCTION = "production"  # The energy the PV system produced.

# Classes of weather of a day.
FOG = "fog"
OVERCAST = "overcast"
MIXED = "mixed"
SUNNY = "sunny"
CLASSES = (FOG, OVERCAST, MIXED, SUNNY)

# Leads: when the run was made, relative to the local midnight that
# starts the day.
DAYS_AHEAD = "days_ahead"  # 24 hours or more before.
DAY_BEFORE = "day_before"  # The day before.
MORNING = "morning"  # The day itself, until 10:00.
INTRADAY = "intraday"  # The day itself, from 10:00.
LEADS = (DAYS_AHEAD, DAY_BEFORE, MORNING, INTRADAY)
MORNING_UNTIL = 10
# Runs recorded for a day: from 48 hours before it.
RECORD_HOURS = 48

# Forecast profiles, hour by hour, and the local hours they are taken in
# (late after a restart): the evening before and the morning.
PROFILE_EVENING = "ahead"  # The name 1.7.0b2 stored it under.
PROFILE_MORNING = "morning"
EVENING_HOURS = (18, 24)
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
# Weather symbols of MeteoSwiss for snow, day and night.
SNOW_ICONS = frozenset(
    code
    for code, (condition, _) in CODE_TO_CONDITION_MAP.items()
    if condition == Condition.snowy
)
# Precipitation measured at this air temperature (°C) or below counts as
# snow; wet snow falls up to some degrees above zero.
SNOW_MAX_TEMPERATURE = 2.0
# A day with at least this much snow measured (mm of water, about a
# centimetre of snow) or this many hours of snow forecast had snow.
SNOW_MIN_PRECIPITATION = 1.0
SNOW_MIN_HOURS = 2
# A day with at least this low cloud cover while the sun is up, and still
# some sun forecast, is a fog day; so is one with half its symbols fog.
FOG_LOW_CLOUD = 0.6
FOG_SYMBOL_SHARE = 0.5
# Clearness of the forecast day: global radiation / clear-sky radiation.
OVERCAST_BELOW = 0.35
SUNNY_FROM = 0.65

SEASON_SIGMA_DAYS = 30.0
AGE_HALF_LIFE_YEARS = 2.5
SHRINK_DAYS = 8.0
MIN_FACTOR = 0.1
MAX_FACTOR = 1.5
# Forecasts of less radiation (Wh/m²) give no sample: a ratio of tiny
# numbers says nothing.
MIN_FORECAST = 100.0
# Measurements an hour needs (of six) to count as measured.
MIN_HOUR_VALUES = 2
# Hours of a stored series at most: a local day.
MAX_SERIES = 25
# Days kept: ten years.
KEEP_DAYS = 3653
# Days of the forecast error.
ERROR_DAYS = 30
# Days after which the runs of a day are kept only as their medians per
# lead and class.
RUNS_KEEP_DAYS = 30

YEAR_DAYS = 365.25


def clear_sky(elevation: float) -> float:
    """Return the global radiation of a clear sky in W/m² (Haurwitz)."""
    if elevation <= 0:
        return 0.0
    sine = math.sin(math.radians(elevation))
    return 1098.0 * sine * math.exp(-0.057 / sine)


@dataclass(frozen=True)
class DayForecast:
    """What a run forecasts for a day."""

    total: float  # Global radiation of the day, Wh/m².
    # Mean low cloud cover (0 to 1) while the sun is up; None if unknown.
    low_cloud: float | None
    # Share of fog symbols while the sun is up; None if unknown.
    fog_symbols: float | None
    day_class: str


def day_forecast(
    hours: Mapping[datetime, Radiation],
    latitude: float,
    longitude: float,
    icon: int | None = None,
) -> DayForecast:
    """Return the forecast of a day from its hours and its weather class.

    Fog: the low cloud cover while the sun is up is at least 60 % and the
    day is not overcast, or half the symbols are fog; without either, the
    symbol of the day in the app (icon).  Else the clearness, the forecast
    radiation against that of a clear sky, decides: overcast below 35 %,
    sunny from 65 %, mixed between.
    """
    total = clear = 0.0
    clouds: list[float] = []
    symbols: list[float] = []
    for start, hour in hours.items():
        elevation, _ = sun_position(start + timedelta(minutes=30), latitude, longitude)
        sky = clear_sky(elevation)
        clear += sky
        total += hour.global_radiation or 0.0
        if sky > 0:
            if hour.low_cloud is not None:
                clouds.append(hour.low_cloud)
            if hour.symbol is not None:
                symbols.append(1.0 if int(hour.symbol) in FOG_ICONS else 0.0)
    low_cloud = round(statistics.fmean(clouds), 2) if clouds else None
    fog_symbols = round(statistics.fmean(symbols), 2) if symbols else None
    clearness = total / clear if clear > 0 else None
    if clearness is not None and clearness < OVERCAST_BELOW:
        day_class = OVERCAST
    elif clearness is not None and clearness >= SUNNY_FROM:
        day_class = SUNNY
    else:
        day_class = MIXED
    foggy = (fog_symbols is not None and fog_symbols >= FOG_SYMBOL_SHARE) or (
        low_cloud is not None and low_cloud >= FOG_LOW_CLOUD and day_class != OVERCAST
    )
    if low_cloud is None and fog_symbols is None:
        foggy = icon in FOG_ICONS
    return DayForecast(
        round(total, 1), low_cloud, fog_symbols, FOG if foggy else day_class
    )


def snow_hours(hours: Mapping[datetime, Radiation], icon: int | None) -> int | None:
    """Return the hours of a day with snow symbols, None if unknown.

    Without symbols, the symbol of the day in the app (icon) decides.
    """
    symbols = [int(h.symbol) for h in hours.values() if h.symbol is not None]
    if symbols:
        return sum(1 for symbol in symbols if symbol in SNOW_ICONS)
    if icon is None:
        return None
    return SNOW_MIN_HOURS if icon in SNOW_ICONS else 0


def day_start(day: date, zone: tzinfo) -> datetime:
    """Return the local midnight that starts a day, in UTC."""
    return datetime.combine(day, time(0), zone).astimezone(UTC)


def lead_of(day: date, run: datetime, zone: tzinfo) -> str:
    """Return the lead of a run for a local day."""
    hours = (day_start(day, zone) - run).total_seconds() / 3600
    if hours >= 24:
        return DAYS_AHEAD
    if hours > 0:
        return DAY_BEFORE
    if hours > -MORNING_UNTIL:
        return MORNING
    return INTRADAY


def _value(value: float | None) -> str:
    """Return a value as short text, "-" for none."""
    if value is None:
        return "-"
    return str(int(value)) if float(value).is_integer() else repr(float(value))


def _number(text: str) -> float | None:
    return None if text == "-" else float(text)


@dataclass
class RunRecord:
    """The forecast of a day by one run, and the factor then applied."""

    forecast: DayForecast
    factor: float
    # The energy of the day of all PV planes (Wh), uncorrected; None
    # without planes and in the records of 1.7.0b3.
    energy: float | None = None

    def as_text(self) -> str:
        """Return total, low cloud, fog symbols, class, factor, energy as text."""
        f = self.forecast
        return " ".join(
            [_value(f.total), _value(f.low_cloud), _value(f.fog_symbols)]
            + [f.day_class, _value(self.factor), _value(self.energy)]
        )

    @classmethod
    def from_text(cls, text: str) -> RunRecord:
        values = str(text).split(" ")
        if len(values) == 5:  # 1.7.0b3: without the energy.
            values.append("-")
        total, low_cloud, fog_symbols, day_class, factor, energy = values
        if day_class not in CLASSES:
            raise ValueError(f"unknown class {day_class!r}")
        return cls(
            DayForecast(
                float(total), _number(low_cloud), _number(fog_symbols), day_class
            ),
            float(factor),
            _number(energy),
        )


@dataclass(frozen=True)
class LeadForecast:
    """The runs of a lead in one class: their medians and their share."""

    lead: str
    forecast: DayForecast
    factor: float
    # Share of the runs of the lead in this class.
    share: float
    # Median energy of the runs (Wh), uncorrected.
    energy: float | None = None

    def as_text(self) -> str:
        """Return the lead, the run as text and the share."""
        run = RunRecord(self.forecast, self.factor, self.energy).as_text()
        return f"{self.lead} {run} {_value(self.share)}"

    @classmethod
    def from_text(cls, text: str) -> LeadForecast:
        lead, *run_values, share = str(text).split(" ")
        if lead not in LEADS:
            raise ValueError(f"unknown lead {lead!r}")
        run = RunRecord.from_text(" ".join(run_values))
        return cls(lead, run.forecast, run.factor, float(share), run.energy)


def _median(values: list[float | None], digits: int = 2) -> float | None:
    known = [v for v in values if v is not None]
    return round(statistics.median(known), digits) if known else None


def lead_forecasts(
    day: date, runs: Mapping[datetime, RunRecord], zone: tzinfo
) -> list[LeadForecast]:
    """Return the forecasts of a day per lead and class, from its runs.

    Runs that forecast less than MIN_FORECAST are left out.
    """
    by_lead: dict[str, list[RunRecord]] = {}
    for run, run_record in sorted(runs.items()):
        if run_record.forecast.total >= MIN_FORECAST:
            by_lead.setdefault(lead_of(day, run, zone), []).append(run_record)
    result: list[LeadForecast] = []
    for lead in LEADS:
        lead_runs = by_lead.get(lead, [])
        for day_class in CLASSES:
            chosen = [r for r in lead_runs if r.forecast.day_class == day_class]
            if not chosen:
                continue
            forecast = DayForecast(
                round(statistics.median(r.forecast.total for r in chosen), 1),
                _median([r.forecast.low_cloud for r in chosen]),
                _median([r.forecast.fog_symbols for r in chosen]),
                day_class,
            )
            result.append(
                LeadForecast(
                    lead,
                    forecast,
                    round(statistics.median(r.factor for r in chosen), 3),
                    round(len(chosen) / len(lead_runs), 3),
                    _median([r.energy for r in chosen], 1),
                )
            )
    return result


@dataclass
class Snapshot:
    """The forecast of a day, hour by hour, as it was known at a time."""

    taken_at: datetime
    run: datetime
    icon: int | None
    day_class: str
    # The factor applied then; 1 without correction.
    factor: float
    # Global radiation (W/m², mean of the hour) by the start of the hour.
    hours: dict[datetime, float]
    # Low cloud cover (0 to 1) by the start of the hour, where known.
    low_cloud: dict[datetime, float] = field(default_factory=dict)

    @property
    def total(self) -> float:
        """Return the forecast radiation of the day in Wh/m²."""
        return sum(self.hours.values())


@dataclass
class DashboardForecast:
    """The energy forecast of a day as the sensors showed it at a set time."""

    taken_at: datetime
    run: datetime
    # Energy of all PV planes, corrected, in whole Wh by the start of the hour.
    energy: dict[datetime, float]


def _decimal(value: float) -> str:
    rounded = round(value, 1)
    return str(int(rounded)) if rounded.is_integer() else repr(rounded)


def _hundredths(value: float) -> str:
    rounded = round(value, 2)
    return str(int(rounded)) if rounded.is_integer() else repr(rounded)


def _integer(value: float) -> str:
    return str(round(value))


def _series(
    first: datetime | None,
    values: Mapping[datetime, float],
    text: Callable[[float], str],
) -> str:
    """Return values by the hour as a series from the hour first."""
    if not values or first is None:
        return ""
    by_index = {round((k - first).total_seconds() / 3600): v for k, v in values.items()}
    return " ".join(
        text(by_index[i]) if i in by_index else "-" for i in range(max(by_index) + 1)
    )


def _parse_series(first: datetime | None, series: str) -> dict[datetime, float]:
    """Return the values by the hour of a series."""
    if not series:
        return {}
    if first is None:
        raise ValueError("a series without its first hour")
    tokens = str(series).split(" ")
    if len(tokens) > MAX_SERIES:
        raise ValueError(f"a series of {len(tokens)} hours")
    return {
        first + timedelta(hours=i): float(token)
        for i, token in enumerate(tokens)
        if token != "-"
    }


@dataclass
class DayRecord:
    """What is known of a local day: forecasts, measurements, production."""

    day: date
    station: str | None = None
    # Forecasts by the time of their run.
    runs: dict[datetime, RunRecord] = field(default_factory=dict)
    # The runs of a past day, reduced (see compact).
    leads: list[LeadForecast] = field(default_factory=list)
    # Hours (starts) in which some run forecast sun.
    sunny: set[datetime] = field(default_factory=set)
    profiles: dict[str, Snapshot] = field(default_factory=dict)
    # Sum and number of the ten-minute measurements, by the start of the hour.
    measured: dict[datetime, list[float]] = field(default_factory=dict)
    # Produced energy in Wh by the start of the hour.
    production: dict[datetime, float] = field(default_factory=dict)
    # The forecast the energy dashboard shows for the day, kept as shown.
    dashboard: DashboardForecast | None = None
    # Precipitation (mm) measured at temperatures of snow; None if the
    # station measured no precipitation.
    snowfall: float | None = None
    # Hours with snow symbols in the last run recorded; None if unknown.
    snow_forecast: int | None = None

    def snowy(self) -> bool:
        """Return whether snow fell on the day, measured or forecast."""
        return (self.snowfall or 0.0) >= SNOW_MIN_PRECIPITATION or (
            self.snow_forecast or 0
        ) >= SNOW_MIN_HOURS

    def measured_total(self) -> float | None:
        """Return the measured radiation of the day in Wh/m², None if incomplete.

        Every hour a forecast expected sun in must be measured.
        """
        if not self.sunny:
            return None
        for start in self.sunny:
            values = self.measured.get(start)
            if values is None or values[1] < MIN_HOUR_VALUES:
                return None
        return sum(total / count for total, count in self.measured.values() if count)

    def lead_forecasts(self, zone: tzinfo) -> list[LeadForecast]:
        """Return the forecasts of the day per lead and class."""
        if not self.runs:
            return list(self.leads)
        return lead_forecasts(self.day, self.runs, zone)

    def compact(self, zone: tzinfo) -> bool:
        """Keep only the forecasts per lead and class; return if changed."""
        if not self.runs:
            return False
        self.leads = self.lead_forecasts(zone)
        self.runs = {}
        return True

    def hours(self) -> set[datetime]:
        """Return the hours the record has values of."""
        result = set(self.sunny) | set(self.measured) | set(self.production)
        for profile in self.profiles.values():
            result |= set(profile.hours) | set(profile.low_cloud)
        if self.dashboard is not None:
            result |= set(self.dashboard.energy)
        return result

    def as_dict(self) -> dict[str, Any]:
        """Return the record as JSON data.

        Values by the hour are series: strings of the values from the hour
        "first" on, separated by spaces, "-" where there is none.  Home
        Assistant writes a list one value per line; a string takes one.
        """
        hours = self.hours()
        first = min(hours) if hours else None
        return {
            "day": self.day.isoformat(),
            "station": self.station,
            "first": None if first is None else first.isoformat(),
            "runs": {k.isoformat(): v.as_text() for k, v in sorted(self.runs.items())},
            "leads": [lead.as_text() for lead in self.leads],
            "sunny": _series(first, dict.fromkeys(self.sunny, 1), _integer),
            "profiles": {
                name: {
                    "taken_at": p.taken_at.isoformat(),
                    "run": p.run.isoformat(),
                    "icon": p.icon,
                    "class": p.day_class,
                    "factor": p.factor,
                    "radiation": _series(first, p.hours, _decimal),
                    "low_cloud": _series(first, p.low_cloud, _hundredths),
                }
                for name, p in self.profiles.items()
            },
            "measured": _series(
                first,
                {k: v[0] for k, v in self.measured.items()},
                _decimal,
            ),
            "measured_count": _series(
                first,
                {k: v[1] for k, v in self.measured.items()},
                _integer,
            ),
            "production": _series(first, self.production, _decimal),
            **(
                {
                    "dashboard": {
                        "taken_at": self.dashboard.taken_at.isoformat(),
                        "run": self.dashboard.run.isoformat(),
                        "energy": _series(first, self.dashboard.energy, _integer),
                    }
                }
                if self.dashboard is not None
                else {}
            ),
            "snowfall": self.snowfall,
            "snow_forecast": self.snow_forecast,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> DayRecord:
        """Return a record from JSON data; raises on invalid data.

        Records of 1.7.0b2 have the hours as keys and only the profiles:
        their runs and sunny hours are taken from these.
        """
        if "first" not in data:
            return cls._from_hours_as_keys(data)
        first = None if data["first"] is None else datetime.fromisoformat(data["first"])
        counts = _parse_series(first, data["measured_count"])
        sums = _parse_series(first, data["measured"])
        if set(counts) != set(sums):
            raise ValueError("measured sums and counts differ")
        profiles: dict[str, Snapshot] = {}
        for name, p in data["profiles"].items():
            profiles[str(name)] = Snapshot(
                taken_at=datetime.fromisoformat(p["taken_at"]),
                run=datetime.fromisoformat(p["run"]),
                icon=None if p["icon"] is None else int(p["icon"]),
                day_class=str(p["class"]),
                factor=float(p["factor"]),
                hours=_parse_series(first, p["radiation"]),
                low_cloud=_parse_series(first, p["low_cloud"]),
            )
        dashboard = None
        if "dashboard" in data:
            d = data["dashboard"]
            dashboard = DashboardForecast(
                taken_at=datetime.fromisoformat(d["taken_at"]),
                run=datetime.fromisoformat(d["run"]),
                energy=_parse_series(first, d["energy"]),
            )
        else:
            # The test build 1.7.0b9 stored it in the profile of the evening.
            evening = data["profiles"].get(PROFILE_EVENING) or {}
            if evening.get("energy"):
                dashboard = DashboardForecast(
                    taken_at=datetime.fromisoformat(evening["taken_at"]),
                    run=datetime.fromisoformat(evening["run"]),
                    energy=_parse_series(first, evening["energy"]),
                )
        return cls(
            day=date.fromisoformat(data["day"]),
            station=data.get("station"),
            runs={
                datetime.fromisoformat(k): RunRecord.from_text(v)
                for k, v in data["runs"].items()
            },
            leads=[LeadForecast.from_text(v) for v in data["leads"]],
            sunny=set(_parse_series(first, data["sunny"])),
            profiles=profiles,
            measured={k: [v, counts[k]] for k, v in sums.items()},
            production=_parse_series(first, data["production"]),
            dashboard=dashboard,
            snowfall=None if data.get("snowfall") is None else float(data["snowfall"]),
            snow_forecast=None
            if data.get("snow_forecast") is None
            else int(data["snow_forecast"]),
        )

    @classmethod
    def _from_hours_as_keys(cls, data: Mapping[str, Any]) -> DayRecord:
        """Return a record of 1.7.0b2, with the hours as keys."""
        record = cls(
            day=date.fromisoformat(data["day"]),
            station=data.get("station"),
            profiles={
                str(name): Snapshot(
                    taken_at=datetime.fromisoformat(s["taken_at"]),
                    run=datetime.fromisoformat(s["run"]),
                    icon=None if s["icon"] is None else int(s["icon"]),
                    day_class=str(s["class"]),
                    factor=float(s["factor"]),
                    hours={
                        datetime.fromisoformat(k): float(v)
                        for k, v in s["hours"].items()
                    },
                    low_cloud={
                        datetime.fromisoformat(k): float(v)
                        for k, v in s.get("low_cloud", {}).items()
                    },
                )
                for name, s in data.get("snapshots", {}).items()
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
        for snapshot in record.profiles.values():
            record.sunny.update(h for h, v in snapshot.hours.items() if v > 0)
            if snapshot.day_class in CLASSES:
                record.runs.setdefault(
                    snapshot.run,
                    RunRecord(
                        DayForecast(
                            round(snapshot.total, 1),
                            None,
                            None,
                            snapshot.day_class,
                        ),
                        snapshot.factor,
                    ),
                )
        return record


@dataclass(frozen=True)
class Sample:
    """The error of the forecasts of one day, lead and class."""

    day: date
    lead: str
    day_class: str
    forecast: float  # Wh/m², median of the runs.
    measured: float  # Wh/m²
    # The factor applied to the runs (median).
    factor: float
    # Share of the runs of the lead in this class: a day counts once.
    share: float = 1.0
    # STATION: radiation in Wh/m²; PRODUCTION: energy in Wh.
    source: str = STATION

    @property
    def ratio(self) -> float:
        """Return measured / forecast."""
        return self.measured / self.forecast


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
    # The forecast of the day by the run shown.
    forecast: DayForecast | None = None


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
    forecast: DayForecast | None = None,
) -> Factor:
    """Return the factor for the forecast of a day of a class and lead."""
    chosen = [
        s
        for s in all_samples
        if s.lead == lead and s.day_class == day_class and s.day < today
    ]
    weights = [weight(s.day, day, today) * s.share for s in chosen]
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
        days=len({s.day for s in chosen}),
        forecast=forecast,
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
    return error_of(s for s in all_samples if s.lead == lead and first <= s.day < today)


def error_of(chosen_samples: Iterable[Sample]) -> ForecastError:
    """Return the error of the forecasts of samples, each day counted once."""
    chosen = list(chosen_samples)
    days = len({s.day for s in chosen})
    measured = sum(s.measured * s.share for s in chosen)
    if not chosen or measured <= 0:
        return ForecastError(days, None, None, None)
    raw = sum(abs(s.forecast - s.measured) * s.share for s in chosen)
    corrected = sum(abs(s.forecast * s.factor - s.measured) * s.share for s in chosen)
    reached = sum(s.share for s in chosen if s.measured >= s.forecast * s.factor)
    return ForecastError(
        days=days,
        raw_error=round(100 * raw / measured, 1),
        corrected_error=round(100 * corrected / measured, 1),
        reached=round(100 * reached / sum(s.share for s in chosen), 1),
    )


def due_profile(day: date, local_now: datetime) -> str | None:
    """Return the profile of a day to be taken now, if any."""
    today = local_now.date()
    if day == today + timedelta(days=1) and EVENING_HOURS[0] <= local_now.hour:
        return PROFILE_EVENING
    if day == today and MORNING_HOURS[0] <= local_now.hour < MORNING_HOURS[1]:
        return PROFILE_MORNING
    return None


def dashboard_due(day: date, local_now: datetime, day_before: bool, at: time) -> bool:
    """Return whether the dashboard forecast of a day is to be taken now.

    At the time at of the day before or of the day itself, or later on that
    date (after a restart), never on another date.
    """
    taken_on = day - timedelta(days=1) if day_before else day
    return local_now.date() == taken_on and local_now.time() >= at


def measurement_hour(measured: datetime) -> datetime:
    """Return the start of the hour of a ten-minute measurement.

    A measurement is the mean of the ten minutes before its time: the one
    of 11:00 belongs to the hour from 10:00.
    """
    start = measured - timedelta(minutes=10)
    return start.replace(minute=0, second=0, microsecond=0)
