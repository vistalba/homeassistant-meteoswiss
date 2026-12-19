## What and why

<!-- What was wrong or missing, and why this change is the right fix.
Link issues with "Fixes #123". -->

## How it was tested

<!-- Tests added, the check that they fail without the change, live
tests, test build in a real Home Assistant (version), other unit systems
or languages. -->

## Checklist

- [ ] Each commit is one change, with a message saying what and why.
- [ ] New behaviour and fixes have tests that fail without the change.
- [ ] Edge cases are tested (see AGENTS.md), not only the normal case.
- [ ] No existing test was weakened, skipped or changed just to pass; an
      intended change of an expectation is explained in its commit.
- [ ] `tests/test_compat.py` passes unchanged: entity IDs, unique IDs,
      units and history of existing installations stay.
- [ ] `ruff check .`, `ruff format --check .`, `mypy` and `pytest` pass;
      coverage stays above 95 %.
- [ ] Live tests run if downloads or parsing changed
      (`pytest -m live --live tests/test_live.py`).
- [ ] Works on the oldest supported Home Assistant (`hacs.json`) and the
      newest release.
- [ ] User-facing texts are in `translations/en.json` and `de.json`, and
      preferably in `fr.json`, `it.json` and `rm.json`.
- [ ] README, CHANGELOG.md and `quality_scale.yaml` are updated where
      affected.
- [ ] Code, comments and documents are in English.
- [ ] No secrets; no personal data (position, postal code, names) in
      warnings or diagnostics.
