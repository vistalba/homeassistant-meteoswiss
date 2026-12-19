"""Fixtures for the MeteoSwiss integration tests.

Remote services are mocked at the HTTP level with responses recorded on
2026-12-03 around 09:20 UTC, and the local forecasts (solar forecast) on
2026-12-05 at 05:18 UTC, so the real hamsclientfork library runs against
realistic data.  Tests marked ``live`` use the real services and
only run with ``--live``.
"""

from __future__ import annotations

import functools
import json
import lzma
import re
from collections.abc import Callable, Generator
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import aiohttp
import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)
from yarl import URL

from custom_components.meteoswiss.const import (
    CONF_FORECAST_NAME,
    CONF_POSTCODE,
    CONF_PRECIPITATION_STATION,
    CONF_REAL_TIME_NAME,
    CONF_REAL_TIME_PRECIPITATION_NAME,
    CONF_STATION,
    CONF_UPDATE_INTERVAL,
)
from custom_components.meteoswiss.horizon import (
    HORIZON_DISTANCE,
    NEAR_LINE_DISTANCE,
    PROFILE_URL,
    profile_lines,
)

FIXTURES = Path(__file__).parent / "fixtures"

# Moment the fixtures were recorded; tests that depend on time freeze it here.
RECORDED_AT = "2026-12-03T09:25:00+00:00"

CURRENT_CONDITION_URL = (
    "https://data.geo.admin.ch/ch.meteoschweiz.messwerte-aktuell/VQHA80.csv"
)
CURRENT_PRECIPITATION_URL = (
    "https://data.geo.admin.ch/ch.meteoschweiz.messwerte-aktuell/VQHA98.csv"
)
STATION_URL = (
    "https://data.geo.admin.ch/ch.meteoschweiz.messnetz-automatisch/"
    "ch.meteoschweiz.messnetz-automatisch_fr.csv"
)
FORECAST_RE = re.compile(
    r"https://app-prod-ws\.meteoswiss-app\.ch/v2/forecast\?plz=(\d+)00.*"
)
PLZ_DETAIL_RE = re.compile(
    r"https://app-prod-ws\.meteoswiss-app\.ch/v2/plzDetail\?plz=(\d+)00.*"
)
NOMINATIM_RE = re.compile(r"https://nominatim\.openstreetmap\.org/reverse\?.*")

# Local forecasts (solar forecast): the catalogue item of 2026-12-05 with
# the runs 00 to 05 UTC, the point list, and the radiation files of the
# run of 05 UTC, reduced to weather stations and the postal codes of the
# test locations.  Other days have no item yet (404).  The low cloud cover
# and weather symbol files of the same run were recorded on 2026-12-08 at
# 04:10 UTC (same checksums as in the item), reduced to the same points.
SOLAR_RECORDED_AT = "2026-12-05T05:20:00+00:00"
SOLAR_RUN = "2026-12-05T05:00:00+00:00"
LOCAL_FORECAST_BASE = "https://data.geo.admin.ch/ch.meteoschweiz.ogd-local-forecasting"
LOCAL_FORECAST_ITEM_URL = (
    "https://data.geo.admin.ch/api/stac/v1/collections/"
    "ch.meteoschweiz.ogd-local-forecasting/items/20261205-ch"
)
LOCAL_FORECAST_ITEM_RE = re.compile(
    r"https://data\.geo\.admin\.ch/api/stac/v1/collections/"
    r"ch\.meteoschweiz\.ogd-local-forecasting/items/\d{8}-ch"
)
LOCAL_FORECAST_POINTS_URL = (
    f"{LOCAL_FORECAST_BASE}/ogd-local-forecasting_meta_point.csv"
)
LOCAL_FORECAST_FILE_RE = re.compile(
    re.escape(LOCAL_FORECAST_BASE)
    + r"/\d{8}-ch/vnut12\.lssw\.\d{12}\."
    + r"(gre000h0|ods000h0|sre000h0|nprolohs|jww003i0)\.csv"
)
RANGE_RE = re.compile(r"bytes=(\d+)-(\d+)")

# Elevation profiles of swisstopo for the terrain horizon, recorded on
# 2026-12-19 at 10:47 UTC: the 18 lines of horizon.profile_lines() of two
# places, reduced to the heights and distances of the points; the 18 lines
# of the terrain nearby (NEAR_LINE_DISTANCE, near_profiles) were recorded
# on 2026-12-19 too, later (near_recorded).
HORIZON_PLACES = {
    "Solothurn": "horizon/solothurn.json.xz",
    "Sion": "horizon/sion.json.xz",
}
PROFILE_RE = re.compile(re.escape(PROFILE_URL) + r"\?.*")

# Pollen (Open Government Data), recorded on 2026-12-19 at 11:14 UTC: the
# station list and the hours of the day of Bern (to 10:00 UTC) and Zürich
# (to 09:00 UTC), all 0 in winter.  The hours of Bern of 2026-10-02 to
# 08:00 UTC, with grass pollen, come from the file of the recent days.
POLLEN_RECORDED_AT = "2026-12-19T11:14:00+00:00"
POLLEN_BASE = "https://data.geo.admin.ch/ch.meteoschweiz.ogd-pollen"
POLLEN_STATIONS_URL = f"{POLLEN_BASE}/ogd-pollen_meta_stations.csv"
POLLEN_RE = re.compile(re.escape(POLLEN_BASE) + r"/(\w+)/ogd-pollen_\w+_h_now\.csv")

# name: (postal code, latitude, longitude, weather station, rain station)
LOCATIONS = {
    "Solothurn": (4500, 47.2088, 7.5323, "GRE", "WHF"),
    "Grenchen": (2540, 47.1921, 7.3958, "GRE", "NEB"),
    "Zürich": (8001, 47.3769, 8.5417, "SMA", "WAG"),
    "Ulrichen": (3988, 46.5050, 8.3080, "ULR", "FIT"),
    "Lugano": (6900, 46.0037, 8.9511, "LUG", "CTO"),
}

# Config entry data as created by the setup flow of the released versions.
SOLOTHURN_ENTRY_DATA: dict[str, Any] = {
    CONF_POSTCODE: 4500,
    CONF_FORECAST_NAME: "Solothurn",
    CONF_UPDATE_INTERVAL: 5,
    CONF_STATION: "GRE",
    CONF_REAL_TIME_NAME: "Grenchen",
    CONF_PRECIPITATION_STATION: "WHF",
    CONF_REAL_TIME_PRECIPITATION_NAME: "Riedholz",
}


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--live",
        action="store_true",
        default=False,
        help="run tests against the real MeteoSwiss services",
    )


def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> None:
    if config.getoption("--live"):
        return
    skip_live = pytest.mark.skip(reason="needs --live")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip_live)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Enable custom integrations in all tests."""


def _forecast(url: str) -> tuple[int, dict[str, str], bytes]:
    match = FORECAST_RE.match(url)
    assert match is not None
    path = FIXTURES / f"forecast_{match.group(1)}.json"
    if not path.exists():
        path = FIXTURES / "forecast_1000.json"  # MeteoSwiss answer: unknown
    return 200, {"Content-Type": "application/json"}, path.read_bytes()


_LOCAL_FORECAST_FILES: dict[str, bytes] = {}


def local_forecast_file(parameter: str) -> bytes:
    """Return a recorded radiation file of the local forecasts."""
    if parameter not in _LOCAL_FORECAST_FILES:
        _LOCAL_FORECAST_FILES[parameter] = lzma.decompress(
            fixture_bytes(f"local_forecast_{parameter}.csv.xz")
        )
    return _LOCAL_FORECAST_FILES[parameter]


def _local_forecast_file(url: str) -> tuple[int, dict[str, str], bytes]:
    match = LOCAL_FORECAST_FILE_RE.match(url)
    assert match is not None
    return 200, {"Content-Type": "text/csv"}, local_forecast_file(match.group(1))


def _plz_detail(url: str) -> tuple[int, dict[str, str], bytes]:
    match = PLZ_DETAIL_RE.match(url)
    assert match is not None
    path = FIXTURES / f"plzdetail_{match.group(1)}.json"
    if not path.exists():
        return 404, {"Content-Type": "text/plain"}, b"not recorded"
    return 200, {"Content-Type": "application/json"}, path.read_bytes()


@functools.cache
def horizon_recording(place: str) -> dict[str, Any]:
    """Return the recorded profiles of a place of HORIZON_PLACES."""
    data: dict[str, Any] = json.loads(
        lzma.decompress(fixture_bytes(HORIZON_PLACES[place]))
    )
    return data


@functools.cache
def _recorded_profiles() -> dict[str, list[Any]]:
    """Return the recorded profiles by the geometry asked for."""
    profiles = {}
    for place in HORIZON_PLACES:
        recording = horizon_recording(place)
        for length, key in (
            (HORIZON_DISTANCE, "profiles"),
            (NEAR_LINE_DISTANCE, "near_profiles"),
        ):
            lines = profile_lines(recording["latitude"], recording["longitude"], length)
            for line, profile in zip(lines, recording[key], strict=True):
                geometry = json.dumps({"type": "LineString", "coordinates": line})
                profiles[geometry] = profile
    return profiles


def _profile(url: str) -> tuple[int, dict[str, str], bytes]:
    geometry = URL(url).query["geom"]
    profile = _recorded_profiles().get(geometry)
    if profile is None:
        return 404, {"Content-Type": "text/plain"}, b"not recorded"
    return 200, {"Content-Type": "application/json"}, json.dumps(profile).encode()


def _pollen(url: str) -> tuple[int, dict[str, str], bytes]:
    match = POLLEN_RE.match(url)
    assert match
    name = f"pollen_{match.group(1)}_h_now.csv"
    if not (FIXTURES / name).exists():
        return 404, {"Content-Type": "text/html"}, b"Not Found"
    return 200, {"Content-Type": "binary/octet-stream"}, fixture_bytes(name)


def _nominatim(url: str) -> tuple[int, dict[str, str], bytes]:
    name = "nominatim_2540.json" if "lat=47.19" in url else "nominatim_4500.json"
    return 200, {"Content-Type": "application/json"}, fixture_bytes(name)


type Answer = tuple[int, dict[str, str], bytes]
type Route = str | re.Pattern[str]


@dataclass
class Call:
    """A request made to a mocked service."""

    request: SimpleNamespace
    # Headers of the request, such as Range.
    headers: dict[str, str]
    # Always "aiohttp" (the session of Home Assistant); tests check it.
    library: str


class MeteoSwissAPI:
    """Recorded answers of the remote services, served to aiohttp.

    Tests change an answer with :meth:`replace` and see the requests made
    in :attr:`calls`.
    """

    def __init__(self) -> None:
        self.calls: list[Call] = []
        self._routes: dict[Route, Callable[[str], Answer] | Exception] = {
            FORECAST_RE: _forecast,
            PLZ_DETAIL_RE: _plz_detail,
            NOMINATIM_RE: _nominatim,
            PROFILE_RE: _profile,
            LOCAL_FORECAST_FILE_RE: _local_forecast_file,
            POLLEN_RE: _pollen,
        }
        self.replace(
            LOCAL_FORECAST_ITEM_URL,
            body=fixture_bytes("local_forecast_item_20261205.json"),
            content_type="application/geo+json",
        )
        self.replace(LOCAL_FORECAST_ITEM_RE, status=404, body=b"{}")
        for url, name in (
            (CURRENT_CONDITION_URL, "VQHA80.csv"),
            (CURRENT_PRECIPITATION_URL, "VQHA98.csv"),
            (STATION_URL, "stations_fr.csv"),
            (LOCAL_FORECAST_POINTS_URL, "local_forecast_points.csv"),
            (POLLEN_STATIONS_URL, "pollen_stations.csv"),
        ):
            self.replace(
                url, body=fixture_bytes(name), content_type="binary/octet-stream"
            )
        self._recorded = dict(self._routes)

    def restore(self, url: Route) -> None:
        """Answer requests to url with the recording again."""
        self._routes[url] = self._recorded[url]

    def replace(
        self,
        url: Route,
        *,
        body: bytes | Exception = b"",
        status: int = 200,
        content_type: str = "text/plain",
    ) -> None:
        """Answer requests to url with body (or raise it) and status."""
        if isinstance(body, Exception):
            self._routes[url] = body
            return
        answer: Answer = (status, {"Content-Type": content_type}, body)
        self._routes[url] = lambda _url: answer

    def answer(
        self, url: str, library: str, headers: dict[str, str] | None = None
    ) -> Answer:
        """Return the answer to a request, or raise the configured error.

        Like data.geo.admin.ch, answers a range request of a whole answer
        with the part asked for (206).
        """
        headers = dict(headers or {})
        self.calls.append(Call(SimpleNamespace(url=url), headers, library))
        for route, handler in self._routes.items():
            if (
                route.match(url)
                if isinstance(route, re.Pattern)
                else url.split("?")[0] == route
            ):
                if isinstance(handler, Exception):
                    raise handler
                return _apply_range(handler(url), headers.get("Range"))
        raise AssertionError(f"no recorded answer for {url}")


class MockResponse(AiohttpClientMockResponse):  # type: ignore[misc]
    """A recorded answer with the Content-Length of aiohttp responses."""

    @property
    def content_length(self) -> int | None:
        return len(self.response)


def _apply_range(answer: Answer, requested: str | None) -> Answer:
    status, headers, body = answer
    if requested is None or status != 200:
        return answer
    match = RANGE_RE.fullmatch(requested)
    assert match is not None, requested
    start, end = int(match.group(1)), int(match.group(2))
    if start >= len(body):
        return 416, {}, b""
    end = min(end, len(body) - 1)
    return (
        206,
        {**headers, "Content-Range": f"bytes {start}-{end}/{len(body)}"},
        body[start : end + 1],
    )


@pytest.fixture
def meteoswiss_api(
    aioclient_mock: AiohttpClientMocker,
) -> Generator[MeteoSwissAPI]:
    """Serve recorded answers for every remote service."""
    api = MeteoSwissAPI()

    async def async_answer(
        method: str, url: URL, data: Any
    ) -> AiohttpClientMockResponse:
        try:
            request_headers = aioclient_mock.mock_calls[-1][3]
            status, headers, body = api.answer(str(url), "aiohttp", request_headers)
        except aiohttp.ClientError as exc:
            return AiohttpClientMockResponse(method, url, exc=exc)
        return MockResponse(method, url, status=status, response=body, headers=headers)

    aioclient_mock.get(re.compile(".*"), side_effect=async_answer)
    yield api
