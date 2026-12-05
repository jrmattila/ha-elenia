"""Adding the integration through the config flow."""

from aiohttp import ClientError
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest import LogCaptureFixture
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.elenia.const import (
    CONF_CUSTOMER_ID,
    CONF_GSRN,
    CUSTOMER_DATA_URL,
    DOMAIN,
)

from .conftest import (
    CSRF_URL,
    FAKE_CUSTOMER_ID,
    FAKE_EMAIL,
    FAKE_GSRN,
    FAKE_PASSWORD,
    LOGIN_URL,
    aina_cookie,
    fake_customer_data,
    mock_aina_login,
)

CREDENTIALS = {CONF_USERNAME: FAKE_EMAIL, CONF_PASSWORD: FAKE_PASSWORD}


async def _submit_credentials(hass: HomeAssistant) -> dict:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], CREDENTIALS
    )


async def test_user_picks_metering_point_and_entry_is_created(
    hass: HomeAssistant, mock_elenia: AiohttpClientMocker
) -> None:
    result = await _submit_credentials(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "select_metering_point"
    choices = result["data_schema"].schema["metering_point"].container
    assert choices == {
        f"{FAKE_CUSTOMER_ID}:{FAKE_GSRN}": f"1 Fake Street, Fake 3x25A, {FAKE_GSRN}"
    }

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            "metering_point": f"{FAKE_CUSTOMER_ID}:{FAKE_GSRN}",
        },
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Elenia"
    assert result["data"] == {
        **CREDENTIALS,
        CONF_CUSTOMER_ID: FAKE_CUSTOMER_ID,
        CONF_GSRN: FAKE_GSRN,
    }


async def test_wrong_password_shows_invalid_auth(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    caplog: LogCaptureFixture,
) -> None:
    aioclient_mock.get(
        CSRF_URL,
        json={"msg": "fake-ok"},
        headers=[aina_cookie("csrf_token", "fake-csrf")],
    )
    aioclient_mock.post(
        LOGIN_URL,
        status=401,
        json={"error": "credentials_error", "detail": "fake-private-response"},
    )

    result = await _submit_credentials(hass)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": "invalid_auth"}
    assert "Elenia sign-in rejected: Aina login: HTTP 401" in caplog.text
    for private_value in (
        FAKE_EMAIL,
        FAKE_PASSWORD,
        "fake-csrf",
        "fake-private-response",
        LOGIN_URL,
    ):
        assert private_value not in caplog.text


async def test_unreachable_aina_shows_cannot_connect(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(CSRF_URL, exc=ClientError())

    result = await _submit_credentials(hass)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": "cannot_connect"}


async def test_account_without_metering_points_shows_error(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    mock_aina_login(aioclient_mock)
    aioclient_mock.get(CUSTOMER_DATA_URL, json=fake_customer_data(metering_points=[]))

    result = await _submit_credentials(hass)

    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": "no_metering_points"}
