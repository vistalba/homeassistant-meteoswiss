"""Weather warnings of MeteoSwiss for the postal code of an entry.

The forecast lists type and level of each warning (warningsOverview); the
detailed forecast adds the time, the text and links.  MeteoSwiss does not
document the types of the app's interface.  Types 0 (wind), 2 (rain),
3 (snow) and 8 (avalanches) were recorded with their texts on 2026-12-19;
the others were identified by users from texts and links of warnings
(Rudd-O/homeassistant-meteoswiss#57).  Type 6 is not known.  Levels are
the danger levels of MeteoSwiss, 1 (no or minimal danger) to 5 (very
great danger).

Pure functions, no Home Assistant.
"""

from __future__ import annotations

from typing import TypedDict

from hamsclientfork.client import WarningDetail, WeatherWarning

# Keys of the types; they are states of the warning sensor and must not
# change.
WARNING_TYPES: dict[int, str] = {
    0: "wind",
    1: "thunderstorm",
    2: "rain",
    3: "snow",
    4: "slippery_roads",
    5: "frost",
    7: "heat",
    8: "avalanches",
    9: "earthquake",
    10: "forest_fire",
    11: "flood",
}
UNKNOWN_TYPE = "unknown"
NO_WARNING = "none"
WARNING_STATES = [NO_WARNING, *WARNING_TYPES.values(), UNKNOWN_TYPE]

# Languages of the texts of the warnings; others get English.  Romansh
# speakers read German texts more easily than English ones.
DETAIL_LANGUAGES = {"de": "de", "fr": "fr", "it": "it", "en": "en", "rm": "de"}


class ShownWarning(TypedDict):
    """A warning as the sensors show it."""

    type: str
    type_code: int
    level: int
    # None without the detailed forecast.
    valid_from: str | None
    valid_to: str | None
    outlook: bool | None
    text: str | None
    links: list[dict[str, str]]


def detail_language(language: str | None) -> str:
    """Return the language to ask the texts of warnings in."""
    base = (language or "").split("-")[0].split("_")[0].lower()
    return DETAIL_LANGUAGES.get(base, "en")


def type_key(code: int) -> str:
    """Return the key of a type of warning."""
    return WARNING_TYPES.get(code, UNKNOWN_TYPE)


def warnings_of(
    overview: list[WeatherWarning], details: list[WarningDetail] | None
) -> list[ShownWarning]:
    """Return the warnings, with their details where there are any.

    Each warning of the overview takes the first detail of the same type
    and level not taken yet; one without, as when the two answers are of
    different times, has no details.
    """
    unused = list(details or [])
    result = []
    for warning in overview:
        detail = next(
            (
                d
                for d in unused
                if (d["warnType"], d["warnLevel"])
                == (warning["warnType"], warning["warnLevel"])
            ),
            None,
        )
        if detail is not None:
            unused.remove(detail)
        valid_from = detail["validFrom"] if detail else None
        valid_to = detail["validTo"] if detail else None
        result.append(
            ShownWarning(
                type=type_key(warning["warnType"]),
                type_code=warning["warnType"],
                level=warning["warnLevel"],
                valid_from=valid_from.isoformat() if valid_from else None,
                valid_to=valid_to.isoformat() if valid_to else None,
                outlook=detail["outlook"] if detail else None,
                text=detail["text"] if detail else None,
                links=[
                    {"text": link["text"], "url": link["url"]}
                    for link in (detail["links"] if detail else [])
                ],
            )
        )
    return result


def most_severe(warnings: list[ShownWarning]) -> ShownWarning | None:
    """Return the warning of the highest level, the first of equal ones."""
    if not warnings:
        return None
    return max(warnings, key=lambda w: w["level"])
