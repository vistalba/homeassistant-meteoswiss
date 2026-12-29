# Guide for contributors and coding agents

This file is for anyone changing this repository, people and AI agents
alike.  It states the rules of the project and the knowledge that is not
obvious from the code.  [CONTRIBUTING.md](CONTRIBUTING.md) explains the
setup and the commands step by step.

## What this is

A Home Assistant custom integration for the public data of MeteoSwiss:
a weather entity with the forecast of a Swiss postal code, and sensors
with the measurements of up to two real-time stations.  The MeteoSwiss
services are free; treat them with care.

The data comes from the library
[hamsclientfork](https://github.com/vistalba/hamsclientfork), a fork of
[Rudd-O/hamsclientfork](https://github.com/Rudd-O/hamsclientfork).  Change the
library when the problem is in fetching or parsing MeteoSwiss data, the
integration when it is in Home Assistant.  The manifest pins the library
with `==` to a version on PyPI, or, while the library version is not on
PyPI, to the archive of its release commit (a full commit ID, never a
branch or tag); a release of the integration that needs new library
code waits until that library version is released.

| File | Role |
|---|---|
| `__init__.py` | setup, unload, migration of config entries, removal of stale devices and repair issues |
| `coordinator.py` | one update per entry: forecast and measurements, kept separately when one part fails; repair issues |
| `downloads.py` | downloads shared by all entries (measurement files, forecasts, station list, local forecast points, runs and rows), with time-to-live and no cached errors |
| `config_flow.py` | setup (3 steps), reconfiguration, options, YAML import; subentry flows of the solar forecast and the PV planes |
| `solar.py` | position of the sun and PV yield of an hour, glass reflection, sun behind the terrain horizon; pure functions, no Home Assistant |
| `horizon.py` | terrain horizon of the home from the elevation profiles of swisstopo, stored once for all entries |
| `solar_coordinator.py` | solar forecast of an entry: new runs, checksums, stored forecast with 30 days of history, energy of the planes, repair issues |
| `correction.py` | correction of the PV forecast by the weather situation (beta): day records, runs and their leads, weather classes, weighted quantiles; pure functions, no Home Assistant |
| `calibration.py` | comparison of the production with the energy expected from the measured radiation (plant factor, beta); samples of the correction from the production, days of snow; pure functions, no Home Assistant |
| `solar_history.py` | records of the correction, one store per year, ten years |
| `solar_sensor.py` | sensors of the solar forecast device and of each PV plane |
| `energy.py` | forecast production of the energy dashboard |
| `sensor.py`, `weather.py`, `entity.py` | entities, their devices and identifiers |
| `weather_warnings.py` | types of the warnings, warnings with their details, language of the texts; pure functions |
| `pollen_coordinator.py`, `pollen_sensor.py` | pollen of the station of the pollen subentry and their sensors |
| `diagnostics.py` | diagnostics with the postal code and names redacted |
| `quality_scale.yaml` | the status of every rule of the integration quality scale |
| `translations/*.json` | `en.json` is the source; see rule 6 for the languages |

## Rules

1. **No breaking changes.**  Entity IDs, unique IDs, units, state classes
   and history of existing installations must stay.  `tests/test_compat.py`
   guards this with the released version's entities and a recorded
   installation, in metric and US customary units.  Never loosen it; add
   to it.
2. **Supported Home Assistant versions** are those from `hacs.json`
   (`homeassistant`) to the newest release.  Code must work on all of
   them.  When Home Assistant deprecates an API, use a way that works on
   the oldest and the newest version (for example, the integration builds
   device identifiers itself instead of reading `DeviceInfo`, which
   changed from a dict to a dataclass in 2026.12).
3. **One change per commit**, with a message that says what was wrong
   and why the change is right.  Every bug fix and feature comes with a
   test that fails without it; run that check before committing.  No
   attribution to AI tools in commits and pull requests: no
   `Co-Authored-By` or session trailers, no "Generated with" lines.
4. **Tests are quality assurance, not an obstacle.**  When a test fails,
   first find out whether the code or the test is wrong.  Change a test's
   expectation only when the expected behaviour changed on purpose, and
   say so in the commit message.  Never delete, skip or weaken a test to
   get a green run.
5. **Cover the edge cases**, not only the happy path.  For every change
   think about, and test where it applies:
   - missing, empty, `None` or `-` values; unknown codes; a station that
     stops reporting; a postal code without forecast;
   - network errors, HTTP errors, timeouts, answers in XML instead of
     JSON, and changed data formats;
   - only one of forecast and measurements failing; the first update
     failing; recovery after an outage;
   - limits of settings (just below, at and above them) and entries of
     older versions with values that are no longer allowed;
   - time: frozen time in tests, outdated data, data starting in the
     future, the hour in progress, local midnight and UTC;
   - several entries sharing downloads; reloads, reconfiguration and
     removal; upgrades from the released version;
   - other unit systems and languages.
6. **English only** in code, comments, docstrings, commit messages, the
   README and other documents.  User-facing texts go into
   `translations/en.json`.  Languages:
   - **required**: English (`en`) and German (`de`); a missing text
     fails the tests;
   - **preferred**: French (`fr`), Italian (`it`) and Romansh (`rm`);
     translate every new text, a missing one only warns;
   - **optional**: any other language, such as Spanish (`es`) and
     Norwegian (`nb`); kept when contributed, not required.  Home
     Assistant shows the English text where one is missing.

   `tests/test_translations.py` checks this, and that every language
   only has texts English has, with the same placeholders.
7. **Spare MeteoSwiss.**  Download what entries can share once
   (`downloads.py`); keep the minimum update interval of five minutes;
   download extra data only when it is shown.
8. **Quality scale.**  `quality_scale.yaml` lists every rule; a rule that
   is `todo` or `exempt` needs a comment with the reason
   (`tests/test_quality_scale.py`).  Keep it true when you change things.
   The manifest says `custom`: Home Assistant shows every custom
   integration as `custom` whatever its manifest says, and only rates
   core integrations; the tier the rules reach is in
   `quality_scale.yaml` and in the README.
9. **Documentation follows the code** in the same change: README
   (settings, defaults and limits, which `tests/test_docs.py` compares
   with the code), CHANGELOG.md, and this file when a rule or a piece of
   knowledge changes.
10. **Security and privacy.**  No secrets in the repository.  Diagnostics
    redact the postal code and the names users chose
    (`tests/test_diagnostics.py`).  Logs end up in bug reports: the
    position of the user (latitude, longitude) is only logged at debug
    level.  Validate user input in the flows.  All URLs use HTTPS.

## Knowledge about the MeteoSwiss services

- **Forecast** (`app-prod-ws.meteoswiss-app.ch/v2/forecast`): answers some
  requests with XML (`application/xhtml+xml`) instead of JSON, and caches
  answers per URL; a browser `Accept` header gets XML.  The library asks
  for JSON and reads XML answers, which hold the same data.
- **Detailed forecast** (`v2/plzDetail`, used by the library's
  `get_plz_detail()`): three-hour weather symbols and the probability of
  precipitation.  The symbols start at `graph.start` (local midnight),
  not at `startLowResolution`; night symbols (1xx) fall on night hours.
  It also has the warnings with time, text and links; the header
  `Accept-Language` chooses the language of the texts (same URL).
  Download it only when it is shown: for hourly forecasts and while the
  forecast lists warnings.
- **Warnings** (`warningsOverview` of the forecast): type and level 1 to
  5.  The types are not documented; 0 wind, 2 rain, 3 snow and
  8 avalanches were recorded with texts on 2026-12-19, the others come
  from users (upstream #57: 1 thunderstorm, 4 slippery roads, 5 frost,
  7 heat, 9 earthquake, 10 forest fire, 11 flood); 6 is unknown.  The
  overview includes warnings that start later.
- **Pollen** (`ch.meteoschweiz.ogd-pollen`): 15 stations, a small file
  per station with the hours of the current UTC day (empty just after
  midnight UTC), each hour published some 40 minutes after its end, UTC
  at the end of the hour.  Download it only for entries with a pollen
  subentry.  No pollen forecast in the open data.
- **Measurements** (`data.geo.admin.ch`, `VQHA80.csv` weather network,
  `VQHA98.csv` precipitation network): one file for all stations, updated
  every ten minutes.  Each row carries the time of the measurement (UTC).
  Stations of the precipitation network only measure rain.
- **Station list** (`ch.meteoschweiz.messnetz-automatisch_fr.csv`):
  column names in French; station types decide which list a station is
  offered in.
- **Local forecasts** (`ch.meteoschweiz.ogd-local-forecasting`, used by
  the solar forecast): one catalogue item per UTC day with an hourly run,
  published some minutes after the hour, often with the same files as the
  run before (same `file:checksum`: nothing to download).  Each file
  holds one parameter for all points (up to 33 MB); the library reads the
  rows of one point with range requests.  Times are UTC at the **end** of
  the hour: the value of 11:00 is the mean of 10:00 to 11:00, stored by
  the integration under its start.  Postal code points have the ID postal
  code × 100 plus a counter; not every postal code has one.  The
  temperature file is not sorted by point, so the temperature correction
  uses the hourly forecast of the app instead.
- **Fog** (Hochnebel): the radiation forecast often expects two to three
  times the measured radiation on fog days of the Swiss Plateau (recorded
  in December 2026 at Grenchen and Koppigen), also the day before.  The
  forecast correction (`correction.py`) learns this per weather class and
  lead from the records of the entry; the ten-minute radiation of a
  station (`gre000z0`) is the mean of the ten minutes **before** its time.
  The radiation forecast does not show fog, but the low cloud cover
  (`nprolohs`) and the weather symbol (`jww003i0`) of the local forecast
  do; their files are sorted by point ID as a number, not as text like
  the radiation files (the library knows both orders).  Correct a run by
  what runs of the same lead missed: a run of the morning that already
  sees the fog must not get the factor of the day before.
- **Terrain horizon** (`api3.geo.admin.ch/rest/services/profile.json`,
  swisstopo, not MeteoSwiss): heights along a line in LV95 (`sr=2056`),
  `alts` with `COMB`, `DTM2` and `DTM25`, and `dist` from the start;
  `nb_points` is a wish, the service may answer with fewer points.
  The heights are the terrain, without buildings and trees.  It
  also answers outside Switzerland (status 203) where its models reach.
  Spare it like MeteoSwiss: once per home, one request after the other.
- Record new test data from the real services into `tests/fixtures`
  (with the time of recording); do not invent answers.  To compare two
  formats, record them at the same time, with a different URL each.

## Knowledge about Home Assistant

- **Stores** (`homeassistant.helpers.storage.Store`) are written as
  indented JSON, one value of a list per line, and the whole file at
  every save.  Keep data that grows, like the records of the correction,
  compact: values by the hour as one string per series, not a key or a
  line per hour (`correction.py`, `DayRecord.as_dict`); a test checks the
  size of a year as Home Assistant writes it.  Save with a delay
  (`async_delay_save`), not at every measurement.
- **Weather forecasts** reach the cards through subscriptions, not
  through the state: after each update the weather entity has to call
  `async_update_listeners`, or the cards keep the first forecast until a
  reload (upstream issues #76 and #85).

## Testing

- `pytest` runs offline against recorded answers (`tests/conftest.py`,
  fixture `meteoswiss_api`).  Coverage must stay above 95 %.  The
  recorded local forecasts are reduced to the weather stations and the
  postal codes of the test places; keep new recordings reduced the same
  way, never commit a whole file.
- `pytest -m live --live tests/test_live.py` runs the setup flow against
  the real services for five places.  Run it after changes to downloads
  or parsing.
- `ruff check .`, `ruff format --check .` and `mypy` (strict) must pass.
- The tests use `pytest-homeassistant`, the test package of Home
  Assistant (since 2026.11; it replaced
  `pytest-homeassistant-custom-component`).  It is released with each
  Home Assistant version and pins it; import its helpers from
  `pytest_homeassistant`.  It needs `-p no:respx` (`pyproject.toml`), and
  its `hass` fixture loads the registries without reading `hass_storage`:
  a test of a recorded installation starts with `load_registries` False
  and loads them itself (`tests/test_compat.py`).  Check other Home
  Assistant versions as described in CONTRIBUTING.md.
- Before a pull request, test a build in a real Home Assistant
  (CONTRIBUTING.md, "Test builds").

## References

- [Integration quality scale](https://developers.home-assistant.io/docs/core/integration-quality-scale/)
  and its rules
- [Home Assistant developer documentation](https://developers.home-assistant.io/)
- [Marketplace documentation](https://contributors.home-assistant.io/marketplace/)
  (repository structure, releases, validation)
- The `ha-integration-dev` skill of
  [vistalba/aurora-smart-home](https://github.com/vistalba/aurora-smart-home),
  a fork of tonylofgren/aurora-smart-home, as a checklist; the rules of
  this file take precedence.
