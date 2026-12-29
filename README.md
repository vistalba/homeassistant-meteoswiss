# homeassistant-meteoswiss (forked)

This is the MeteoSwiss integration for Home Assistant.

## Features

* Weather entity with the current condition and daily and hourly
  forecasts for a Swiss postal code.
* Warnings of MeteoSwiss for the postal code (wind, thunderstorms, rain,
  snow, avalanches, …): their level, type, time and text.
* Sensors with the latest measurements of a real-time weather station
  and, optionally, of a precipitation station closer to you, grouped
  into devices.  Names are translated into seven languages; entity IDs
  stay in English.
* Interactive setup that guesses the postal code and the closest
  stations from your location.
* Change the stations, postal code and names later (*Reconfigure*), and
  the update interval and the maximum age of measurements (*Configure*),
  without losing entity IDs or history.
* Shows outdated measurements as unavailable instead of as current, and
  keeps showing the forecast when only the measurements fail, and the
  other way around.
* Repair issues when a station is retired or a postal code has no
  forecast, and diagnostics for bug reports.
* Downloads each MeteoSwiss file once for all entries, to spare the
  free service.
* Optional solar forecast: hourly global and diffuse radiation and
  sunshine duration for nine days, from the local forecasts of
  MeteoSwiss, and the expected energy of your PV modules per hour for
  the energy dashboard.
* Optional pollen: the pollen of hazel, alder, birch, ash, beech, oak
  and grasses measured by the hour at a station of the MeteoSwiss
  pollen network.
* **Beta:** correction of the PV forecast by the weather situation,
  learned from the measurements of your weather station: for instance
  much less energy when MeteoSwiss forecasts fog.

Requires Home Assistant 2026.7 or newer.

## Installation

Home Assistant 2026.11 and newer install custom integrations with the
built-in Marketplace, which replaced HACS; use HACS on 2026.7 to 2026.10.

### With the Marketplace (Home Assistant 2026.11 and newer)

[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=vistalba&repository=homeassistant-meteoswiss&category=integration)

The button above does steps 1 to 3 for you.

1. Go to *Settings → Marketplace*.  Adding a repository needs a
   connection to GitHub; if the Marketplace asks for it, follow its
   prompt to sign in to GitHub.
2. Select *Add from link* (upper right).  Under *GitHub link*, enter
   `vistalba/homeassistant-meteoswiss` and select *Add*.  If you are asked
   for the type, choose *Integration* and select *Add* again.
3. Open the repository and select *Install*, then *Install* again in the
   dialog.  The Marketplace tells you that the repository was not
   reviewed by the Home Assistant project.
4. If Home Assistant needs a restart, a repair under *Settings → System →
   Repairs* asks for it.  Then set up the integration as described
   under [Setup](#setup).

Updates appear under *Settings → Updates*.  To also get pre-releases,
for instance to help test a new version: in *Settings → Devices &
services → Marketplace*, open the device of this repository, enable the
entity *Pre-release* and turn it on.

If you installed the integration with HACS, the Marketplace takes it
over when you update Home Assistant to 2026.11; it stays installed and
keeps getting updates.

### With HACS (Home Assistant 2026.7 to 2026.10)

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)

Add this integration as a custom repository to HACS.  If you use
HACS you already know the generic instructions on how to do this.
Here is how it looks like on the add custom repo screen:

![enter image description here](https://github.com/Rudd-O/homeassistant-meteoswiss/raw/master/docs/addcustomrepo.png)

Once added as a custom repository, add the integration to your
HACS setup:

![enter image description here](https://github.com/Rudd-O/homeassistant-meteoswiss/raw/master/docs/addrepository.png)

Once done you should see a pending restart box:

![enter image description here](https://github.com/Rudd-O/homeassistant-meteoswiss/raw/master/docs/pendingrestart.png)

Restart your Home Assistant:

![enter image description here](https://github.com/Rudd-O/homeassistant-meteoswiss/raw/master/docs/restart.png)

Now you are ready to add one or more instances of the integration.

### Manual installation

Copy the folder `custom_components/meteoswiss` of this repository into
the `custom_components` folder of your Home Assistant configuration
directory, and restart Home Assistant.  Home Assistant installs the
library the integration needs, `hamsclientfork`, at the next start.


### Coming from websylv's integration

*Only if you used websylv's "Meteo Swiss" integration, or a version of
this integration from before it had unique IDs.  To update a version
1.x, just install the new version: entity IDs and history are kept.*

* Uninstall the old integration.  In the Marketplace: open its
  repository, then the three-dots menu and *Uninstall*.  In HACS:
  * Go into the integration within the HACS integrations screen.
  * Click on the three dots menu at the upper right corner.
  * Select *Remove*.
* Remove the repository.  In the Marketplace: *Add from link*, then
  remove it under *Added from links*.  In HACS:
  * In the HACS integration screen, click the three dots menu.
  * Delete the integration from the *Custom repositories* dialog.
* Remove the config entry.
  * Write down the names you have given to your existing weather and
    sensor entities.
  * In the Devices & Services settings screen, locate the integration
    configuration entry, then click its three-dots menu.
  * Select *Delete*.
* Stop Home Assistant.
* Change into your Home Assistant configuration directory.
* Verify the folder `custom_components/meteo-swiss` is nonexistent
  under the Home Assistant configuration directory.  Note the dash!
* Start Home Assistant.
* Proceed with installation.
  * Once you get to the setup stage, when you are asked for the
    names of the weather and sensor entities, re-use the same
    names you used before.  Your statistics will then be preserved
    from the old entities managed by the old integration.

## Setup

- First make sure that your Home Assistant's basic setup (latitude, longitude)
  is correct.  This information is used to help you set up the weather station.
  If, however, it is not correct, you can still override it later.

- Get to the Home Asssistant settings screen:

![enter image description here](https://github.com/Rudd-O/homeassistant-meteoswiss/raw/master/docs/settings.png)
  
- Then click on "Devices & Services":

![enter image description here](https://github.com/Rudd-O/homeassistant-meteoswiss/raw/master/docs/devicesservices.png)

- Then add a new integration:

![enter image description here](https://github.com/Rudd-O/homeassistant-meteoswiss/raw/master/docs/add.png)
  
- Search for *MeteoSwiss* and then proceed:

![enter image description here](https://github.com/Rudd-O/homeassistant-meteoswiss/raw/master/docs/search.png)

- By default the integration will try to determine the best settings for you
  based on your Home zone latitude and longitude (which you can override):

![enter image description here](https://github.com/Rudd-O/homeassistant-meteoswiss/raw/master/docs/latitude.png)

- The next screen will ask you (with a good guess) about your postal code, and update interval.  This information
  will be used by the weather entity — and the name onscreen is what your weather entity will be named after.

![enter image description here](https://github.com/Rudd-O/homeassistant-meteoswiss/raw/master/docs/postalcode.png)

- Finally, you get to select the real-time weather station closest to you
  and name your location.  The three stations closest to the location of
  step 1 come first in each list, with their distance, and the closest one
  is preselected; the other stations follow by name.  When you reconfigure
  an entry, the distances are from its current station.  You can select no
  weather station if you so desire — useful if there is no real-time
  weather station near where you live — in which case the real-time sensor
  data is simply not provided as sensors.  You may also select a real-time
  precipitation station that is different from your weather station, to get
  rain information closer to where you are.

![enter image description here](https://github.com/Rudd-O/homeassistant-meteoswiss/raw/master/docs/weatherstation.png)

- Your task is done and your integration is working.

![enter image description here](https://github.com/Rudd-O/homeassistant-meteoswiss/raw/master/docs/addedandworking.png)

## Changing the settings

In *Settings → Devices & services → MeteoSwiss*, every entry has these
choices:

* **Configure** changes the update interval and the maximum age of
  measurements (see below).
* **Reconfigure** (in the three-dots menu) changes the postal code, the
  forecast name, the real-time stations and their names.  The entities
  keep their entity IDs and history and get their data from the new
  stations; the sensors of a station you deselect are removed.

You do not need to delete and re-add an entry to change it.

## Solar forecast and PV planes

An entry can also forecast the sun and the energy of your PV system.
Both are optional; without them nothing more is downloaded.  In
*Settings → Devices & services → MeteoSwiss*, open the entry and choose:

* **Add solar forecast**: a device with the hourly radiation forecast
  of MeteoSwiss for the next nine days.  *Auto* uses the forecast point
  of the postal code of the entry and follows it when you change the
  postal code.  You can choose another point nearby instead, such as a
  weather station or a point higher up that matches your roof better,
  for instance above the fog.  An entry has at most one solar forecast.
* **Add PV plane**: modules with the same orientation, for instance one
  plane per side of the roof.  Each plane gets a device with its
  expected energy; with a solar forecast, its device shows the sum of
  all planes as well.

Change a solar forecast or a plane with *Reconfigure* in its menu, or
delete it there.

### Settings of the solar forecast

| Setting | Where | Default | Allowed values |
|---|---|---|---|
| Name of the solar forecast | *Add solar forecast*; *Reconfigure* | the forecast name and "solar" | not empty; names the device and its sensors |
| Forecast point | *Add solar forecast*; *Reconfigure* | *Auto*: the point of the postal code | *Auto*, or one of the 25 closest points within 30 km |
| Name of a PV plane | *Add PV plane*; *Reconfigure* | PV 1, PV 2, … | not empty, and not the name of another plane of the entry |
| Peak power | *Add PV plane*; *Reconfigure* | none | 0.1 to 100 kWp |
| Tilt | *Add PV plane*; *Reconfigure* | 30° | 0° (flat) to 90° (vertical) |
| Azimuth | *Add PV plane*; *Reconfigure* | 180° (south) | 0° to 359°: 0° north, 90° east, 180° south, 270° west |
| Performance ratio | *Add PV plane*; *Reconfigure* | 0.8 | 0.5 to 1 |
| Correct for cell temperature | *Add PV plane*; *Reconfigure* | off | on or off |
| Correction by the weather situation (beta) | *Add solar forecast*; *Reconfigure* | *Cautious* | *Off*, *Expected*, *Cautious*, *Pessimistic*; see [below](#forecast-correction-by-the-weather-situation-beta) |
| Produced energy | *Add solar forecast*; *Reconfigure* | none | optional: an energy sensor (Wh, kWh or MWh) of your PV system; the correction learns from it |
| Snow gone at | *Add solar forecast*; *Reconfigure* | 20 % | 5 to 80 % of the peak power of the planes; an hour with this mean power ends a snow cover, see [below](#forecast-correction-by-the-weather-situation-beta) |
| Days in the energy dashboard | *Add solar forecast*; *Reconfigure* | 7 | 0 to 30 days before today, shown with the forecast taken for them; 0 shows only today, see [Energy dashboard](#energy-dashboard) |
| Dashboard forecast taken on | *Add solar forecast*; *Reconfigure* | the day before | the day before or the day itself |
| Dashboard forecast taken at | *Add solar forecast*; *Reconfigure* | 18:00 | a local time HH:MM; the forecast is taken within 15 minutes after it |
| Terrain horizon | *Add solar forecast*; *Reconfigure* | on | on or off; mountains and hills hide the sun, see [below](#how-the-forecast-is-computed) |
| Height of the modules above the ground | *Add solar forecast*; *Reconfigure* | 5 m | 0 to 100 m; the terrain horizon is seen from this height above the ground of the home, so higher modules see over a hill nearby |
| PV planes of an entry | | | at most 4 |

The *performance ratio* is the share of the energy that is left after
the losses of inverter, cables, heat and dirt; 0.8 suits most systems.
With *Correct for cell temperature*, hot hours yield less and cold ones
a little more, from the temperature forecast of the postal code; use a
higher performance ratio then, about 0.85 to 0.9.

### Energy dashboard

In *Settings → Dashboards → Energy*, edit your solar production and turn
on *Forecast production* with the MeteoSwiss entry.  The dashboard shows
the expected energy of all planes of the entry per hour, from midnight
on, next to what your system produced.

Each day shows the forecast as it was at a set time, unchanged, by
default at 18:00 of the day before: the forecast you planned the day
with.  So today and the days before show how well it matched the
production; the last forecast of a day would match nearly by itself,
since it already knows most of the day.  The energy is stored as the
sensors showed it then, temperature and correction included, and never
computed again.  A day shows it from the time it is taken on, so
tomorrow is fixed from 18:00 on and does not change at midnight.
Before, and for the days further ahead, the dashboard shows the current
forecast.  *Days in the energy dashboard*
sets how many days before today are shown (7 by default, up to 30).
The forecasts are stored in the records of the correction, so they need
a weather station; days before they were stored show none.

### How the forecast is computed

MeteoSwiss forecasts the global and the diffuse radiation on a
horizontal surface, as a mean of each hour, for postal codes, weather
stations and mountain points.  The integration computes the position of
the sun in the middle of each hour and from it the radiation on each
plane: the direct part on the tilted modules, the diffuse light, and
20 % of the radiation reflected by the ground.  Under a clear sky much
of the diffuse light comes from the bright ring around the sun; it
falls on the modules like the direct part, the rest from the sky they
see (Hay and Davies).  This matters for steep modules and a low winter
sun; a flat roof gets nearly the same as from an even sky.  The module
glass reflects some of the light, more of what falls in flat: of a low
sun, on planes facing away from it, and of the sky and the ground
(Martin and Ruiz); about 2 to 5 % of a winter day.  The energy of
an hour is the peak power × that radiation / 1000 W/m² × the performance
ratio, at most the peak power.

Mountains and hills hide the sun, in the valleys of the Alps for hours
of a winter day.  With *Terrain horizon* on (the default) the
integration downloads, once, the horizon of the home of Home Assistant
from the elevation model of swisstopo: 36 directions, terrain from
25 m to 25 km away (within 300 m a point every 2 m, so a hill nearby
counts), with the curvature of the earth.  The elevation model is the
terrain: houses and trees are not in it.  Place the home of Home
Assistant on your house: the height of the ground there is the base of
the modules, and *Height of the modules above the ground* (5 m unless
you set it) their eye.  Changing the height needs no new download.  While the sun stands
below it, the modules get only the diffuse light of the sky.  Until the
horizon is there, and outside Switzerland and Liechtenstein, the
forecast goes without; a failed download is tried again after 6 hours.
The horizon is downloaded again when the home moves.

The forecast of a plane is a model: it knows neither the shade of
trees and houses, snow on the
modules, nor the limit of your inverter.  Compare it with your
production on some clear days and adjust the performance ratio.  The
errors of the weather forecast itself are the task of the correction
below; with a sensor of the production it also learns what the model
misses.

### Forecast correction by the weather situation (beta)

> **Beta.**  This part is new and will change with experience.  It
> learns from your own records, so it starts with no effect and gets
> better over weeks and months.  Please report how well it works for
> you, with the diagnostics of the entry, in the
> [issues](https://github.com/vistalba/homeassistant-meteoswiss/issues):
> the records of more places and seasons are what improves it.

**Why.**  The radiation forecast of MeteoSwiss is good on clear days,
but under fog and low stratus, frequent on the Swiss Plateau in autumn
and winter, it often expects two or three times the sun that comes.
Your PV forecast then promises energy that you do not get.  The error
is not random: it depends on the weather situation and the season.

**What is recorded.**  With a solar forecast and a real-time weather
station that measures radiation (the stations of the precipitation
network do not), the integration records for each day:

* the forecast of the day by each hourly run of MeteoSwiss from 48
  hours before the day until its end: the radiation of the day, the low
  cloud cover and the share of fog symbols while the sun is up, the
  weather class, the correction then applied and, with PV planes, the
  uncorrected energy of the day.  After 30 days only
  what the correction needs is kept: per lead and weather class (see
  below) the median of these runs and their share;
* the forecast hour by hour as it was the evening before (taken at
  18:00, or later until midnight if Home Assistant was not running) and
  in the morning (taken at 07:00, or until 09:00), with the weather
  symbol of the day and the low cloud cover of each hour;
* the global radiation your weather station measured, every ten
  minutes, summed per hour;
* snow: the precipitation the station measured at 2 °C or less, and the
  hours with snow symbols in the last forecast of the day;
* optionally, the energy your PV system produced per hour, if you
  choose its sensor (a meter of the energy produced, in Wh, kWh or MWh).
  The correction then learns from it instead of from the station (see
  below); it is also compared with what the measured radiation should
  give (*Plant factor*) and with the energy forecast (*Energy forecast
  error*).

The records stay on your Home Assistant, at most ten years, in a file
per year of at most 1.1 megabytes.  They are recorded whether the
correction is on or off, so you can turn it on later with the history.
Deleting the entry deletes them; deleting only the solar forecast does
not.

To learn the fog, the solar forecast downloads two more parameters of
the local forecasts, the low cloud cover and the weather symbol of
three hours, once the records start; like the radiation, only the rows
of the forecast point.

**How the factor is learned.**  Each forecast belongs to a lead, its
time before the day:

| Lead | Runs |
|---|---|
| Days ahead | 24 hours or more before the local midnight that starts the day |
| Day before | less than 24 hours before it |
| Morning | the day itself, until 10:00 |
| Intraday | the day itself, from 10:00 |

and each forecast to one of four weather classes:

| Class | When |
|---|---|
| Fog | the low cloud cover while the sun is up is 60 % or more and the day not overcast, or half the weather symbols are fog; without these values, the symbol of the day is fog or low stratus |
| Overcast | the forecast radiation of the day is below 35 % of a clear sky |
| Mixed | between 35 % and 65 % of a clear sky |
| Sunny | at least 65 % of a clear sky |

Each recorded day with all its sunny hours measured gives a sample per
lead and class: the measured radiation of the day divided by the
forecast one, the median of the runs.  If the runs of a lead disagree on
the class, each class gets its share of the day, so a day counts once.
Days with less than 0.1 kWh/m² forecast are left out.

**With a sensor of the production** the correction learns from your
system instead: a sample is the energy produced on the day divided by
the energy the runs forecast, uncorrected.  This includes the weather at
your home, which may differ from the station's (fog is local), and what
the model of your planes misses (cold modules, the performance ratio).
A day without the production of every sunny hour, and the runs recorded
before 1.7.0b6 without their energy, give samples of the station as
before, so the change happens day by day.

Snow on the modules lowers the production for a reason that is not the
weather forecast.  A day with snow (1 mm of precipitation measured at
the station at 2 °C or less, or 2 hours of snow symbols in the last
forecast of the day) and the days after it learn from the station, until
your system's plant factor of the day (see *Plant factor*) is again at
least 50 % of its usual one: the median of the days without snow of the
last 30 days, or 1 without such days.  Relative, because the plant
factor of a system may be far from 1: a station with other weather, or
planes set up too high or too low.  An hour in which your system gives
at least the share of its peak power set as *Snow gone at* (20 % by
default) also ends the cover, after its day: modules under snow cannot.
Partly covered modules may still give more; choose the share your
system does not reach under snow.  At the latest, a cover ends 14 days after
the last snow.  A day without snow always learns from the
production, also a poor one: that is the weather at your home.

To correct a day, the integration takes the samples of the class and
the lead of the run shown and weights them:

* by the season: a sample from the same time of the year counts fully,
  one 30 days away about 60 %, one two months away 14 %, one from the
  other half of the year nothing (also across New Year);
* by age: the weight halves every 2.5 years, so recent years count more
  but old ones still help.

The factor is a weighted quantile of the ratios: the value the measured
radiation stays above on most such days.  With few samples it is drawn
towards 1 (no correction): with *n* equivalent days the factor is
1 + n / (n + 8) × (quantile − 1).  One similar day moves it a ninth of
the way, eight days half, forty days most of it.  It stays between 0.1
and 1.5.

**Which forecast is corrected.**  Each day by the factor of the class
and lead of the run shown: a run of the morning by what morning runs of
the same class missed, so a forecast that already expects the fog is
not corrected twice.  The factor of a day applies to each of its hours.  The energy sensors, their `forecast`
attribute and the energy dashboard show the corrected energy; the
radiation sensors stay uncorrected: they are what MeteoSwiss forecasts.
The day sensors show the uncorrected energy and the factor in the
attributes `uncorrected` and `correction`.

**The setting** chooses the quantile:

| Setting | Quantile | Meaning |
|---|---|---|
| Off | | the forecast is not corrected; records go on |
| Expected | 50 % (median) | as often more as less than forecast |
| Cautious (default) | 30 % | on about 7 of 10 similar days you get at least this |
| Pessimistic | 10 % | on about 9 of 10 similar days you get at least this |

There is no optimistic setting: you plan with energy you can count on.

**What to expect.**  The first weeks the factor stays close to 1.  After
a month of fog season, fog days are corrected clearly; the other classes
and seasons follow as they come, and a whole year is needed for all of
them.  The correction cannot know which fog day clears up at noon: it
makes the forecast reliable on average, not exact on each day.  The
diagnostic sensors show how it does:

* *Forecast correction today* and *tomorrow*: the factor, with the
  weather class, the lead, the three quantiles, the number of similar
  days and how much they count (`effective_days`), and what the run
  forecasts: `forecast_irradiation` (kWh/m²), `low_cloud_cover` and
  `fog_symbols` (shares of the hours with sun);
* *Recorded days*: the complete days recorded, per lead and class
  (`morning_fog` and so on), the number of single forecasts
  kept, those of the last 30 days (`forecast_runs`), and the days
  learned from the production (`production_days`) or, for snow, from
  the station (`snow_days`);
* *Forecast error*: of the morning forecasts of the last 30 days, the
  sum of the differences to the measured radiation in percent of it,
  corrected (state) and uncorrected; and in how many percent of the
  days at least the corrected forecast was measured (with *Cautious*
  it should come close to 70 %).  Always of the radiation, also when
  the correction learns from the production.
* *Plant factor* (with a sensor of the produced energy): the energy
  your system produced in the last 30 days, in percent of the energy
  your PV planes, as configured, would give with the radiation the
  station measured (as a factor: 1.0 is as expected), from the hours
  both are known.  It shows what the station cannot see: shade, snow,
  soiling, ageing, or a performance ratio set too high or too low.  The
  station measures only the global radiation; its diffuse part is
  estimated (Erbs et al.), and hot cells are not taken into account.
  Attributes: `days`, `hours`, `produced_energy` and `expected_energy`
  (kWh).  No factor below 1 kWh expected.
* *Energy forecast error* (with a sensor of the produced energy): like
  the forecast error, but of the energy of the morning forecasts against
  the energy produced, for the days of the last 30 with the production
  of every sunny hour; corrected (state) and uncorrected
  (`uncorrected_error`), and `corrected_forecast_reached`.  It includes
  the errors of the weather forecast and of your system.
* *Dashboard forecast bias* and *Dashboard forecast error*, of the last
  7 and of the last 30 days (with a sensor of the produced energy and a
  PV plane): the forecast the energy dashboard showed for each day, as
  it was taken (see *Dashboard forecast taken at*), against the energy
  produced that day.  The bias is the sum of the forecasts minus the
  production, in percent of the production: above 0 the forecast was too
  high.  The error is the sum of the daily differences, without sign, in
  percent of the production.  Days without the production of every
  sunny hour, without a dashboard forecast, and days of snow on the
  modules are left out.  Attributes: `days`, `forecast_energy` and
  `produced_energy` (kWh).  They keep long-term statistics, so their
  history shows whether the forecast gets better.

The downloaded diagnostics of the entry contain all records and the
factors, for you to check and for bug reports.  They contain the
station, but not your postal code or forecast point.

**Limits.**  The station measures radiation on flat ground at its place;
if it is far away or at another height, fog there and at your home may
differ: choose the closest station, or choose the sensor of your
production, which the correction then learns from.  Hours without measurement (Home
Assistant stopped, an update interval over 30 minutes) leave their day
out.  Without a sensor of the production the correction is of the
weather forecast, not of your system.

### Sensors of the solar forecast

| Device | Sensors |
|---|---|
| Solar forecast | global radiation (W/m², the hour in progress, with the hours ahead in the attribute `forecast`), irradiation today and tomorrow (kWh/m²), forecast run (diagnostic: when MeteoSwiss computed the forecast and for which point), diffuse radiation and sunshine duration (disabled by default); with a weather station, forecast correction today and tomorrow, recorded days and forecast error (diagnostic, beta), and with a sensor of the produced energy the plant factor, the energy forecast error and the bias and error of the dashboard forecast of 7 and 30 days (diagnostic, beta); with PV planes, the energy of all planes as below |
| PV plane | energy production today, tomorrow and remaining today (kWh), this hour (Wh, with the hours ahead in the attribute `forecast`) and next hour (Wh) |

Forecasts are not measurements: these sensors keep no long-term
statistics, and the attribute `forecast` is not recorded in the history.
Only the bias and error of the dashboard forecast, which compare past
days with the production, keep them.

## Configuration reference

All settings are made in the user interface.  An entry is one forecast
with up to two real-time stations; add more entries for more places.
The same postal code with the same stations cannot be added twice.

### Settings of an entry

| Setting | Where | Default | Allowed values |
|---|---|---|---|
| Latitude, longitude | setup, step 1 | the home location of Home Assistant | −90 to 90, −180 to 180; only used to suggest the postal code and the closest stations, not stored |
| Postal code | setup, step 2; *Reconfigure* | guessed from the location with OpenStreetMap | a Swiss postal code, four digits |
| Forecast name | setup, step 2; *Reconfigure* | the address guessed from the location | not empty; names the weather entity and the forecast device |
| Update interval | setup, step 2; *Configure* | 5 minutes | at least 5 minutes |
| Real-time weather station | setup, step 3; *Reconfigure* | the closest weather station | a station of the list, or *No real-time weather station* |
| Real-time weather entity names | setup, step 3; *Reconfigure* | the name of the station | not empty when a station is chosen; names the station device and its sensors |
| Real-time precipitation station | setup, step 3; *Reconfigure* | the closest precipitation station | a station of the list, or *No real-time precipitation station* |
| Real-time precipitation entity names | setup, step 3; *Reconfigure* | the name of the station | not empty when a station is chosen |
| Maximum age of measurements | *Configure* | 60 minutes | 30 to 1440 minutes (one day) |

Entries set up by earlier versions with an update interval below five
minutes keep it until it is changed.

### Fixed values

| What | Value |
|---|---|
| Time a download may take | 10 seconds per request, 30 seconds per update |
| Forecast shown while it cannot be updated | up to 3 hours |
| Measurement files shared between entries | for 60 seconds |
| Station list kept | for one day |
| Detailed forecast (hourly conditions) kept | for 30 minutes |
| Station without data, or postal code without forecast, before a repair issue | 1 hour |
| Solar forecast checked for a new run | every 15 minutes, from 10 minutes after the hour after the run shown |
| Time the downloads of the solar forecast may take | 180 seconds per update |
| Solar forecast shown | until its run is 6 hours old |
| Terrain horizon of the home | 36 directions, terrain from 25 m to 25 km away, within 300 m a point every 2 m; downloaded again when the home moves more than 100 m; a failed download is tried again after 6 hours |
| Past hours of the solar forecast kept | from the start of the local day |
| Records of the forecast correction kept | 10 years |
| Forecasts of a day recorded | each run, from 48 hours before the day until its end |
| Single forecasts of a day kept | 30 days, then their medians per lead and class |
| Lead *Morning* | until 10:00 of the day |
| Forecast of the evening before recorded hour by hour | from 18:00 until midnight |
| Forecast of the morning recorded hour by hour | from 07:00 until 09:00 |
| Fog in the forecast | low cloud cover from 60 % while the sun is up, or fog symbols from 50 % |
| Weighting of recorded days | by season, 30 days standard deviation; by age, half every 2.5 years |
| Correction factor | drawn towards 1 by n / (n + 8) days; 0.1 to 1.5 |
| Plant factor | the last 30 days, from 1 kWh expected |
| Snow on the modules | 1 mm of precipitation at 2 °C or less, or 2 hours of snow symbols; until 50 % of the usual plant factor, or an hour of *Snow gone at* of the peak power; at most 14 days after the snow |
| Forecast point list kept | for one day |
| Pollen checked | every 15 minutes |
| Pollen shared between entries | for 10 minutes |
| Pollen shown | until their hour is 3 hours old |
| Pollen station list kept | for one day |

### YAML (deprecated)

A configuration in `configuration.yaml` is imported into an entry at
startup.  Accepted keys under `meteoswiss:`: `name` (required, used for
the forecast and the stations), `postcode` (required), `station`,
`precipitation_station`, `precipitation_name` and `update_interval` (in
minutes).  Use the user interface for new entries.

## Entities and devices

Every entry creates a *device* for the forecast and one for each
real-time station:

| Device | Entities |
|---|---|
| Forecast (named after the forecast name) | `weather.<forecast name>`: current condition, daily and hourly forecasts; hourly forecasts have the condition and the probability of precipitation of each three hours; `sensor.<forecast name>_warning_level` and `sensor.<forecast name>_warning`, see [Warnings](#warnings) |
| Weather station (named after the real-time name) | 12 sensors: temperature, 10 minute rain, 10 minute sun, sun irradiation, humidity, dew point, wind direction, wind speed, wind speed max, pressure, pressure QFF, pressure QNH |
| Pollen station (optional, see [Pollen](#pollen)) | 7 sensors: hazel, alder, birch, ash, beech and oak (the last two disabled when created), grasses |
| Precipitation station | the same 12 sensors; stations of the precipitation network only measure rain, so their other 11 sensors are disabled when they are created (you can enable them) |

The entity IDs are in English whatever the language of Home Assistant,
e.g. `sensor.grenchen_temperature`; the names shown are translated.

### Warnings

The warnings of MeteoSwiss for the postal code, as the MeteoSwiss app
shows them, including warnings that start later:

* **Warning level**: the highest level, 0 without warning.  The levels
  are those of MeteoSwiss: 1 no or minimal danger, 2 moderate, 3
  significant, 4 severe, 5 very severe danger.
* **Warning**: the type of the warning of the highest level (the first
  MeteoSwiss lists of equal ones): *none*, *wind*, *thunderstorm*,
  *rain*, *snow*, *slippery_roads*, *frost*, *heat*, *avalanches*,
  *earthquake*, *forest_fire*, *flood*, or *unknown*.

Both have the attribute `warnings`, every warning with the most severe
first: `type`, `type_code` (the number of MeteoSwiss), `level`,
`valid_from` and `valid_to` (UTC), `outlook` (an early notice of a
warning to come), `text` and `links`.  Time, text and links come from
the detailed forecast, which is only downloaded while there are
warnings, at most every 30 minutes; the texts are in the language of
Home Assistant (German, French, Italian, else English; German for
Romansh).  Avalanche warnings have no text, only the link to the
bulletin of the SLF.  If the detailed forecast cannot be downloaded, the
warnings have level and type only.

MeteoSwiss does not document the types of the interface of its app;
wind, rain, snow and avalanches were recorded with their texts, the
others identified by users from their texts.  An automation example:

```yaml
triggers:
  - trigger: numeric_state
    entity_id: sensor.solothurn_warning_level
    above: 2
actions:
  - action: notify.notify
    data:
      message: >
        MeteoSwiss: {{ states('sensor.solothurn_warning') }},
        level {{ states('sensor.solothurn_warning_level') }}
```

### Pollen

MeteoSwiss measures the pollen in the air by the hour at 15 stations.
To show them, open the entry and choose *Add pollen station*; the list
starts with the station closest to the home of Home Assistant.  An
entry has at most one pollen station; *Reconfigure* changes it, and
deleting it removes its device.  Entries without a pollen station
download nothing of the pollen.

The device of the station has a sensor for each plant, in pollen per
cubic metre of air (`p/m³`), the mean of the latest hour MeteoSwiss
published: about 40 minutes after the end of the hour.  Beech and oak
rarely cause allergies; their sensors are disabled when created.  The
entity IDs are in English, e.g. `sensor.pollen_bern_birch`.  When an
update fails, the last hour stays until it is three hours old; then the
sensors are unavailable.  MeteoSwiss publishes no pollen forecast as
open data, so there is none here.

## Data updates

The integration polls MeteoSwiss every five minutes, or at the
interval you configure.  The stations measure every ten minutes and
MeteoSwiss publishes the measurements some minutes later; the forecast
is updated by MeteoSwiss several times a day.  The interval is at least
five minutes: polling more often loads the free service without fresher
data.  Entries set up with a shorter interval by earlier versions keep it.

When MeteoSwiss cannot be reached at all, the entities become
unavailable, and one message is logged until the service is back.  When
only the forecast or only the measurements fail, the other keeps being
updated: the last forecast is shown for up to three hours, the last
measurements until they are older than the maximum age.
A sensor is also unavailable while its station does not report its
measurement (for instance sunshine at a precipitation station).

Measurements older than the maximum age, one hour unless you configure
between 30 minutes and a day, are not shown: the sensors become
unavailable and the weather entity shows the forecast without current
values.  This way a station that stops reporting, or data MeteoSwiss
stops updating, does not show its last value as current forever.

## Known limitations

* Forecasts exist only for Swiss postal codes; the forecast is the
  one MeteoSwiss provides for the area of the postal code.
* Only the automatic stations of MeteoSwiss are offered, not those of
  partner networks.
* If a station stops reporting for an hour, or a postal code has no
  forecast for an hour, a repair issue tells you to reconfigure the
  entry.
* Not every postal code has a point of the local forecasts.  Then the
  solar forecast uses the closest postal code point to the home location
  of Home Assistant; the forecast run sensor shows it, with the attribute
  `substitute`.
* The solar forecast of today starts with the first run the integration
  downloads: after the first setup in the afternoon, the morning may be
  missing from today's totals.
* If the point chosen for the solar forecast no longer exists, the point
  of the postal code is used and a repair issue asks you to choose
  another one.

## Removal

1. Go to *Settings → Devices & services → MeteoSwiss*.
2. In the three-dots menu of each entry, choose *Delete*.  This also
   deletes its stored solar forecast and the records of the forecast
   correction.
3. If you had configured MeteoSwiss in `configuration.yaml`, remove that
   configuration, or it will be imported again at the next start.
4. Optionally, uninstall the integration: in the Marketplace, open the
   repository, then the three-dots menu and *Uninstall* (with HACS, its
   *Remove*), and restart Home Assistant.

## How to create a sensor that has the weather forecast data

Here is a sample of a YAML-based trigger-powered template sensor that creates
three different sensors from the `weather.get_forecasts` action every fifteen
minutes.  From the
sample code below, you are to modify the `entity_id` to match your own weather
entity ID, then place the adjusted code within your Home Assistant's
`configuration.yaml` file (under `template:` as exemplified below), then
restart Home Assistant.

```yaml
# ...
template:
# ...
  - triggers:
      - trigger: time_pattern
        minutes: /15
    actions:
      - action: weather.get_forecasts
        data:
          type: daily
        target:
          entity_id: weather.meteoswiss
        response_variable: response_forecast_daily
    sensor:
      - name: Tomorrow Max Temp
        unique_id: d1b441ec-e9c6-43f8-a50a-c7c5c42c0ef5
        state: "{{ response_forecast_daily['weather.meteoswiss'].forecast[1].temperature }}"

      - name: Tomorrow Min Temp
        unique_id: b88a351c-8eb7-40ae-8a9e-dcfeaa224551
        state: "{{ response_forecast_daily['weather.meteoswiss'].forecast[1].templow }}"

      - name: Tomorrow Mean Temp
        unique_id: 6344f875-4569-4c3f-ad8d-ad6bccc5bc61
        state: "{{ ((response_forecast_daily['weather.meteoswiss'].forecast[1].temperature) + (response_forecast_daily['weather.meteoswiss'].forecast[1].templow)) /2}}"
```

You can also create a sensor that will have the list of hourly forecasts
as an attribute you can consult:

```yaml
# ...
template:
# ...
  - triggers:
      - trigger: state
        entity_id: weather.meteoswiss
      - trigger: homeassistant
        event: start
      - trigger: event
        event_type: event_template_reloaded
    actions:
      - action: weather.get_forecasts
        data:
          type: hourly
        target:
          entity_id: weather.meteoswiss
        response_variable: hourly
    sensor:
      - name: Hourly forecast
        unique_id: weather_forecast_hourly
        state: "{{ now().isoformat() }}"
        attributes:
          forecast: "{{ hourly['weather.meteoswiss'].forecast }}"
```

That one is very useful to retract awnings and other smart home activities.

## Troubleshooting
  
In case of problem with the integration, please open an issue on
[this repository](https://github.com/vistalba/homeassistant-meteoswiss/issues)
explaining the issue and attaching the logs in debug mode.

Please attach the diagnostics of the entry: in *Settings → Devices &
services → MeteoSwiss*, choose *Download diagnostics* in the three-dots
menu of the entry.  Your postal code, the names you chose and the
point of the solar forecast are removed from them.

To obtain logs, activate the component debug log in your
`configuration.yaml`, and restart Home Assistant:

```YAML
logger:
  default: warning
  logs:
    # maybe more stuff here[...]
    hamsclientfork: debug
    custom_components.meteoswiss: debug
```

## Upgrade notes / known issues

* Version 1.7.0 is released from the fork
  `vistalba/homeassistant-meteoswiss`; the repository of Rudd-O stays at
  1.4.0.  The Marketplace does not uninstall an integration that is
  still set up, nor install a second repository of the same integration,
  so the entries have to be deleted and added again.  Entity IDs come
  from the postal code, the stations and the names you give them: added
  again with the same ones, the entities get their old entity IDs back,
  and their history and long-term statistics continue.

  1. Make a backup (*Settings → System → Backups*).
  2. For each MeteoSwiss entry, write down the postal code, the forecast
     name, the weather station and its name, the precipitation station
     and its name, and under *Configure* the update interval and the
     maximum age.  Also note entity IDs you changed, and the areas,
     names and icons you gave entities.
  3. *Settings → Devices & services → MeteoSwiss*: delete each entry.
     History and statistics stay in the database.
  4. *Settings → Marketplace*: open `Rudd-O/homeassistant-meteoswiss`,
     select *Uninstall*, then remove the repository from the list.
     Restart Home Assistant.
  5. Add `vistalba/homeassistant-meteoswiss` and install it as described
     under [Installation](#installation), then restart.  Home Assistant
     installs the library hamsclientfork 0.4.0 from GitHub, as it is not
     on PyPI.
  6. Add each entry again with exactly the same postal code, stations
     and names, then set *Configure* as before.
  7. Rename the entity IDs you had changed back to yours; their history
     continues.  New entries disable the sensors a precipitation station
     does not measure: enable the ones you used.  Give entities their
     areas, names and icons again.

  With HACS (Home Assistant 2026.7 to 2026.10) the steps are the same:
  remove the repository of Rudd-O in HACS, add the fork as a custom
  repository.  Solar forecast, PV planes, warnings and pollen are new;
  the entries download nothing more until you add them.

* Version 1.5.0 groups the entities into devices (the forecast and each
  station) and translates their names, for instance "Grenchen
  temperature" or "Grenchen Temperatur".  Entity IDs, unique IDs, units
  and history stay the same, so automations and dashboards keep working.
  Settings can now be changed with *Configure* and *Reconfigure*; an
  update interval below five minutes can no longer be chosen, but an
  existing one is kept.

* It used to be mandatory to select a real-time weather station during setup.
  This step (the last setup step) is now optional — you can select no weather
  station if you so desire (tracked in
  [#6](https://github.com/Rudd-O/homeassistant-meteoswiss/issues/6)
  [#5](https://github.com/Rudd-O/homeassistant-meteoswiss/issues/5)).
* Users of older versions of this integration were not getting updates frequently
  enough.  This should be fixed in the latest versions, with the proviso that
  Home Assistant must be restarted after updating this integration.
* Users of older versions of this integration may experience a problem whereby
  the real-time weather sensors provided by the integration don't update,
  and errors on the log appear frequently regarding this issue.  This is caused
  by an older version of the code letting people configure precipitation stations
  as if they were weather stations.  This is no longer possible; if you
  have this issue, upgrade this integration and choose another station with
  *Reconfigure* — the erroneous station no longer appears as an option.
* When you upgrade from a version without unique IDs (before 1.0), a number
  of entities will be created, and a number of other entities will be
  orphaned.  Delete the existing integration, upgrade, restart Home
  Assistant, and re-add the integration.  This is a one-time thing.
* A configuration in `configuration.yaml` is imported into a config entry
  at startup, once, and raises a repair issue reminding you to remove it.
  YAML configuration is deprecated.

## Information sources

Data comes from the MeteoSwiss official data sources.
Forecasts and warnings are extracted from the MeteoSwiss API.
Current conditions are from official data files.  The solar forecast
uses the local forecasts and the pollen the pollen measurements of the
MeteoSwiss Open Government Data; the terrain horizon uses the elevation
profiles of swisstopo.

A primer on Swiss weather stations can be found at https://rudd-o.com/meteostations .
Information on the provided values is available at
[https://data.geo.admin.ch/ch.meteoschweiz.messwerte-aktuell/info/VQHA80_en.txt](https://data.geo.admin.ch/ch.meteoschweiz.messwerte-aktuell/info/VQHA80_en.txt).

### Privacy

This integration uses:

* https://nominatim.openstreetmap.org, only while you set up an entry,
  to guess your postal code from the latitude and longitude you confirm
* https://data.geo.admin.ch/ for the measurements of the stations, the
  station list, with a solar forecast or a PV plane, the local
  forecasts (only the rows of your forecast point are downloaded), and
  with a pollen station, its pollen
* https://app-prod-ws.meteoswiss-app.ch, the service of the MeteoSwiss
  app, for the forecast of your postal code
* https://api3.geo.admin.ch, the elevation profiles of swisstopo, once
  with a solar forecast or a PV plane and *Terrain horizon* on: the
  lines it asks for cross at the home of Home Assistant, so swisstopo
  sees its position.  Turn *Terrain horizon* off to avoid this.

The diagnostics you download for a bug report leave out your postal code,
the names you chose, the forecast point of the solar forecast and the
terrain horizon (it may tell where the home is).  They
contain the records of the forecast correction: forecasts and
measurements of the weather station by hour, and, if you chose a sensor,
the energy your system produced.

## Origins of this work

This was forked from https://github.com/websylv/homeassistant-meteoswiss because
the original author is unresponsive and the original integration was
broken beyond fixing, and continued as
[Rudd-O/homeassistant-meteoswiss](https://github.com/Rudd-O/homeassistant-meteoswiss).
This repository is a fork of that one, with the solar forecast, the
warnings and the pollen; see [CHANGELOG.md](CHANGELOG.md).  Use this in your Home Assistant by deleting
the original integration, then adding this repository in the
Marketplace (or HACS), and installing the integration from it.

### How to migrate away from websylv's integration

1. First remove any successfully-setup "Meteo Swiss" (note the space) integrations.
2. Uninstall the old integration in the Marketplace (or HACS).
3. Remove the YAML config you might have been using before.
4. Add this repository in the Marketplace (or HACS), then install the integration.  See above for installation instructions.
5. Restart Home Assistant.
6. Now you can add the integration in Devices & Settings.  See above for setup instructions.

## Development

[CONTRIBUTING.md](CONTRIBUTING.md) explains how to set up, test and
release; [AGENTS.md](AGENTS.md) holds the rules of the project and what
to know about the MeteoSwiss services, for people and coding agents.
The tests run offline against recorded answers of MeteoSwiss
(`pytest`), and against the real services with
`pytest -m live --live tests/test_live.py`.

The integration follows the rules of the
[integration quality scale](https://developers.home-assistant.io/docs/core/integration-quality-scale/)
up to the platinum tier: `quality_scale.yaml` lists each rule with its
status, and the reason where a rule does not apply.  Only core
integrations are rated, so the manifest says `custom`, as Home
Assistant shows it for every custom integration.

Changes are listed in [CHANGELOG.md](CHANGELOG.md).  To release, set
`version` in `custom_components/meteoswiss/manifest.json`, add the
changes to the changelog and publish a GitHub release with the tag
`vX.Y.Z`; the Marketplace (and HACS) offers it to users.  Mark test
versions as *pre-release* on GitHub: only users who turned on
*Pre-release* for this repository get them.
