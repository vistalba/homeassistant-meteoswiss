# Contributing

Thank you for helping.  Read [AGENTS.md](AGENTS.md) first: it holds the
rules of the project (no breaking changes, one change per commit with a
test, edge cases, English only, translations, quality scale) and what to
know about the MeteoSwiss services.  This file explains how to work.

## Set up

Python 3.14, as Home Assistant uses.  The tests use
[pytest-homeassistant](https://pypi.org/project/pytest-homeassistant/),
the test package of Home Assistant itself (released with each Home
Assistant version since 2026.11, before that
`pytest-homeassistant-custom-component`); it installs the newest Home
Assistant:

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements_test.txt mypy ruff pre-commit
pip install "$(python -c "import json; print(json.load(open('custom_components/meteoswiss/manifest.json'))['requirements'][0])")"
pre-commit install                  # runs ruff and mypy before each commit
```

To work on the library at the same time, or while the version the
manifest requires is not on PyPI yet, install your checkout of
[hamsclientfork](https://github.com/vistalba/hamsclientfork) instead:
`pip install ../hamsclientfork` (`-e` for an editable install; mypy
finds the types of a non-editable one more reliably).

## Run the checks

```bash
ruff check . && ruff format --check . && mypy
pytest --cov=custom_components.meteoswiss --cov-report=term-missing
pytest -m live --live tests/test_live.py
```

- The tests run offline against answers of MeteoSwiss recorded in
  `tests/fixtures`; the fixture `meteoswiss_api` in `tests/conftest.py`
  serves them to Home Assistant's aiohttp session.  Tests change an
  answer with `meteoswiss_api.replace(...)`.
- CI requires a coverage of 95 %; aim for every new line to be covered.
- The live tests set up the integration for five places against the real
  services.  Run them after changing downloads or parsing.

## Write a change

1. Write the test first, or at least check that it fails without your
   change.  A test that passes either way proves nothing.
2. Test the edge cases listed in AGENTS.md, not only the normal case.
3. If an existing test fails, find out why before touching it.  Change
   its expectation only for an intended change of behaviour, and explain
   it in the commit message.
4. Keep one change per commit, with a message that says what was wrong
   and why the change is right.
5. Update translations (English and German required; French, Italian
   and Romansh preferred; see AGENTS.md), README, CHANGELOG.md and
   `quality_scale.yaml` in the same change where they are affected.

## Check against another Home Assistant version

pytest-homeassistant is released with Home Assistant and pins it, so the
tests run against the newest release.  To check a release candidate or
an older supported version, install `pytest-homeassistant==VERSION` into
a separate virtual environment (it exists from 2026.11 on) and run the
tests there; for older versions run a small script that imports the
integration and exercises the changed code.  Home Assistant logs uses of
deprecated APIs as "Detected code that ...".  Test builds in a real
installation (below) cover the rest.

## Test builds

To test a change in a real Home Assistant before it is merged:

1. Create a branch from your change.  If it needs an unreleased version
   of hamsclientfork, set the requirement in `manifest.json` to the
   archive of that library commit, without spaces, for example
   `hamsclientfork@https://github.com/OWNER/hamsclientfork/archive/COMMIT.zip`;
   Home Assistant installs it from there.  hassfest rejects requirements
   that contain a space.
2. Set `version` in `manifest.json` to a pre-release, such as `1.6.0b1`.
3. Publish a GitHub release with that version as tag, marked as
   *pre-release*, with the branch as target.
4. In Home Assistant 2026.11 or newer: *Settings → Marketplace → Add from
   link* with your repository, turn on the entity *Pre-release* of the
   repository's device (*Settings → Devices & services → Marketplace*),
   and install the version.  On older versions use HACS with *Show beta
   versions*.

Never merge a test build: its version is a pre-release, and its
requirement may point to a library commit that is not released.

## Pull requests

Fill in the checklist of the pull request template.  Work that depends
on an open pull request builds on its branch; say so in the description,
and which commits are new.

## Release

Set `version` in `manifest.json`, move the changes in CHANGELOG.md under
that version, and publish a GitHub release with the tag `vX.Y.Z`.  A
version that needs a new hamsclientfork is released after that library
version: pinned with `==` when it is on PyPI, else with the archive of
the library's release commit, as for a test build.  That commit has to
stay on the library's main branch (merge, do not squash or rebase).
