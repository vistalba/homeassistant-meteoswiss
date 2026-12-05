# Solar forecast and PV planes: design

This document records how the solar forecast and the PV yield forecast
are built, and where the implementation departs from the functional
specification (FSD, *MeteoSwiss Solar- & PV-Prognose*, in German on the
branch that introduced it).  Users find the settings and the sensors in
the README.

## Data

The forecast comes from the local forecasts of the MeteoSwiss Open
Government Data (`ch.meteoschweiz.ogd-local-forecasting`), through
hamsclientfork 0.4.0:

| Parameter | Meaning | Unit |
|---|---|---|
| `gre000h0` | global radiation on a horizontal surface, mean of the hour | W/m² |
| `ods000h0` | diffuse radiation, mean of the hour | W/m² |
| `sre000h0` | sunshine duration of the hour | minutes |

Times are UTC at the end of the hour; the integration keeps each value
under the start of its hour.  A run is published every hour, some
minutes after it; its files often equal those of the run before.

## Configuration: subentries

The FSD left open where the settings live.  They are config subentries
of an existing entry:

* `solar_forecast` (at most one per entry): name and forecast point,
  *Auto* or a point within 30 km (FR-3.1.2).
* `pv_plane` (at most four): name, peak power, tilt, azimuth,
  performance ratio, temperature correction (FR-3.4.1).

Subentries keep the options and the existing tests untouched, make the
feature opt-in (nothing more is downloaded without them), and give each
plane its own device that disappears with it.  Changing a subentry
reloads the entry.

## Update cycle

`SolarForecastCoordinator` (one per entry with a subentry):

1. Every 15 minutes it checks whether a newer run may exist: from ten
   minutes after the hour after the run shown.  Before that it makes no
   request at all.
2. It reads the catalogue item of today (yesterday's after midnight UTC)
   and takes the latest run with all three files (FR-3.2.1).
3. It downloads only files whose checksum changed, and of each only the
   rows of its point, with range requests (FR-3.2.2): usually two small
   requests per file.  Downloads are shared by all entries for 60
   seconds; expired ones are forgotten.
4. It merges the new hours into the stored ones, drops hours older than
   30 days (FR-3.6.3), stores the result, and computes the energy of the
   planes.

At the start of each hour the sensors move to the new hour without a
download.

The FSD asked for retries after 1, 2, 4, 8 and 15 minutes (NFR-5.3.2).
The coordinator retries every 15 minutes instead: a run is published
once an hour, and the library rules forbid retry loops against the free
service.  A failed update keeps a forecast whose run is less than six
hours old (NFR-5.3.1); an older one is not shown, the sensors become
unavailable, the energy dashboard gets no forecast, and a repair issue
says so until a new run arrives.

## Forecast point

*Auto* uses the point of the postal code of the entry (the lowest ID of
postal code × 100 plus a counter).  Without one, the closest postal code
point to the home location of Home Assistant stands in, marked as
substitute.  A chosen point that no longer exists falls back to *Auto*
and raises a repair issue (FR-3.1.1, FR-3.1.2).

## PV model

`solar.py`, pure functions:

* Position of the sun: NOAA's general solar position equations, at the
  middle of each hour; within 0.5° of astral for the test places.
* Plane of array: direct normal irradiance (global − diffuse) / sin(h),
  capped at 1100 W/m²; isotropic diffuse sky; ground reflection with an
  albedo of 0.2.  Below 3° of elevation all radiation counts as diffuse,
  so a small error is not divided by a tiny sine.  Missing diffuse
  radiation counts the global radiation as diffuse.
* Energy of an hour: peak power × irradiance / 1000 W/m² × performance
  ratio × correction factor, at most the peak power (FR-3.5.1).
* Temperature correction (FR-3.5.2): cell temperature from the air
  temperature with NOCT 45 °C, −0.4 % per kelvin above 25 °C.  The
  temperature file of the local forecasts is sorted by time, not by
  point, so it cannot be read in parts; the hourly temperature of the
  app forecast, which the entry downloads anyway, is used instead.
* The correction factor is 1.0 (FR-3.6.3).

## Entities

| Device | Sensors | Notes |
|---|---|---|
| Solar forecast | global radiation, diffuse radiation, sunshine duration, irradiation today and tomorrow, forecast run; with planes the energy sensors of all planes | diffuse radiation and sunshine disabled by default; forecast run is diagnostic |
| PV plane | energy production today, tomorrow, remaining today, this hour, next hour | |

* *Remaining today* counts from the start of the hour in progress.
* Day totals are of the local day; days of 23 and 25 hours are handled.
  A day the forecast does not reach is unknown, not zero.
* Forecast sensors have no state class: no long-term statistics.  The
  attribute `forecast` (the hours ahead) is not recorded.
* Entity IDs are English in every language (`suggested_object_id`).

## Energy dashboard

`energy.py` gives the energy of all planes of an entry per hour, in Wh,
from local midnight on (FR-3.5.4), without network access.  It gives
nothing for an entry without planes, without data, with an outdated
forecast, or not loaded.

## Calibration (later)

FR-3.6.2, an optional calibration against a sensor of the measured
production, is not part of this release.  Prepared: the store keeps the
radiation of every hour of the last 30 days (from which the forecast of
each plane follows), and `PVPlane` has a `correction` factor, now 1.0.

## Privacy and security

* Only `data.geo.admin.ch` over HTTPS; download links from the
  catalogue are checked against that host by the library.
* Diagnostics redact the chosen point (it may be the postal code), the
  point's name, IDs, coordinates and elevation, and subentry titles.
* Response sizes are limited by the library.

## Not done

* Forecast quantiles (FR-3.6.1): MeteoSwiss publishes none for radiation.
* Calibration (FR-3.6.2): see above.
