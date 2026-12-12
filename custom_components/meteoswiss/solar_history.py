"""Records of the solar forecast for its correction: one store per year.

Each local day keeps the forecasts of the runs, the hourly forecast of
the evening before and of the morning, the global radiation measured at
the weather station and, optionally, the produced energy.  Days older
than ten years are dropped; a year of records takes less than one
megabyte (see DayRecord.as_dict).
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, tzinfo
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .calibration import Plant, learning_samples
from .const import DOMAIN
from .correction import KEEP_DAYS, RUNS_KEEP_DAYS, DayRecord, Sample

_LOGGER = logging.getLogger(__package__)

STORAGE_VERSION = 1
# Measurements come every ten minutes: write them to disk at most this
# often; Home Assistant writes pending data when it stops.
SAVE_DELAY = 300


def _key(entry_id: str, year: int | None = None) -> str:
    key = f"{DOMAIN}.solar_history.{entry_id}"
    return key if year is None else f"{key}.{year}"


class SolarHistory:
    """The day records of an entry."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._hass = hass
        self._entry_id = entry_id
        self._meta: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, _key(entry_id))
        self._years: dict[int, Store[dict[str, Any]]] = {}
        self.records: dict[date, DayRecord] = {}
        # Time of the last measurement recorded (UTC).
        self.last_measurement: datetime | None = None
        # Time (start of the hour, UTC) and meter reading in Wh.
        self.last_production: tuple[datetime, float] | None = None
        self._samples: dict[tuple[tzinfo, Plant | None], list[Sample]] = {}

    def _year_store(self, year: int) -> Store[dict[str, Any]]:
        if year not in self._years:
            self._years[year] = Store(
                self._hass, STORAGE_VERSION, _key(self._entry_id, year)
            )
        return self._years[year]

    async def async_load(self, today: date, zone: tzinfo) -> None:
        """Load the records, dropping those older than ten years."""
        meta = await self._meta.async_load() or {}
        oldest = today - timedelta(days=KEEP_DAYS)
        years = sorted({int(y) for y in meta.get("years", [])})
        for year in years:
            store = self._year_store(year)
            if year < oldest.year:
                await store.async_remove()
                del self._years[year]
                continue
            stored = await store.async_load() or {}
            for data in stored.get("records", []):
                try:
                    record = DayRecord.from_dict(data)
                except (KeyError, TypeError, ValueError, IndexError) as exc:
                    _LOGGER.warning("Ignoring a solar forecast record: %r", exc)
                    continue
                if record.day >= oldest:
                    self.records[record.day] = record
        try:
            if meta.get("last_measurement"):
                self.last_measurement = datetime.fromisoformat(meta["last_measurement"])
            if meta.get("last_production"):
                hour, value = meta["last_production"]
                self.last_production = (datetime.fromisoformat(hour), float(value))
        except (TypeError, ValueError) as exc:
            _LOGGER.warning("Ignoring the state of the solar records: %r", exc)
        if len(self._years) != len(years):
            await self._meta.async_save(self._meta_data())
        self.compact(today, zone)

    def compact(self, today: date, zone: tzinfo) -> None:
        """Reduce the runs of the days older than RUNS_KEEP_DAYS."""
        last = today - timedelta(days=RUNS_KEEP_DAYS)
        for day, record in self.records.items():
            if day < last and record.compact(zone):
                self.changed(day)

    def record(self, day: date, station: str | None = None) -> DayRecord:
        """Return the record of a day, a new one if there is none."""
        record = self.records.get(day)
        if record is None:
            record = self.records[day] = DayRecord(day, station)
        elif station and not record.station:
            record.station = station
        return record

    def changed(self, day: date) -> None:
        """Save the year of a changed day, soon."""
        self._samples = {}
        year = day.year
        new = year not in self._years
        store = self._year_store(year)
        store.async_delay_save(lambda: self._year_data(year), SAVE_DELAY)
        if new:
            self._save_meta()
        else:
            self._meta.async_delay_save(self._meta_data, SAVE_DELAY)

    def _save_meta(self) -> None:
        self._meta.async_delay_save(self._meta_data, 0)

    def _meta_data(self) -> dict[str, Any]:
        return {
            "years": sorted(self._years),
            "last_measurement": self.last_measurement.isoformat()
            if self.last_measurement
            else None,
            "last_production": [
                self.last_production[0].isoformat(),
                self.last_production[1],
            ]
            if self.last_production
            else None,
        }

    def _year_data(self, year: int) -> dict[str, Any]:
        return {
            "records": [
                record.as_dict()
                for day, record in sorted(self.records.items())
                if day.year == year
            ]
        }

    def samples(self, zone: tzinfo, plant: Plant | None = None) -> list[Sample]:
        """Return the samples of the complete days.

        Of the production where the plant has it (see learning_samples),
        else of the measured radiation.
        """
        key = (zone, plant)
        if key not in self._samples:
            self._samples[key] = learning_samples(self.records.values(), zone, plant)
        return self._samples[key]


async def async_remove_history(hass: HomeAssistant, entry_id: str) -> None:
    """Remove the records of an entry."""
    meta: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, _key(entry_id))
    stored = await meta.async_load() or {}
    for year in stored.get("years", []):
        await Store[dict[str, Any]](
            hass, STORAGE_VERSION, _key(entry_id, int(year))
        ).async_remove()
    await meta.async_remove()
