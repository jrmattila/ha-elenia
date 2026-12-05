"""Adding an Elenia metering point, and signing in again when Aina asks."""

import logging
from collections.abc import Mapping
from typing import Any

import aiohttp
import voluptuous as vol
from homeassistant import config_entries
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .api import EleniaApiClient
from .const import (
    CONF_CUSTOMER_ID,
    CONF_GSRN,
    DOMAIN,
)
from .exceptions import EleniaAuthError, EleniaConnectionError, EleniaError

_LOGGER = logging.getLogger(__name__)


class EleniaConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self.credentials: dict[str, Any] = {}
        self.customers: dict[str, dict] = {}
        self._session: aiohttp.ClientSession | None = None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the Aina account (the email is stored as the username)."""
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await self._async_sign_in(
                user_input[CONF_USERNAME], user_input[CONF_PASSWORD]
            )
            if not errors:
                self.credentials = user_input
                return await self.async_step_select_metering_point()

        data_schema = vol.Schema(
            {
                vol.Required(CONF_USERNAME): str,
                vol.Required(CONF_PASSWORD): str,
            }
        )
        return self.async_show_form(
            step_id="user", data_schema=data_schema, errors=errors
        )

    async def async_step_select_metering_point(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            metering_point = user_input["metering_point"]
            customer_id, gsrn = metering_point.split(":")
            data = {
                CONF_USERNAME: self.credentials[CONF_USERNAME],
                CONF_PASSWORD: self.credentials[CONF_PASSWORD],
                CONF_CUSTOMER_ID: customer_id,
                CONF_GSRN: gsrn,
            }
            return self.async_create_entry(title="Elenia", data=data)

        data_schema = vol.Schema(
            {
                vol.Required("metering_point"): vol.In(
                    _metering_points(self.customers)
                ),
            }
        )
        return self.async_show_form(
            step_id="select_metering_point", data_schema=data_schema
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Aina rejected the saved Aina account: ask for the password again."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        email = entry.data[CONF_USERNAME]
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await self._async_sign_in(email, user_input[CONF_PASSWORD])
            if not errors:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_PASSWORD: user_input[CONF_PASSWORD]}
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): str}),
            description_placeholders={"email": email},
            errors=errors,
        )

    async def _async_sign_in(self, email: str, password: str) -> dict[str, str]:
        """Sign in to Aina and fetch the customers; return the form errors."""
        # One session per flow: retries after a wrong password reuse it.
        if self._session is None:
            self._session = async_create_clientsession(self.hass)
        client = EleniaApiClient(self._session, email, password)
        try:
            self.customers = await client.async_get_customers()
        except EleniaAuthError as err:
            # Auth errors contain only our request label and rejection reason,
            # never provider response bodies, URLs, or account details.
            _LOGGER.warning("Elenia sign-in rejected: %s", err)
            return {"base": "invalid_auth"}
        except EleniaConnectionError as err:
            _LOGGER.warning("Could not reach Elenia: %s", err)
            return {"base": "cannot_connect"}
        except EleniaError as err:
            _LOGGER.error("Unexpected answer from Elenia: %s", err)
            return {"base": "unknown"}
        if not _metering_points(self.customers):
            return {"base": "no_metering_points"}
        return {}


def _metering_points(customers: dict[str, dict]) -> dict[str, str]:
    """The metering points of all customers: "customer ID:GSRN" -> label."""
    return {
        f"{customer_id}:{point['gsrn']}": _label(point)
        for customer_id, customer in customers.items()
        for point in customer.get("meteringpoints") or []
    }


def _label(point: dict) -> str:
    """The metering point as the user knows it: address, fuse size, GSRN."""
    parts = (
        (point.get("address") or {}).get("streetaddress"),
        point.get("fusesize") or point.get("productcode_description"),
        point["gsrn"],
    )
    return ", ".join(str(part) for part in parts if part)
