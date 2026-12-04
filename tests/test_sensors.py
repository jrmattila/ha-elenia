"""Published HA states from synthetic Elenia responses."""

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.elenia.const import (
    CUSTOMER_DATA_URL,
    DOMAIN,
    METER_READING_URL,
    RELAY_CONTROL_URL,
    RELAY_MARKET_URL,
)

from .conftest import (
    FAKE_GSRN,
    fake_customer_data,
    fake_meter_readings,
    mock_aina_login,
)
from .test_init import _setup


def state(hass, suffix, platform="sensor"):
    entity_id = er.async_get(hass).async_get_entity_id(
        platform, DOMAIN, f"elenia_{FAKE_GSRN}_{suffix}"
    )
    assert entity_id is not None
    return hass.states.get(entity_id)


async def test_missing_relays_do_not_block_consumption(
    hass, mock_config_entry, aioclient_mock
):
    mock_aina_login(aioclient_mock)
    aioclient_mock.get(CUSTOMER_DATA_URL, json=fake_customer_data())
    aioclient_mock.get(METER_READING_URL, json=list(reversed(fake_meter_readings())))
    aioclient_mock.get(RELAY_CONTROL_URL, status=404)
    aioclient_mock.get(RELAY_MARKET_URL, status=404)
    await _setup(hass, mock_config_entry)

    total = state(hass, "a")
    assert total.state == "1.234"
    assert total.attributes["device_class"] == "energy"
    assert total.attributes["latest_measurement_time"] == "2026-01-01T00:05:00+00:00"
    assert state(hass, "current_prices").state == "unavailable"
    assert state(hass, "relay_1_planned", "binary_sensor").state == "unavailable"
    assert (
        len(
            er.async_entries_for_config_entry(
                er.async_get(hass), mock_config_entry.entry_id
            )
        )
        == 9
    )


async def test_quarter_boundaries_calendar_null_and_market_refresh(
    hass, mock_config_entry, aioclient_mock, freezer
):
    from datetime import timedelta

    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    from .conftest import fake_market_data, fake_relay_schedule

    freezer.move_to("2026-01-01T22:14:59+00:00")  # Helsinki Jan 2, 00:14:59
    schedule = fake_relay_schedule()
    schedule["relay1"]["hours_on"][0] = 1
    schedule["relay2"] = {"control_type": "dynamic", "subtype": "market"}
    market = fake_market_data(2)
    market[0].update(
        day="2026-01-02",
        prices=[10.0, -2.0] + [30.0] * 94,
        distribution_prices=[5.0] + [9.0] * 23,
        hours_on=[0, 95],
    )
    mock_aina_login(aioclient_mock)
    aioclient_mock.get(CUSTOMER_DATA_URL, json=fake_customer_data())
    aioclient_mock.get(METER_READING_URL, json=fake_meter_readings())
    aioclient_mock.get(RELAY_CONTROL_URL, json=schedule)
    aioclient_mock.get(RELAY_MARKET_URL, params={"relay": 1}, text="null")
    aioclient_mock.get(RELAY_MARKET_URL, params={"relay": 2}, json=market)
    await _setup(hass, mock_config_entry)
    assert state(hass, "relay_1_planned", "binary_sensor").state == "on"
    assert state(hass, "relay_2_planned", "binary_sensor").state == "on"
    assert float(state(hass, "current_total").state) == pytest.approx(0.15)
    requests = aioclient_mock.call_count

    freezer.tick(timedelta(seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert state(hass, "current_prices").state == "-0.02"
    assert state(hass, "current_distribution_prices").state == "0.05"
    assert state(hass, "relay_2_planned", "binary_sensor").state == "off"
    assert state(hass, "relay_1_planned", "binary_sensor").state == "on"
    assert aioclient_mock.call_count == requests  # cached quarter boundary

    aioclient_mock.clear_requests()
    schedule["relay2"]["number_of_hours"] = 1
    market[0]["hours_on"] = [1]
    aioclient_mock.get(METER_READING_URL, json=fake_meter_readings())
    aioclient_mock.get(RELAY_CONTROL_URL, json=schedule)
    aioclient_mock.get(RELAY_MARKET_URL, params={"relay": 1}, text="null")
    aioclient_mock.get(RELAY_MARKET_URL, params={"relay": 2}, json=market)
    await mock_config_entry.runtime_data.async_refresh()
    assert state(hass, "relay_2_planned", "binary_sensor").state == "on"
    for suffix in ("a", "current_prices", "relay_2_planned"):
        attrs = state(
            hass, suffix, "binary_sensor" if "relay" in suffix else "sensor"
        ).attributes
        assert not any(isinstance(v, (list, dict)) for v in attrs.values())


@pytest.mark.parametrize(
    ("now", "day", "count", "index"),
    [
        ("2026-03-29T00:45:00Z", "2026-03-29", 92, 11),
        ("2026-03-29T01:00:00Z", "2026-03-29", 92, 12),
        ("2026-10-25T00:00:00Z", "2026-10-25", 100, 12),
        ("2026-10-25T01:00:00Z", "2026-10-25", 100, 16),
        ("2026-01-01T21:45:00Z", "2026-01-01", 96, 95),
    ],
)
async def test_elapsed_slots_across_dst_and_last_quarter(
    hass, mock_config_entry, aioclient_mock, freezer, now, day, count, index
):
    from .conftest import fake_market_data, fake_relay_schedule

    freezer.move_to(now)
    market = fake_market_data(1)
    market[0].update(
        day=day,
        prices=[10.0] * count,
        distribution_prices=[2.0] * (count // 4),
        hours_on=[index],
    )
    market[0]["prices"][index] = 42.0
    schedule = fake_relay_schedule()
    schedule["relay1"] = {"control_type": "dynamic", "subtype": "market"}
    mock_aina_login(aioclient_mock)
    aioclient_mock.get(CUSTOMER_DATA_URL, json=fake_customer_data())
    aioclient_mock.get(METER_READING_URL, json=fake_meter_readings())
    aioclient_mock.get(RELAY_CONTROL_URL, json=schedule)
    aioclient_mock.get(RELAY_MARKET_URL, params={"relay": 1}, json=market)
    aioclient_mock.get(RELAY_MARKET_URL, params={"relay": 2}, status=404)
    await _setup(hass, mock_config_entry)
    assert state(hass, "current_prices").state == "0.42"
    assert state(hass, "current_distribution_prices").state == "0.02"
    assert state(hass, "relay_1_planned", "binary_sensor").state == "on"
    assert state(hass, "a").state == "1.234"


@pytest.mark.parametrize(
    (
        "prices",
        "distribution",
        "selected",
        "status",
        "expected_price",
        "expected_distribution",
        "expected_relay",
    ),
    [
        ([3.0] * 24, [2.0] * 24, [0], "valid", "0.03", "0.02", "on"),
        ([3.0] * 96, [2.0] * 24, [], "valid", "0.03", "0.02", "off"),
        ([3.0] * 96, [], [0], "valid", "0.03", "unavailable", "on"),
        ([3.0] * 96, [2.0] * 24, [0], "failed", "0.03", "0.02", "unavailable"),
        ([3.0] * 95, [2.0] * 24, [0], "valid", "unavailable", "0.02", "unavailable"),
    ],
)
async def test_partial_and_legacy_market_data(
    hass,
    mock_config_entry,
    aioclient_mock,
    freezer,
    prices,
    distribution,
    selected,
    status,
    expected_price,
    expected_distribution,
    expected_relay,
):
    from .conftest import fake_market_data, fake_relay_schedule

    freezer.move_to("2026-01-01T22:00:00Z")
    market = fake_market_data(2)
    market[0].update(
        day="2026-01-02",
        prices=prices,
        distribution_prices=distribution,
        hours_on=selected,
        status=status,
    )
    schedule = fake_relay_schedule()
    schedule["relay1"]["hours_on"] = [99]  # invalid relay 1 cannot disable relay 2
    schedule["relay2"] = {"control_type": "dynamic", "subtype": "market"}
    mock_aina_login(aioclient_mock)
    aioclient_mock.get(CUSTOMER_DATA_URL, json=fake_customer_data())
    aioclient_mock.get(METER_READING_URL, json=fake_meter_readings())
    aioclient_mock.get(RELAY_CONTROL_URL, json=schedule)
    aioclient_mock.get(RELAY_MARKET_URL, params={"relay": 1}, json=[])
    aioclient_mock.get(RELAY_MARKET_URL, params={"relay": 2}, json=market)
    await _setup(hass, mock_config_entry)
    assert state(hass, "current_prices").state == expected_price
    assert state(hass, "current_distribution_prices").state == expected_distribution
    assert state(hass, "relay_2_planned", "binary_sensor").state == expected_relay
    assert state(hass, "relay_1_planned", "binary_sensor").state == "unavailable"
    assert state(hass, "a").state == "1.234"


async def test_old_day_expires_at_helsinki_midnight(
    hass, mock_config_entry, aioclient_mock, freezer
):
    from datetime import timedelta

    from pytest_homeassistant_custom_component.common import async_fire_time_changed

    from .conftest import fake_market_data, mock_customer_resources

    freezer.move_to("2026-01-01T21:59:59Z")
    market = fake_market_data(2)
    market[0]["day"] = "2026-01-01"
    mock_aina_login(aioclient_mock)
    aioclient_mock.get(CUSTOMER_DATA_URL, json=fake_customer_data())
    aioclient_mock.get(RELAY_MARKET_URL, json=market)
    mock_customer_resources(aioclient_mock)
    await _setup(hass, mock_config_entry)
    assert state(hass, "current_prices").state == "0.01"
    freezer.tick(timedelta(seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert state(hass, "current_prices").state == "unavailable"
    assert state(hass, "a").state == "1.234"


async def test_missing_serial_skips_only_schedule(
    hass, mock_config_entry, aioclient_mock
):
    from .conftest import mock_customer_resources

    customer = fake_customer_data()
    point = next(iter(customer["customer_datas"].values()))["meteringpoints"][0]
    del point["device_serialnumber"]
    mock_aina_login(aioclient_mock)
    aioclient_mock.get(CUSTOMER_DATA_URL, json=customer)
    mock_customer_resources(aioclient_mock)
    await _setup(hass, mock_config_entry)
    assert state(hass, "a").state == "1.234"
    assert state(hass, "relay_1_planned", "binary_sensor").state == "unavailable"
    assert all(
        url.path != "/api/gen/relay_control"
        for _, url, _, _ in aioclient_mock.mock_calls
    )


async def test_optional_rejections_only_retry_login_once(
    hass, mock_config_entry, aioclient_mock
):
    from .conftest import login_count

    mock_aina_login(aioclient_mock)
    aioclient_mock.get(CUSTOMER_DATA_URL, json=fake_customer_data())
    aioclient_mock.get(METER_READING_URL, json=fake_meter_readings())
    aioclient_mock.get(RELAY_CONTROL_URL, status=403)
    aioclient_mock.get(RELAY_MARKET_URL, status=403)
    await _setup(hass, mock_config_entry)
    assert state(hass, "a").state == "1.234"
    assert login_count(aioclient_mock) == 2  # initial login and one renewal
