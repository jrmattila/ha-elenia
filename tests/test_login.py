"""Signing in to Aina and reusing the customer token, seen through entry setup."""

from datetime import timedelta

import pytest
from aiohttp import ClientError
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)
from yarl import URL

from custom_components.elenia.const import (
    AINA_ORIGIN,
    CUSTOMER_DATA_URL,
    METER_READING_URL,
    RELAY_CONTROL_URL,
    RELAY_MARKET_URL,
)

from .conftest import (
    APPLICATIONS_TOKEN_URL,
    CSRF_AFTER_LOGIN,
    CSRF_BEFORE_LOGIN,
    CSRF_URL,
    CUSTOMERSHIPS_URL,
    FAKE_CUSTOMER_ID,
    FAKE_EMAIL,
    FAKE_GSRN,
    FAKE_PASSWORD,
    FAKE_USER_ID,
    LOGIN_URL,
    called_paths,
    fake_customer_data,
    fake_meter_readings,
    fake_relay_schedule,
    login_count,
    mock_aina_login,
    mock_customer_resources,
)

LOGIN_SEQUENCE = [
    ("GET", URL(CSRF_URL).path),
    ("POST", URL(LOGIN_URL).path),
    ("GET", URL(CUSTOMERSHIPS_URL).path),
    ("POST", URL(APPLICATIONS_TOKEN_URL).path),
    ("GET", URL(CUSTOMER_DATA_URL).path),
]


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def _request_to(aioclient_mock: AiohttpClientMocker, url: str) -> tuple:
    """The (data, headers) of the only request made to url."""
    matches = [
        (data, headers)
        for _, called, data, headers in aioclient_mock.mock_calls
        if called.path == URL(url).path
    ]
    assert len(matches) == 1, url
    return matches[0]


async def test_login_sends_fresh_csrf_token_to_each_aina_call(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_elenia: AiohttpClientMocker,
) -> None:
    """The Aina login runs in order, and the CSRF cookie rotated by the login
    is the one sent afterwards."""
    await _setup(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert called_paths(mock_elenia)[: len(LOGIN_SEQUENCE)] == LOGIN_SEQUENCE

    data, headers = _request_to(mock_elenia, LOGIN_URL)
    assert data == {"email": FAKE_EMAIL, "password": FAKE_PASSWORD}
    assert headers["x-csrf-token"] == CSRF_BEFORE_LOGIN
    assert headers["Origin"] == AINA_ORIGIN
    assert headers["Referer"] == f"{AINA_ORIGIN}/"
    assert headers["Accept"] == "application/json"

    for url in (CUSTOMERSHIPS_URL, APPLICATIONS_TOKEN_URL):
        _, headers = _request_to(mock_elenia, url)
        assert headers["x-csrf-token"] == CSRF_AFTER_LOGIN, url
        assert headers["Origin"] == AINA_ORIGIN, url

    _, headers = _request_to(mock_elenia, CUSTOMER_DATA_URL)
    assert headers["Authorization"] == "Bearer fake-applications-token"


async def _next_update(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Let an hour pass, so the coordinator updates once."""
    freezer.tick(timedelta(hours=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


def _calls_to(aioclient_mock: AiohttpClientMocker, url: str) -> int:
    return called_paths(aioclient_mock).count(("GET", URL(url).path))


async def test_customer_token_is_reused_until_it_expires(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_elenia: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    """Updates within the customer token's ~3 h reuse it; then one full login."""
    await _setup(hass, mock_config_entry)
    await _next_update(hass, freezer)  # 1 h
    await _next_update(hass, freezer)  # 2 h

    assert _calls_to(mock_elenia, METER_READING_URL) == 3
    assert login_count(mock_elenia) == 1
    assert _calls_to(mock_elenia, CUSTOMER_DATA_URL) == 1

    await _next_update(hass, freezer)  # 3 h: the customer token has expired

    assert login_count(mock_elenia) == 2
    assert _calls_to(mock_elenia, CUSTOMER_DATA_URL) == 2


async def test_rejected_customer_token_means_one_login_and_a_retry(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_elenia: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    """A 401 on a data call signs in again once and retries that call."""
    await _setup(hass, mock_config_entry)
    coordinator = mock_config_entry.runtime_data

    answers = iter([401, 200])

    async def meter_reading(method: str, url: URL, data: object):
        status = next(answers)
        return AiohttpClientMockResponse(
            method, url, status=status, json=fake_meter_readings()
        )

    mock_elenia.clear_requests()
    mock_aina_login(mock_elenia)
    mock_elenia.get(CUSTOMER_DATA_URL, json=fake_customer_data())
    mock_elenia.get(METER_READING_URL, side_effect=meter_reading)
    mock_customer_resources(mock_elenia)

    await _next_update(hass, freezer)

    assert coordinator.last_update_success
    assert login_count(mock_elenia) == 1
    assert _calls_to(mock_elenia, METER_READING_URL) == 2


async def test_login_accepts_mandated_user_and_nested_token(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """The user ID may only be in mandatedUsers, and the applications token
    may be at data.data.token."""
    aioclient_mock.get(
        CUSTOMERSHIPS_URL, json={"data": {"mandatedUsers": [{"userId": FAKE_USER_ID}]}}
    )
    aioclient_mock.post(
        APPLICATIONS_TOKEN_URL, json={"data": {"data": {"token": "fake-nested-token"}}}
    )
    mock_aina_login(aioclient_mock)  # earlier registrations win
    aioclient_mock.get(CUSTOMER_DATA_URL, json=fake_customer_data())
    mock_customer_resources(aioclient_mock)

    await _setup(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.LOADED
    _, headers = _request_to(aioclient_mock, CUSTOMER_DATA_URL)
    assert headers["Authorization"] == "Bearer fake-nested-token"


@pytest.mark.parametrize("renewal_failure", [429, 503, ClientError()])
async def test_failed_renewal_preserves_token_and_waits_before_retrying(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_elenia: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    renewal_failure: int | ClientError,
) -> None:
    """An optional service rejection cannot cause a burst of failed logins."""
    await _setup(hass, mock_config_entry)
    coordinator = mock_config_entry.runtime_data
    mock_elenia.clear_requests()
    if isinstance(renewal_failure, int):
        mock_elenia.post(LOGIN_URL, status=renewal_failure)
    else:
        mock_elenia.post(LOGIN_URL, exc=renewal_failure)
    mock_aina_login(mock_elenia)
    mock_elenia.get(RELAY_CONTROL_URL, status=403)
    mock_customer_resources(mock_elenia)

    await _next_update(hass, freezer)

    assert coordinator.last_update_success
    assert login_count(mock_elenia) == 1
    assert _calls_to(mock_elenia, RELAY_MARKET_URL) == 0  # complete daily cache
    assert _calls_to(mock_elenia, METER_READING_URL) == 1
    assert hass.states.get("sensor.electric_consumption_total").state == "1.234"
    assert not hass.config_entries.flow.async_progress()
    for _, url, _, headers in mock_elenia.mock_calls:
        if url.path == URL(METER_READING_URL).path:
            assert headers["Authorization"] == "Bearer fake-customer-token"

    freezer.tick(timedelta(minutes=4))
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert login_count(mock_elenia) == 1

    # Once the cooldown ends, authentication and the schedule can recover.
    mock_elenia.clear_requests()
    mock_aina_login(mock_elenia)
    mock_elenia.get(CUSTOMER_DATA_URL, json=fake_customer_data())
    schedule_statuses = iter([403, 200])

    async def schedule(method: str, url: URL, data: object):
        return AiohttpClientMockResponse(
            method, url, status=next(schedule_statuses), json=fake_relay_schedule()
        )

    mock_elenia.get(RELAY_CONTROL_URL, side_effect=schedule)
    mock_customer_resources(mock_elenia)
    freezer.tick(timedelta(minutes=1))
    await coordinator.async_refresh()

    assert coordinator.last_update_success
    assert login_count(mock_elenia) == 1
    assert _calls_to(mock_elenia, RELAY_CONTROL_URL) == 2
    assert hass.states.get("binary_sensor.relay_1_planned_state").state == "off"


async def test_token_expiry_during_failed_renewal_cooldown_waits_to_retry(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_elenia: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
) -> None:
    """An expiring token cannot bypass backoff after a rate-limited renewal."""
    await _setup(hass, mock_config_entry)
    coordinator = mock_config_entry.runtime_data
    mock_elenia.clear_requests()
    mock_elenia.post(LOGIN_URL, status=429)
    mock_aina_login(mock_elenia)
    mock_elenia.get(RELAY_CONTROL_URL, status=403)
    mock_customer_resources(mock_elenia)
    freezer.tick(timedelta(hours=2, minutes=54))
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert login_count(mock_elenia) == 1

    freezer.tick(timedelta(minutes=1))  # Original customer token has expired.
    await coordinator.async_refresh()
    assert not coordinator.last_update_success
    assert login_count(mock_elenia) == 1
    assert not hass.config_entries.flow.async_progress()

    mock_elenia.clear_requests()
    mock_aina_login(mock_elenia)
    mock_elenia.get(CUSTOMER_DATA_URL, json=fake_customer_data())
    mock_customer_resources(mock_elenia)
    freezer.tick(timedelta(minutes=4))
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert login_count(mock_elenia) == 1
    assert hass.states.get("sensor.electric_consumption_total").state == "1.234"


@pytest.mark.parametrize("rejected_resource", [METER_READING_URL, RELAY_CONTROL_URL])
@pytest.mark.parametrize("login_status", [401, 403])
async def test_credentials_rejected_during_renewal_start_reauth(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_elenia: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    rejected_resource: str,
    login_status: int,
) -> None:
    """Rejected credentials still require reauth, even on an optional resource."""
    await _setup(hass, mock_config_entry)
    mock_elenia.clear_requests()
    mock_elenia.post(LOGIN_URL, status=login_status)
    mock_aina_login(mock_elenia)
    mock_elenia.get(rejected_resource, status=403)
    mock_customer_resources(mock_elenia)

    await _next_update(hass, freezer)

    assert not mock_config_entry.runtime_data.last_update_success
    assert login_count(mock_elenia) == 1
    flows = hass.config_entries.flow.async_progress()
    assert len(flows) == 1
    assert flows[0]["context"]["source"] == SOURCE_REAUTH
    assert flows[0]["context"]["entry_id"] == mock_config_entry.entry_id
    assert flows[0]["step_id"] == "reauth_confirm"


@pytest.mark.parametrize(
    ("now", "day"),
    [
        ("2026-01-01T22:05:00Z", "2026-01-02"),
        ("2026-07-01T21:05:00Z", "2026-07-02"),
    ],
)
async def test_meter_request_uses_finland_day_without_count(
    hass, mock_config_entry, aioclient_mock, freezer, now, day
):
    """The provider accepts a day query; recent/count queries return HTTP 400."""
    freezer.move_to(now)
    await hass.config.async_set_time_zone("America/New_York")
    mock_aina_login(aioclient_mock)
    aioclient_mock.get(CUSTOMER_DATA_URL, json=fake_customer_data())

    async def meter(method: str, url: URL, data: object):
        expected = {"customer_ids": FAKE_CUSTOMER_ID, "gsrn": FAKE_GSRN, "day": day}
        return AiohttpClientMockResponse(
            method,
            url,
            status=200 if dict(url.query) == expected else 400,
            json=fake_meter_readings(),
        )

    aioclient_mock.get(METER_READING_URL, side_effect=meter)
    mock_customer_resources(aioclient_mock)
    await _setup(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert hass.states.get("sensor.electric_consumption_total").state == "1.234"
    assert _calls_to(aioclient_mock, METER_READING_URL) == 1
    assert login_count(aioclient_mock) == 1


@pytest.mark.parametrize("previous_has_readings", [True, False])
async def test_empty_meter_day_checks_previous_day_once(
    hass, mock_config_entry, aioclient_mock, freezer, previous_has_readings
):
    """At Finland midnight, one bounded fallback keeps the latest reading available."""
    freezer.move_to("2026-01-01T22:00:00Z")
    mock_aina_login(aioclient_mock)
    aioclient_mock.get(CUSTOMER_DATA_URL, json=fake_customer_data())
    requested_days = []

    async def meter(method: str, url: URL, data: object):
        day = url.query.get("day")
        requested_days.append(day)
        readings = (
            fake_meter_readings()
            if day == "2026-01-01" and previous_has_readings
            else []
        )
        return AiohttpClientMockResponse(method, url, json=readings)

    aioclient_mock.get(METER_READING_URL, side_effect=meter)
    mock_customer_resources(aioclient_mock)
    await _setup(hass, mock_config_entry)

    expected = (
        ConfigEntryState.LOADED
        if previous_has_readings
        else ConfigEntryState.SETUP_RETRY
    )
    assert mock_config_entry.state is expected
    if previous_has_readings:
        assert hass.states.get("sensor.electric_consumption_total").state == "1.234"
    assert requested_days == ["2026-01-02", "2026-01-01"]
    assert login_count(aioclient_mock) == 1
