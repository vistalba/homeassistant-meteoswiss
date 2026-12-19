"""Consistency checks for the translation files."""

from __future__ import annotations

import json
import re
import warnings
from pathlib import Path
from typing import Any

import pytest

from .helpers import TRANSLATIONS

LANGUAGES = sorted(p.stem for p in TRANSLATIONS.glob("*.json"))


def _flatten(data: dict[str, Any], prefix: str = "") -> dict[str, str]:
    flat: dict[str, str] = {}
    for key, value in data.items():
        if isinstance(value, dict):
            flat.update(_flatten(value, f"{prefix}{key}."))
        else:
            flat[f"{prefix}{key}"] = value
    return flat


def _load(language: str) -> dict[str, str]:
    path: Path = TRANSLATIONS / f"{language}.json"
    return _flatten(json.loads(path.read_text(encoding="utf-8")))


ENGLISH = _load("en")


# English is the source; German is required as well.  French, Italian and
# Romansh are preferred: every change should translate them, but a missing
# text only warns, and Home Assistant shows the English one.  Other
# languages are optional: kept when contributed, not required.
REQUIRED = ["en", "de"]
PREFERRED = ["fr", "it", "rm"]


def test_required_and_preferred_languages_exist() -> None:
    assert set(REQUIRED + PREFERRED) <= set(LANGUAGES)


@pytest.mark.parametrize("language", REQUIRED)
def test_required_languages_are_complete(language: str) -> None:
    missing = sorted(set(ENGLISH) - set(_load(language)))
    assert missing == [], f"{language} lacks translations"


@pytest.mark.parametrize("language", PREFERRED)
def test_preferred_languages_are_complete(language: str) -> None:
    missing = sorted(set(ENGLISH) - set(_load(language)))
    if missing:
        warnings.warn(
            f"{language} lacks {len(missing)} translations: {', '.join(missing)}",
            stacklevel=1,
        )


@pytest.mark.parametrize("language", LANGUAGES)
def test_no_texts_missing_in_english(language: str) -> None:
    """Every language only translates texts that English has."""
    extra = sorted(set(_load(language)) - set(ENGLISH))
    assert extra == [], f"{language} has texts English lacks"


@pytest.mark.parametrize("language", LANGUAGES)
def test_same_placeholders_as_english(language: str) -> None:
    for key, text in _load(language).items():
        expected = set(re.findall(r"{(\w+)}", ENGLISH.get(key, "")))
        assert set(re.findall(r"{(\w+)}", text)) == expected, key


@pytest.mark.parametrize("language", LANGUAGES)
def test_no_escaped_line_breaks(language: str) -> None:
    """A doubly escaped \\n shows as a backslash and an n instead of a break."""
    for key, text in _load(language).items():
        assert "\\n" not in text, key


def test_production_sensor_says_what_it_is_used_for() -> None:
    """The correction learns from the production (1.7.0b6)."""
    prefix = "config_subentries.solar_forecast.step"
    for step in ("user", "reconfigure"):
        text = ENGLISH[f"{prefix}.{step}.data_description.production_sensor"]
        assert "not used" not in text
        assert "learns from your production" in text
        correction = ENGLISH[f"{prefix}.{step}.data_description.correction"]
        assert "of your production" in correction
