"""Daily price reuse and mutable relay plans at the HTTP/HA boundary."""

from datetime import timedelta

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed
from yarl import URL

from custom_components.elenia.const import (
    CUSTOMER_DATA_URL,
    METER_READING_URL,
    RELAY_CONTROL_URL,
    RELAY_MARKET_URL,
)

from .conftest import (
    fake_customer_data,
    fake_market_data,
    fake_meter_readings,
    fake_relay_schedule,
    mock_aina_login,
)
from .test_init import _setup
from .test_sensors import state


def market_calls(http, relay):
    return sum(
        url.path == URL(RELAY_MARKET_URL).path and url.query.get("relay") == str(relay)
        for _, url, _, _ in http.mock_calls
    )


def mock_resources(http, schedule, rows):
    http.get(METER_READING_URL, json=fake_meter_readings())
    http.get(RELAY_CONTROL_URL, json=schedule)
    for relay in (1, 2):
        http.get(RELAY_MARKET_URL, params={"relay": relay}, json=rows)


async def test_complete_prices_reused_during_meter_and_quarter_updates(
    hass, mock_config_entry, aioclient_mock, freezer
):
    freezer.move_to("2026-01-02T00:00:00Z")
    schedule = fake_relay_schedule()
    schedule["relay2"] = {"control_type": "dynamic", "subtype": "market"}
    rows = fake_market_data(2)
    rows[0]["day"] = "2026-01-02"
    mock_aina_login(aioclient_mock)
    aioclient_mock.get(CUSTOMER_DATA_URL, json=fake_customer_data())
    mock_resources(aioclient_mock, schedule, rows)
    await _setup(hass, mock_config_entry)

    for _ in range(2):
        freezer.tick(timedelta(hours=1))
        await mock_config_entry.runtime_data.async_refresh()
    requests = aioclient_mock.call_count
    freezer.tick(timedelta(minutes=15))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()

    assert market_calls(aioclient_mock, 1) == 1
    assert market_calls(aioclient_mock, 2) == 1
    assert aioclient_mock.call_count == requests
    assert state(hass, "current_prices").state == "0.01"
    assert state(hass, "a").state == "1.234"


@pytest.mark.parametrize(
    "missing",
    [None, [], "short", "nonfinite", "distribution", "failed_plan", "http_error"],
)
async def test_missing_prices_retry_with_backoff_and_recover(
    hass, mock_config_entry, aioclient_mock, freezer, missing
):
    freezer.move_to("2026-01-02T00:00:00Z")
    schedule = fake_relay_schedule()
    mock_aina_login(aioclient_mock)
    aioclient_mock.get(CUSTOMER_DATA_URL, json=fake_customer_data())
    if isinstance(missing, str) and missing != "http_error":
        rows = fake_market_data(2)
        rows[0]["day"] = "2026-01-02"
        if missing == "short":
            rows[0]["prices"] = [1.0] * 95
        elif missing == "nonfinite":
            rows[0]["prices"][2] = float("nan")
        elif missing == "distribution":
            rows[0]["distribution_prices"] = []
        else:
            rows[0]["status"] = "failed"
            schedule["relay2"] = {"control_type": "dynamic", "subtype": "market"}
        mock_resources(aioclient_mock, schedule, rows)
    elif missing == "http_error":
        aioclient_mock.get(RELAY_MARKET_URL, status=404)
        mock_resources(aioclient_mock, schedule, None)
    else:
        mock_resources(aioclient_mock, schedule, missing)
    await _setup(hass, mock_config_entry)
    for _ in range(3):
        await mock_config_entry.runtime_data.async_refresh()
    assert market_calls(aioclient_mock, 2) == 1
    if missing == "failed_plan":
        assert state(hass, "relay_2_planned", "binary_sensor").state == "unavailable"
    else:
        assert state(hass, "current_total").state == "unavailable"
    assert state(hass, "a").state == "1.234"

    freezer.tick(timedelta(hours=1))
    await mock_config_entry.runtime_data.async_refresh()
    assert market_calls(aioclient_mock, 2) == 2
    freezer.tick(timedelta(hours=1))
    await mock_config_entry.runtime_data.async_refresh()
    assert market_calls(aioclient_mock, 2) == 2

    aioclient_mock.clear_requests()
    mock_aina_login(aioclient_mock)
    aioclient_mock.get(CUSTOMER_DATA_URL, json=fake_customer_data())
    rows = fake_market_data(2)
    rows[0]["day"] = "2026-01-02"
    mock_resources(aioclient_mock, schedule, rows)
    freezer.tick(timedelta(hours=1))
    await mock_config_entry.runtime_data.async_refresh()
    assert market_calls(aioclient_mock, 2) == 1
    assert state(hass, "current_prices").state == "0.01"


async def test_failed_control_refresh_keeps_prices_but_retries_unknown_plan(
    hass, mock_config_entry, aioclient_mock, freezer
):
    freezer.move_to("2026-01-02T00:00:00Z")
    schedule = fake_relay_schedule()
    schedule["relay2"] = {
        "control_type": "dynamic",
        "subtype": "market",
        "number_of_hours": 1,
    }
    rows = fake_market_data(2)
    rows[0].update(day="2026-01-02", hours_on=[2, 3, 4])
    mock_aina_login(aioclient_mock)
    aioclient_mock.get(CUSTOMER_DATA_URL, json=fake_customer_data())
    mock_resources(aioclient_mock, schedule, rows)
    await _setup(hass, mock_config_entry)
    assert state(hass, "relay_2_planned", "binary_sensor").state == "on"

    aioclient_mock.clear_requests()
    schedule["relay2"]["number_of_hours"] = 2
    aioclient_mock.get(METER_READING_URL, json=fake_meter_readings())
    aioclient_mock.get(RELAY_CONTROL_URL, json=schedule)
    aioclient_mock.get(RELAY_MARKET_URL, status=503)
    freezer.tick(timedelta(hours=1))
    await mock_config_entry.runtime_data.async_refresh()
    assert state(hass, "relay_2_planned", "binary_sensor").state == "unavailable"
    assert state(hass, "current_prices").state == "0.01"
    assert state(hass, "a").state == "1.234"
    await mock_config_entry.runtime_data.async_refresh()
    assert market_calls(aioclient_mock, 2) == 1
    assert market_calls(aioclient_mock, 1) == 0

    aioclient_mock.clear_requests()
    rows[0]["hours_on"] = []
    mock_resources(aioclient_mock, schedule, rows)
    freezer.tick(timedelta(hours=1))
    await mock_config_entry.runtime_data.async_refresh()
    assert market_calls(aioclient_mock, 2) == 1
    assert state(hass, "relay_2_planned", "binary_sensor").state == "off"


async def test_dynamic_plan_revalidated_even_without_control_changes(
    hass, mock_config_entry, aioclient_mock, freezer
):
    freezer.move_to("2026-01-02T00:00:00Z")
    schedule = fake_relay_schedule()
    schedule["relay2"] = {"control_type": "dynamic", "subtype": "market"}
    rows = fake_market_data(2)
    rows[0]["day"] = "2026-01-02"
    mock_aina_login(aioclient_mock)
    aioclient_mock.get(CUSTOMER_DATA_URL, json=fake_customer_data())
    mock_resources(aioclient_mock, schedule, rows)
    await _setup(hass, mock_config_entry)

    aioclient_mock.clear_requests()
    mock_aina_login(aioclient_mock)
    aioclient_mock.get(CUSTOMER_DATA_URL, json=fake_customer_data())
    rows[0]["hours_on"] = [8]
    mock_resources(aioclient_mock, schedule, rows)
    freezer.tick(timedelta(hours=6))
    await mock_config_entry.runtime_data.async_refresh()
    assert state(hass, "relay_2_planned", "binary_sensor").state == "on"
    assert market_calls(aioclient_mock, 2) == 1
    assert market_calls(aioclient_mock, 1) == 0


@pytest.mark.parametrize(
    ("before", "today", "today_count", "tomorrow", "tomorrow_count"),
    [
        ("2026-01-01T21:59:59Z", "2026-01-01", 96, "2026-01-02", 96),
        ("2026-03-28T21:59:59Z", "2026-03-28", 96, "2026-03-29", 92),
        ("2026-03-29T20:59:59Z", "2026-03-29", 92, "2026-03-30", 96),
        ("2026-10-24T20:59:59Z", "2026-10-24", 96, "2026-10-25", 100),
        ("2026-10-25T21:59:59Z", "2026-10-25", 100, "2026-10-26", 96),
    ],
)
async def test_cached_tomorrow_used_at_helsinki_midnight(
    hass,
    mock_config_entry,
    aioclient_mock,
    freezer,
    before,
    today,
    today_count,
    tomorrow,
    tomorrow_count,
):
    await hass.config.async_set_time_zone("America/New_York")
    freezer.move_to(before)
    schedule = fake_relay_schedule()
    schedule["relay2"] = {"control_type": "dynamic", "subtype": "market"}
    rows = [
        {
            "day": today,
            "prices": [10.0] * today_count,
            "distribution_prices": [2.0] * (today_count // 4),
            "hours_on": [],
            "status": "valid",
        },
        {
            "day": tomorrow,
            "prices": [42.0] * tomorrow_count,
            "distribution_prices": [5.0] * (tomorrow_count // 4),
            "hours_on": [0],
            "status": "valid",
        },
    ]
    mock_aina_login(aioclient_mock)
    aioclient_mock.get(CUSTOMER_DATA_URL, json=fake_customer_data())
    mock_resources(aioclient_mock, schedule, rows)
    await _setup(hass, mock_config_entry)
    assert state(hass, "current_prices").state == "0.1"
    assert state(hass, "relay_2_planned", "binary_sensor").state == "off"

    requests = aioclient_mock.call_count
    freezer.tick(timedelta(seconds=1))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert state(hass, "current_prices").state == "0.42"
    assert state(hass, "current_distribution_prices").state == "0.05"
    assert state(hass, "relay_2_planned", "binary_sensor").state == "on"
    assert aioclient_mock.call_count == requests
    await mock_config_entry.runtime_data.async_refresh()
    assert market_calls(aioclient_mock, 1) == 1
    assert market_calls(aioclient_mock, 2) == 1


async def test_revision_change_reloads_plan_without_losing_complete_prices(
    hass, mock_config_entry, aioclient_mock, freezer
):
    freezer.move_to("2026-01-02T00:00:00Z")
    schedule = fake_relay_schedule()
    schedule["relay2"] = {"control_type": "dynamic", "subtype": "market"}
    schedule["modified_utc"] = "2026-01-02T00:00:00Z"
    rows = fake_market_data(2)
    rows[0]["day"] = "2026-01-02"
    mock_aina_login(aioclient_mock)
    aioclient_mock.get(CUSTOMER_DATA_URL, json=fake_customer_data())
    mock_resources(aioclient_mock, schedule, rows)
    await _setup(hass, mock_config_entry)

    aioclient_mock.clear_requests()
    schedule["modified_utc"] = "2026-01-02T00:30:00Z"
    rows[0].update(prices=[None] * 24, distribution_prices=[], hours_on=[3])
    mock_resources(aioclient_mock, schedule, rows)
    freezer.tick(timedelta(hours=1))
    await mock_config_entry.runtime_data.async_refresh()
    assert state(hass, "relay_2_planned", "binary_sensor").state == "on"
    assert state(hass, "current_prices").state == "0.01"
    assert state(hass, "current_distribution_prices").state == "0.02"
    assert market_calls(aioclient_mock, 2) == 1
    assert market_calls(aioclient_mock, 1) == 0


async def test_missing_new_day_does_not_inherit_yesterdays_prices_or_backoff(
    hass, mock_config_entry, aioclient_mock, freezer
):
    freezer.move_to("2026-01-01T21:59:59Z")
    schedule = fake_relay_schedule()
    rows = fake_market_data(2)
    rows[0].update(day="2026-01-01", distribution_prices=[])
    mock_aina_login(aioclient_mock)
    aioclient_mock.get(CUSTOMER_DATA_URL, json=fake_customer_data())
    mock_resources(aioclient_mock, schedule, rows)
    await _setup(hass, mock_config_entry)
    assert state(hass, "current_prices").state == "0.01"
    freezer.tick(timedelta(seconds=1))
    await mock_config_entry.runtime_data.async_refresh()
    assert market_calls(aioclient_mock, 2) == 2
    assert state(hass, "current_prices").state == "unavailable"
    assert state(hass, "a").state == "1.234"
    await mock_config_entry.runtime_data.async_refresh()
    assert market_calls(aioclient_mock, 2) == 2


async def test_missing_data_retries_never_back_off_beyond_four_hours(
    hass, mock_config_entry, aioclient_mock, freezer
):
    freezer.move_to("2026-01-02T00:00:00Z")
    mock_aina_login(aioclient_mock)
    aioclient_mock.get(CUSTOMER_DATA_URL, json=fake_customer_data())
    mock_resources(aioclient_mock, fake_relay_schedule(), None)
    await _setup(hass, mock_config_entry)

    for hour, expected_requests in (
        (1, 2),
        (2, 2),
        (3, 3),
        (6, 3),
        (7, 4),
        (10, 4),
        (11, 5),
        (14, 5),
        (15, 6),
    ):
        freezer.move_to(f"2026-01-02T{hour:02d}:00:00Z")
        await mock_config_entry.runtime_data.async_refresh()
        assert market_calls(aioclient_mock, 2) == expected_requests
        assert state(hass, "a").state == "1.234"
        assert state(hass, "current_prices").state == "unavailable"
