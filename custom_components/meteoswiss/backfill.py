"""TEMPORARY: fill the dashboard forecast of days recorded before it existed.

A workaround for testing the 1.7.0 builds, not part of a release: remove
this module, its call in solar_coordinator.py and tests/test_backfill.py
before 1.7.0 is released.

Records of 1.7.0b5 to 1.7.0b9 hold, for each run, the energy of the day
(uncorrected) and the factor applied, and the hourly radiation of the
evening profile, but not the energy of each hour.  For a day without a
dashboard forecast, the run shown at the set time gives the energy of
the day exactly (energy × factor); it is spread over the hours like the
energy the planes would give from the radiation of the evening profile,
which is an estimate.  Days without such a run or profile stay empty.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime, time, timedelta, tzinfo

from .calibration import expected_energy
from .correction import PROFILE_EVENING, DashboardForecast, DayRecord
from .solar import PVPlane

# A run is shown from about an hour after its time on.
SHOWN_AFTER = timedelta(hours=1)


def backfill(
    records: Iterable[DayRecord],
    planes: Iterable[PVPlane],
    latitude: float,
    longitude: float,
    day_before: bool,
    at: time,
    now: datetime,
    zone: tzinfo,
) -> list[date]:
    """Fill the dashboard forecast of past days; return the days filled."""
    planes = list(planes)
    filled = []
    for record in records:
        profile = record.profiles.get(PROFILE_EVENING)
        if record.dashboard is not None or profile is None or not planes:
            continue
        taken_on = record.day - timedelta(days=1) if day_before else record.day
        taken_at = datetime.combine(taken_on, at, zone)
        if taken_at > now:
            continue
        shown = [
            run
            for run, run_record in record.runs.items()
            if run + SHOWN_AFTER <= taken_at and run_record.energy is not None
        ]
        if not shown:
            continue
        run = max(shown)
        run_record = record.runs[run]
        assert run_record.energy is not None
        total = run_record.energy * run_record.factor
        shape = {
            start: expected_energy(planes, radiation, start, latitude, longitude)
            for start, radiation in profile.hours.items()
        }
        weight = sum(shape.values())
        if weight <= 0:
            continue
        record.dashboard = DashboardForecast(
            taken_at=taken_at,
            run=run,
            energy={start: round(total * v / weight) for start, v in shape.items()},
        )
        filled.append(record.day)
    return filled
