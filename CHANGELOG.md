# Changelog

## Unreleased

Requires hamsclientfork 0.4.0, as 1.7.0 does.

### Changed
- The manifest gives the quality scale as `custom`, as Home Assistant
  shows it for every custom integration, instead of claiming a tier:
  only core integrations are rated.  `quality_scale.yaml` still lists
  every rule; all up to platinum are done or exempt with a reason.

## 1.7.0 (2026-12-19)

Requires hamsclientfork 0.4.0, with the local forecasts of MeteoSwiss.
Released from the fork `vistalba/homeassistant-meteoswiss`.  To switch
from the repository of Rudd-O, delete the entries and add them again
with the same postal code, stations and names, which keeps entity IDs
and history; the README's *Upgrade notes* have the steps.
Existing entries are unchanged and download nothing more until a solar
forecast or a PV plane is added.

### New
- Pollen, added to an entry with *Add pollen station*: the pollen of
  hazel, alder, birch, ash, beech, oak and grasses per m³ of air,
  measured by the hour at a station of the MeteoSwiss pollen network,
  the closest one suggested.  Entries without it download nothing more.
- Warnings of MeteoSwiss for the postal code: the sensors *Warning
  level* (highest level, 0 without warning) and *Warning* (type of the
  most severe one) on the forecast device, with every warning, its
  time, text and links in the attribute `warnings`.  The texts come in
  the language of Home Assistant from the detailed forecast, which is
  only downloaded while there are warnings (upstream #57).
- Solar forecast, added to an entry with *Add solar forecast*: the
  hourly global and diffuse radiation and sunshine duration of the
  MeteoSwiss local forecasts for nine days, for the point of the postal
  code or a point chosen nearby, with the irradiation of today and
  tomorrow.
- PV planes, added with *Add PV plane* (up to four per entry): the
  expected energy per hour, today, tomorrow and for the rest of today,
  computed from the radiation forecast, the position of the sun and the
  orientation of the modules, optionally corrected for cell temperature.
- Forecast production in the energy dashboard.  Each day shows the
  forecast as the sensors showed it at a set time, unchanged (*Dashboard
  forecast taken on* and *at*, by default 18:00 of the day before), for
  comparison with the production: today and the days before (*Days in
  the energy dashboard*, 7 by default, 0 to 30).
- The forecast is stored and shown right after a restart.
- Repair issues when the solar forecast is outdated or the chosen point
  no longer exists.
- **Beta:** correction of the PV forecast by the weather situation.  The
  solar forecast records, per day, the forecast of each run from 48
  hours before the day, the hourly forecast of the evening before and of
  the morning, and the radiation measured at the weather station (up to
  ten years), and learns from it a factor per weather class (fog,
  overcast, mixed, sunny) and lead (days ahead, day before, morning,
  intraday), weighted by season and age.  After 30 days the runs of a
  day are reduced to their medians per lead and class.  The factor of a day is that of
  the class and lead of the run shown, so a forecast within the day is
  not corrected twice.  Fog is recognized by the low cloud cover and the
  fog symbols of the local forecast, downloaded for the forecast point
  once the records start.  Setting
  *Expected*, *Cautious* (default) or *Pessimistic* chooses the 50 %,
  30 % or 10 % quantile; *Off* records only.  Diagnostic sensors show
  the factors, the recorded days and the forecast error; the
  diagnostics export the records.
- Optional sensor of the produced energy, recorded per hour.  The plant
  factor (diagnostic, beta) compares the production of the last 30 days
  with the energy the planes should give with the radiation measured at
  the weather station; the energy forecast error compares the energy of
  the morning forecasts with the production.  The bias and the error of the
  dashboard forecast of the last 7 and 30 days (diagnostic) compare the
  forecast the energy dashboard showed for each day with the production,
  leaving out days of snow on the modules.
- With a sensor of the production, the correction learns from it: the
  energy produced against the energy forecast, per weather class and
  lead, instead of the radiation measured at the weather station.  Days
  without production of every sunny hour, and runs recorded without
  their energy, learn from the station as before.  So do days of snow
  and the days after them, until the plant factor of a day is again at
  least 50 % of the usual one, or the system gave a set share of its
  peak power in an hour (*Snow gone at*, 20 % by default), at the latest 14 days after the snow.
- The records hold the snow of each day: the precipitation the weather
  station measured at 2 °C or less, and the hours of snow symbols in
  the last forecast of the day.
- The diffuse light on the PV planes follows Hay and Davies: under a
  clear sky the part around the sun falls on the modules like the
  direct light.  Clear winter days on steep planes are forecast about
  12 % higher, planes facing away from the sun a little lower;
  overcast days and horizontal planes stay the same.
- The PV forecast counts the light the module glass reflects (Martin
  and Ruiz): little of the light that falls in straight, a third at 80°
  from the plane's normal, about 5 % of the diffuse light.  The
  forecast of a winter day is about 2 to 5 % lower, of a low sun on a
  plane facing away more; the plant factor rises accordingly.
- *Terrain horizon* (on by default): the horizon of the home, downloaded
  once from the elevation model of swisstopo, hides the sun.  While the
  sun stands behind mountains or hills, the planes get only the diffuse
  light of the sky; in the valleys of the Alps this takes hours of a
  winter day.  Terrain from 25 m away counts, within 300 m with a point
  every 2 m, so a hill near the house hides the sun too.  *Height of
  the modules above the ground* (5 m by default) sets from where the
  horizon is seen.  Only in
  Switzerland and Liechtenstein; turn it off to keep swisstopo from
  learning the position of the home.
- Hourly forecasts have a condition, so cards show their symbols, and the
  probability of precipitation, both for each three hours.  They come
  from the detailed forecast of the MeteoSwiss app, which is only
  downloaded when an hourly forecast is shown, and kept for 30 minutes.

### Changed
- The manifest names the quality scale tier the integration reaches,
  platinum, instead of silver: every rule up to platinum is done or
  exempt with a reason.
- Only the rows of the forecast point are read from the files of the
  local forecasts (range requests), and only when MeteoSwiss published
  a run with new files.
- Downloads kept for all entries are forgotten once expired.

### Fixed
- Weather cards showed the forecast of the first update until the entry
  was reloaded: the forecasts the cards subscribe to are now sent after
  each update (upstream issues #76 and #85).

## 1.5.0

Existing installations keep their entity IDs, unique IDs, units and
history.  Requires hamsclientfork 0.3.0, which Home Assistant installs.

### New
- Entities are grouped into devices: the forecast and each station.
  Their names are translated into seven languages; entity IDs stay in
  English.
- *Configure*: the update interval and the maximum age of measurements.
- *Reconfigure*: the postal code, the stations and their names, keeping
  entity IDs and history.  Devices of stations no longer used are removed.
- Diagnostics, with the postal code and the chosen names left out.
- Device classes for dew point, wind speed, gusts and sunshine.

### Changed
- Measurements older than the maximum age (one hour by default) are shown
  as unavailable instead of as current.
- When only the forecast or only the measurements fail, the other is
  still updated; the last forecast is shown for up to three hours.
- MeteoSwiss files are downloaded once for all entries, the station list
  once a day.
- The update interval is at least five minutes; existing entries keep a
  shorter one.
- New entries with a station of the precipitation network get the
  sensors it cannot provide disabled.
- Repair issues point to *Reconfigure* and disappear once repaired.
- The integration uses the asyncio client of hamsclientfork with Home
  Assistant's web session instead of blocking calls.

### Fixed
- The forecast failed with `JSONDecodeError` when MeteoSwiss answered
  with XML instead of JSON; hamsclientfork 0.3.0 reads either.
- Setup flow: errors that were not shown or not translated, crashes with
  a precipitation station but no weather station or without any weather
  station, the "no station" option of the precipitation list, and a clean
  abort when MeteoSwiss is unreachable or its data changed.
- Importing the YAML configuration.
- Repair issues for silent stations and postal codes were never raised.
- Unknown weather codes, an outdated hourly forecast, and an hourly
  forecast starting in the future.
- Setting up the same forecast and stations twice is prevented.
- Translations: the Romansh station field, the latitude and longitude
  messages, and line breaks shown as `\n` in French, Italian and
  Norwegian.
- `async_timeout`, no longer installed with Home Assistant, is replaced
  by `asyncio.timeout`.
- Home Assistant 2026.12 warned that the integration reads device infos
  as dicts, which stops working in 2027.12; it no longer reads them.
