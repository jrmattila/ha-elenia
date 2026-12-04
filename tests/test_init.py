"""Integration setup, unload, and signing in again (reauth)."""

from aiohttp import ClientError
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.elenia.const import CUSTOMER_DATA_URL, DOMAIN

from .conftest import (
    CSRF_URL,
    FAKE_GSRN,
    LOGIN_URL,
    aina_cookie,
    fake_customer_data,
    login_count,
    mock_aina_login,
    mock_customer_resources,
)

CONSUMPTION_SENSORS = {
    "a": "Electric consumption total",
    "a1": "Electric consumption phase 1",
    "a2": "Electric consumption phase 2",
    "a3": "Electric consumption phase 3",
}


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def _mock_wrong_password(aioclient_mock: AiohttpClientMocker) -> None:
    aioclient_mock.get(
        CSRF_URL,
        json={"msg": "fake-ok"},
        headers=[aina_cookie("csrf_token", "fake-csrf")],
    )
    aioclient_mock.post(LOGIN_URL, status=401, json={"error": "credentials_error"})


async def test_setup_creates_consumption_sensors(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_elenia: AiohttpClientMocker,
) -> None:
    """A reachable Elenia gives a loaded entry and the consumption sensors.

    The entry has the data of entries made before the Aina login (username =
    the Aina email): it keeps working without migration.
    """
    await _setup(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.LOADED

    entity_registry = er.async_get(hass)
    for attribute, name in CONSUMPTION_SENSORS.items():
        entity_id = entity_registry.async_get_entity_id(
            "sensor", DOMAIN, f"elenia_{FAKE_GSRN}_{attribute}"
        )
        assert entity_id is not None, attribute
        state = hass.states.get(entity_id)
        assert state is not None
        assert state.name == name

    total = entity_registry.async_get_entity_id(
        "sensor", DOMAIN, f"elenia_{FAKE_GSRN}_a"
    )
    assert hass.states.get(total).state == "1.234"


async def test_setup_retries_when_elenia_unreachable(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """A network failure during login leaves the entry waiting to retry."""
    aioclient_mock.get(CSRF_URL, exc=ClientError())

    await _setup(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_setup_retries_on_server_error(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """An Aina server error during login leaves the entry waiting to retry."""
    aioclient_mock.get(CSRF_URL, status=503, text="unavailable")

    await _setup(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_rejected_password_asks_for_it_again(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    aioclient_mock: AiohttpClientMocker,
) -> None:
    """Aina rejecting the saved password starts reauth; the new password is
    saved and the entry loads again."""
    _mock_wrong_password(aioclient_mock)

    await _setup(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert len(flows) == 1
    assert flows[0]["context"]["source"] == SOURCE_REAUTH
    assert flows[0]["step_id"] == "reauth_confirm"

    # Still the wrong password: the form says so.
    result = await hass.config_entries.flow.async_configure(
        flows[0]["flow_id"], {CONF_PASSWORD: "fake-wrong-password"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_auth"}

    aioclient_mock.clear_requests()
    mock_aina_login(aioclient_mock)
    aioclient_mock.get(CUSTOMER_DATA_URL, json=fake_customer_data())
    mock_customer_resources(aioclient_mock)

    result = await hass.config_entries.flow.async_configure(
        flows[0]["flow_id"], {CONF_PASSWORD: "fake-new-password"}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert mock_config_entry.data[CONF_PASSWORD] == "fake-new-password"
    assert mock_config_entry.state is ConfigEntryState.LOADED
    # One login to check the password, one when the entry loaded again.
    assert login_count(aioclient_mock) == 2


async def test_unload(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    mock_elenia: AiohttpClientMocker,
) -> None:
    """A loaded entry unloads cleanly."""
    await _setup(hass, mock_config_entry)
    assert mock_config_entry.state is ConfigEntryState.LOADED

    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.NOT_LOADED
