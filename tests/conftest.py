"""Shared pytest fixtures for the Elenia integration tests.

The fake Elenia answers are built from the shapes of real (redacted) answers,
keeping only the fields the integration uses. Every personal value is
obviously fake.
"""

from collections.abc import Generator
from http.cookies import SimpleCookie
from typing import Any
from unittest.mock import patch

import pytest
from aiohttp import ClientSession
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, EVENT_HOMEASSISTANT_CLOSE
from homeassistant.core import HomeAssistant
from homeassistant.helpers.json import json_dumps
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)
from yarl import URL

# Import the repo's custom_components package before Home Assistant puts its
# test config dir first on sys.path; otherwise the plugin's empty
# testing_config/custom_components shadows ours and "elenia" isn't found.
import custom_components  # noqa: F401
from custom_components.elenia.const import (
    AINA_API_URL,
    CONF_CUSTOMER_ID,
    CONF_GSRN,
    CONF_PRICE_SENSOR_FOR_EACH_HOUR,
    CONF_RELAY_SENSOR_FOR_EACH_HOUR,
    CUSTOMER_DATA_URL,
    DOMAIN,
    METER_READING_URL,
    RELAY_CONTROL_URL,
    RELAY_MARKET_URL,
)

# Obviously fake identifiers: never real Aina accounts, customers or GSRNs.
FAKE_EMAIL = "aina-user@example.invalid"
FAKE_PASSWORD = "fake-password"
FAKE_CUSTOMER_ID = "FAKE-CUSTOMER-1"
FAKE_GSRN = "000000000000000001"
FAKE_SERIALNUMBER = "FAKE-SERIAL-1"
FAKE_USER_ID = "fake-user-id"

CSRF_URL = f"{AINA_API_URL}/csrf-token"
LOGIN_URL = f"{AINA_API_URL}/auth/login/credentials-authentication"
CUSTOMERSHIPS_URL = f"{AINA_API_URL}/customerships"
APPLICATIONS_TOKEN_URL = f"{AINA_API_URL}/auth/access/token/{FAKE_USER_ID}/v2/bearer"

# Aina rotates the CSRF cookie on login.
CSRF_BEFORE_LOGIN = "fake-csrf-before-login"
CSRF_AFTER_LOGIN = "fake-csrf-after-login"


def aina_cookie(name: str, value: str) -> tuple[str, str]:
    """A Set-Cookie header as Aina sends it (for the whole Aina domain)."""
    return ("Set-Cookie", f"{name}={value}; Domain=.aina.elenia.fi; Path=/; Secure")


@pytest.fixture
def aioclient_mock() -> Generator[AiohttpClientMocker]:
    """The usual HTTP mock, but with a real cookie jar.

    Set-Cookie headers of mocked answers are stored in the session's cookie
    jar, as aiohttp does, so the Aina CSRF cookie handling is exercised.
    """
    mocker = AiohttpClientMocker()

    def create_session(hass: HomeAssistant, *args: Any, **kwargs: Any) -> ClientSession:
        session = ClientSession(json_serialize=json_dumps)

        async def request(method: str, str_or_url: Any, **request_kwargs: Any):
            response = await mocker.match_request(method, str_or_url, **request_kwargs)
            cookies: SimpleCookie = SimpleCookie()
            for header in response.headers.getall("Set-Cookie", ()):
                cookies.load(header)
            session.cookie_jar.update_cookies(cookies, URL(str(str_or_url)))
            return response

        object.__setattr__(session, "_request", request)

        async def close_session(event: Any) -> None:
            await session.close()

        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_CLOSE, close_session)
        return session

    with patch(
        "homeassistant.helpers.aiohttp_client._async_create_clientsession",
        side_effect=create_session,
    ):
        yield mocker


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Let Home Assistant load custom_components/elenia in every test."""
    yield


@pytest.fixture
def mock_config_entry() -> MockConfigEntry:
    """A config entry tracking the fake metering point."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Elenia",
        data={
            CONF_USERNAME: FAKE_EMAIL,
            CONF_PASSWORD: FAKE_PASSWORD,
            CONF_CUSTOMER_ID: FAKE_CUSTOMER_ID,
            CONF_GSRN: FAKE_GSRN,
            CONF_PRICE_SENSOR_FOR_EACH_HOUR: False,
            CONF_RELAY_SENSOR_FOR_EACH_HOUR: False,
        },
    )


def fake_customerships() -> dict:
    """The Aina customerships answer, reduced to the user ID."""
    return {"data": {"user": {"userId": FAKE_USER_ID}, "mandatedUsers": []}}


def fake_applications_token() -> dict:
    return {"data": {"token": "fake-applications-token"}}


def fake_metering_point() -> dict:
    return {
        "gsrn": FAKE_GSRN,
        "device_serialnumber": FAKE_SERIALNUMBER,
        "fusesize": "Fake 3x25A",
        "address": {"streetaddress": "1 Fake Street"},
        "device": {"name": "Fake Meter Model"},
    }


def fake_customer_data(metering_points: list[dict] | None = None) -> dict:
    """Customer data with one customer and (by default) one metering point."""
    if metering_points is None:
        metering_points = [fake_metering_point()]
    return {
        "token": "fake-customer-token",
        "customer_datas": {FAKE_CUSTOMER_ID: {"meteringpoints": metering_points}},
    }


def fake_meter_readings() -> list[dict]:
    """Two 5-minute meter readings; the latest has a total of 1234 Wh."""
    return [
        {"dt": "2026-01-01T00:00:00", "a": 1000, "a1": 300, "a2": 300, "a3": 400},
        {"dt": "2026-01-01T00:05:00", "a": 1234, "a1": 400, "a2": 400, "a3": 434},
    ]


def fake_relay_schedule() -> dict:
    return {
        "gsrn": FAKE_GSRN,
        "serialnumber": FAKE_SERIALNUMBER,
        "relay1": {
            "control_type": "calendar",
            "subtype": "hours",
            "relayname_user": "Fake water heater",
            "hours_on": [0] * 24,
        },
        "relay2": None,
    }


def fake_market_data(relay: int) -> list[dict]:
    return [
        {
            "day": dt_util.now().strftime("%Y-%m-%d"),
            "gsrn": FAKE_GSRN,
            "message_id": "FAKE-MESSAGE",
            "relay": relay,
            "status": "valid",
            "prices": [1.0] * 24,
            "distribution_prices": [2.0] * 24,
            "hours_on": [],
        }
    ]


def mock_aina_login(aioclient_mock: AiohttpClientMocker) -> None:
    """Aina accepting the Aina account and handing out an applications token."""
    aioclient_mock.get(
        CSRF_URL,
        json={"msg": "fake-ok"},
        headers=[aina_cookie("csrf_token", CSRF_BEFORE_LOGIN)],
    )
    aioclient_mock.post(
        LOGIN_URL,
        headers=[
            aina_cookie("session", "fake-session-cookie"),
            aina_cookie("csrf_token", CSRF_AFTER_LOGIN),
        ],
    )
    aioclient_mock.get(CUSTOMERSHIPS_URL, json=fake_customerships())
    aioclient_mock.post(APPLICATIONS_TOKEN_URL, json=fake_applications_token())


def mock_customer_resources(aioclient_mock: AiohttpClientMocker) -> None:
    """The meter reading, relay schedule and market data answers."""
    aioclient_mock.get(METER_READING_URL, json=fake_meter_readings())
    aioclient_mock.get(RELAY_CONTROL_URL, json=fake_relay_schedule())
    for relay in (1, 2):
        aioclient_mock.get(
            RELAY_MARKET_URL,
            params={"relay": relay},
            json=fake_market_data(relay),
        )


@pytest.fixture
def mock_elenia(aioclient_mock: AiohttpClientMocker) -> AiohttpClientMocker:
    """Aina and Elenia answering every call successfully with fake data."""
    mock_aina_login(aioclient_mock)
    aioclient_mock.get(CUSTOMER_DATA_URL, json=fake_customer_data())
    mock_customer_resources(aioclient_mock)
    return aioclient_mock


def called_paths(aioclient_mock: AiohttpClientMocker) -> list[tuple[str, str]]:
    """The (method, path) of every request made, in order."""
    return [
        (method.upper(), url.path) for method, url, _, _ in aioclient_mock.mock_calls
    ]


def login_count(aioclient_mock: AiohttpClientMocker) -> int:
    """How many times the Aina account signed in."""
    return called_paths(aioclient_mock).count(("POST", URL(LOGIN_URL).path))
