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
  *Auto* or a point within 30 km (FR-3.1.2); the correction by the
  weather situation (beta), the optional sensor of the produced energy,
  the power that ends a snow cover (`snow_clear_power`), the days
  before today in the energy dashboard (`dashboard_days`) and when its
  forecast is taken (`dashboard_forecast_day`, `dashboard_forecast_time`),
  whether the terrain horizon hides the sun (`terrain_horizon`, on
  by default; planes without the device also have it on) and the height
  of the modules above the ground it is seen from (`module_height`, 5 m;
  0 to 100 m).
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
4. It merges the new hours into the stored ones, drops hours before
   the start of the local day, stores the result, and computes the
   energy of the planes.  The FSD asked to keep 30 days for a
   calibration (FR-3.6.3); the records of the correction keep what it
   needs instead.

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
  capped at 1100 W/m²; diffuse radiation after Hay and Davies: the share
  direct normal / extraterrestrial normal irradiance (anisotropy index)
  comes from the sun's direction and is projected like the direct beam,
  the rest from an isotropic sky; ground reflection with an albedo of
  0.2.  The isotropic model of 1.7.0b7 and before gave clear winter days
  at 40° tilt about 12 % too little (recorded plant factors of 1.21 to
  1.23 against 1.07 to 1.09 with Hay and Davies).  Reflection of the
  module glass (incidence angle modifier of Martin and Ruiz, angular
  loss coefficient 0.16): the direct and the circumsolar light by their
  angle of incidence, the isotropic sky and the ground by the tilt
  (Martin and Ruiz's approximation, as pvlib's `martin_ruiz_diffuse`);
  relative to light falling in straight, for which the peak power is
  rated.  It lowers the expected energy of the recorded December days by
  2 to 5 % (clear days: plant factor 1.09 to 1.11).  Below 3° of elevation all radiation counts as diffuse,
  so a small error is not divided by a tiny sine.  Missing diffuse
  radiation counts the global radiation as diffuse.
* Terrain horizon (`horizon.py`): the elevation profile service of
  swisstopo (`api3.geo.admin.ch/rest/services/profile.json`, LV95,
  `nb_points` 1001, a point every 50 m) along 18 lines of 50 km through
  the home of Home Assistant, and 18 lines of 600 m (`nb_points` 301, a
  point every 2 m) for the terrain nearby, give the horizon every 10°,
  from the height of the modules above the ground of the home
  (`module_height`, 5 m unless set; the ground from the fine lines),
  without the terrain closer than 25 m (the plot of the home, and the
  position of the home is rarely exact), with the curvature of the earth
  and refraction (drop d²/2R × 0.87).  Stored is the upper convex hull of
  the terrain in each direction (distance, height over the ground of the
  home), some hundred points: the highest terrain seen from any height
  is one of its points.  Horizons stored by 1.7.0b14 and earlier, angles
  only, are downloaded again.  WGS84 to LV95 with swisstopo's approximate formulas
  (about 1 m); grid north is within 1.5° of true north.  The height is
  `COMB`, else `DTM2` or `DTM25`; points without height are left out.
  Stored once for all entries (`meteoswiss.horizon`) with the position;
  downloaded again when the home moves more than 100 m, in the
  background, sequentially; a failure leaves the forecast without the
  horizon and is tried again after 6 hours (one warning, then debug).
  Homes outside the area of LV95 around Switzerland download nothing.
  The sun's share of an hour is that of six positions (every 10
  minutes) above the astronomical horizon that stand above the terrain
  (interpolated between directions); the direct and the circumsolar
  light count for that share, the isotropic sky and the ground fully
  (the sky hidden by the terrain is left out; little for horizons of
  some degrees).  Below 3° of elevation nothing changes.  The plant
  factor and the learning from the production use the same horizon.
  Recorded horizons: Solothurn, the Jura 9° in the north, 1 to 2° in
  the south; Sion, 10 to 17° around but 0° down the Rhône, so on
  5 December the sun comes out at about 08:20 UTC, risen before 07:30.
* Energy of an hour: peak power × irradiance / 1000 W/m² × performance
  ratio, at most the peak power (FR-3.5.1).
* Temperature correction (FR-3.5.2): cell temperature from the air
  temperature with NOCT 45 °C, −0.4 % per kelvin above 25 °C.  The
  temperature file of the local forecasts is sorted by time, not by
  point, so it cannot be read in parts; the hourly temperature of the
  app forecast, which the entry downloads anyway, is used instead.
* A plane has no correction factor of its own (FR-3.6.3): the
  correction by the weather situation, applied after the model, learns
  what the model misses from the production (see below).

## Entities

| Device | Sensors | Notes |
|---|---|---|
| Solar forecast | global radiation, diffuse radiation, sunshine duration, irradiation today and tomorrow, forecast run; with planes the energy sensors of all planes; with a weather station forecast correction today and tomorrow, recorded days, forecast error; with a sensor of the production plant factor, energy forecast error, and bias and error of the dashboard forecast of 7 and 30 days | diffuse radiation and sunshine disabled by default; forecast run and the sensors of the correction are diagnostic |
| PV plane | energy production today, tomorrow, remaining today, this hour, next hour | |

* *Remaining today* counts from the start of the hour in progress.
* Day totals are of the local day; days of 23 and 25 hours are handled.
  A day the forecast does not reach is unknown, not zero.
* Forecast sensors have no state class: no long-term statistics.  The
  attribute `forecast` (the hours ahead) is not recorded.
* Entity IDs are English in every language (`suggested_object_id`).

## Energy dashboard

`energy.py` gives the energy of all planes of an entry per hour, in Wh,
without network access.  A day shows its dashboard forecast
(`DayRecord.dashboard`): the energy of all planes as the sensors showed
it, corrected, in whole Wh, taken by `_record_forecasts` at the set time
(`dashboard_forecast_day`: the day before or the day itself;
`dashboard_forecast_time`, HH:MM, default 18:00 of the day before; at
the first update from then on that date, within 15 minutes; only with
planes and records).  Nothing is computed again.  Every day that has it
shows it, from the time it is taken on (tomorrow from 18:00, so nothing
changes at midnight), back to *Days in the energy dashboard*
(`dashboard_days`, 0 to 30, default 7) before today; days without it
show the current forecast from local midnight on (FR-3.5.4).  The dashboard
shows forecast hours of any period, so it compares past days too.  An
outdated forecast leaves only the days taken.  It gives nothing for an
entry without planes, without data, or not loaded.  The test build
1.7.0b9 stored the energy in the evening profile; it is read as the
dashboard forecast.

## Correction by the weather situation (beta)

Not in the FSD; added after the first weeks of use showed that the
radiation forecast is far too high on fog days (by a factor of two to
three in December at Grenchen and Koppigen), while the PV model matched
the production on measured radiation.  The users plan with the forecast
of the morning or of the day before; the correction learns each lead
separately.

* `solar_history.py` keeps a `DayRecord` per local day, in one store per
  year, for ten years: `runs`, the forecast of the day by each run from
  48 hours before its local midnight until its end (radiation of the
  day, mean low cloud cover and share of fog symbols while the sun is
  up, class, applied factor), recorded once per run and only when the
  run covers the whole day; after 30 days (`RUNS_KEEP_DAYS`) reduced to
  `leads`, per lead and class the medians of the runs and their share,
  all the samples need (checked at load and every hour); `sunny`, the hours any run forecast sun in;
  the hourly profiles of the evening before (`ahead`, from 18:00 local
  until midnight) and of the morning (`morning`, 07:00 to 09:00), with
  run, weather symbol of the app, class, factor and low cloud cover; the
  ten-minute global radiation of the weather station, summed per UTC
  hour; optionally the produced energy per hour (from a meter sensor,
  read at the start of each hour, resets handled); `snowfall`, the
  precipitation (mm) of the station's ten-minute values at
  `SNOW_MAX_TEMPERATURE` (2 °C) or less, and `snow_forecast`, the hours
  of the day with snow symbols (the codes the weather entity shows as
  snowy) in the last run recorded, the app symbol of the day without
  symbols.  A day had snow with 1 mm or 2 hours (`DayRecord.snowy`).  Stored compactly,
  as Home Assistant writes a list one value per line: values by the hour
  as series (one string from the record's first hour, `-` for none),
  runs and leads as one string each; a year takes at most 1.1 megabytes
  (`test_a_year_of_records_takes_at_most_1_1_megabytes`), of which the
  dashboard forecast, in whole Wh, takes about 45 kB.  Records of 1.7.0b2
  (profiles only) get their runs and sunny hours from the profiles.
* The low cloud cover (`nprolohs`) and the three-hour weather symbol
  (`jww003i0`) of the point are downloaded with the radiation once the
  entry records (station and solar device); a run without them is used
  without.
* `correction.py` (pure): a day is complete when every hour in `sunny`
  has two measurements or more.  Lead of a run: days ahead (≥ 24 h before
  the local midnight), day before, morning (until 10:00), intraday.
  Class: fog when the low cloud cover is ≥ 0.6 and the day is not
  overcast, or ≥ half the symbols are fog (27, 28, 127, 128); without
  both, the app symbol of the day; else the clearness of the forecast day
  against a Haurwitz clear sky (< 0.35 overcast, ≥ 0.65 sunny, mixed
  between).  Samples: per day, lead and class the median of the runs'
  totals and factors, weighted by the share of the lead's runs in that
  class, so a day counts once.  Weight: Gaussian of the distance in the
  year (σ 30 days, circular) × 0.5^(age / 2.5 years) × share.  Factor:
  weighted quantile (midpoint interpolation) of the ratios of the class
  and lead of the run shown, shrunk towards 1 by n / (n + 8) with n the
  sum of the weights, clamped to 0.1 to 1.5.  The sum and not Kish's
  effective sample size, so that samples of another season, all with
  tiny weights, do not count as many days.  Choosing by the run's lead
  avoids a double correction: a morning run that already expects the
  fog is corrected by what morning runs missed, not by what the
  forecasts of the day before missed.
* `SolarForecastCoordinator` applies the factor of a local day to the
  energy of each of its hours (at most the peak power), from today on;
  `raw_energy` keeps the uncorrected values.
* The radiation sensors stay uncorrected.
* `calibration.py` (pure): the plant factor, production / energy
  expected from the measured radiation, over the hours of the last 30
  days with both (at least two ten-minute measurements).  The diffuse
  part of the measured global radiation by Erbs et al. (clearness index
  against the extraterrestrial radiation, all diffuse below 3°
  elevation); the planes as configured, without a learned correction and
  without temperature loss.  No factor below 1 kWh expected.  The energy
  forecast error: each recorded run also holds the uncorrected energy of
  the day of all planes (Wh, median per lead after 30 days); compared
  with the production of the days with every hour of `sunny` produced,
  like the forecast error of the radiation (`correction.error_of`).
* With a sensor of the production, the correction learns from it
  (`calibration.learning_samples`): per day and lead the production of
  the day over the median uncorrected energy of the runs, if every hour
  of `sunny` has its production and the runs their energy; else the
  sample of the station.  The samples keep their `source`; the forecast
  error of the radiation uses the station samples only.  The production
  holds the local weather (fog at the station and at home differ: in
  December 2026 the plant factor of single days ranged from 0.6 to 1.9)
  and what the plane model misses (about 25 % too low on a clear cold
  day).
* Snow (`calibration.snow_days`) would be learned as a forecast error:
  a covered day learns from the station instead.  A day is covered when
  it or the day before had snow (`DayRecord.snowy`), or the day before
  was covered.  The cause (snow) decides, not the effect alone: a poor
  day without snow is local weather and learned.  A cover ends:
  * with a plant factor of the day of at least `SNOW_CLEAR_SHARE` (0.5)
    of the usual one, the median of the days of the last 30 without
    snow and not covered (1 without such days); the day itself is then
    free.  Relative, as plant factors of single days ranged from 0.6
    to 1.9 at one system, and a system set up too high could otherwise
    never end a cover;
  * after a day with an hour of at least the setting `snow_clear_power`
    (5 to 80 %, default 20 %) of the peak power of all planes; the day
    itself may have begun covered.  Snow does not allow that power,
    and a south plane gives some 60 % on a clear winter noon; a
    setting, as partly covered modules give more at one system than at
    another.  The hourly production is the mean power of the hour, so
    no power sensor is needed;
  * at the latest `SNOW_MAX_DAYS` (14) after the last snow, so that a
    long fog without a plant factor (too little expected, no
    measurement) does not cover a winter.  Days count by the date.

## Privacy and security

* Only `data.geo.admin.ch` over HTTPS; download links from the
  catalogue are checked against that host by the library.  With the
  terrain horizon also `api3.geo.admin.ch`, once: the lines cross at
  the home, so swisstopo learns its position; its coordinates are only
  logged at debug level, and the horizon is not in the diagnostics (it
  may be matched with the elevation model).
* Diagnostics redact the chosen point (it may be the postal code), the
  point's name, IDs, coordinates and elevation, and subentry titles.
* Response sizes are limited by the library.

## Not done

* Forecast quantiles (FR-3.6.1): MeteoSwiss publishes none for
  radiation; the correction gives quantiles learned from the records.
* Calibration against measured production (FR-3.6.2): not as a factor
  of the plant, but through the correction, which learns from the
  production per weather class and lead.

## Planned

Improvements of the PV model, to be checked one by one against recorded
days (the plant factor of clear days should come near 1):

* Cell temperature with the wind (Faiman) instead of NOCT without wind.
* A factor per position of the sun (azimuth and elevation in steps),
  learned hour by hour from the production: shade of trees, houses and
  chimneys, and what the model of the plant misses otherwise.  Kept
  apart from the correction by the weather situation, which then learns
  only the weather.
* Albedo of snow on the ground (0.6 instead of 0.2).  Needs the snow on
  the ground for the hours ahead; the measurement files have no snow
  depth, so this waits for a source.
