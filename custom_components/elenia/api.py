"""The Elenia API client, shared by the config flow and the runtime."""

import json
import logging
from datetime import timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

import aiohttp
from homeassistant.util import dt as dt_util

from .auth import AinaAuth
from .const import (
    CUSTOMER_DATA_URL,
    METER_READING_URL,
    RELAY_CONTROL_URL,
    RELAY_MARKET_URL,
)
from .exceptions import (
    EleniaAuthError,
    EleniaConnectionError,
    EleniaError,
    raise_for_server_error,
    translate_network_errors,
)
from .types import Measurements, RelayData, RelayMarketDataList, parse_relay

_LOGGER = logging.getLogger(__name__)

# The customer token lasts about 3 hours; renew it a little before that.
CUSTOMER_TOKEN_LIFETIME = timedelta(hours=2, minutes=55)
AUTH_RETRY_COOLDOWN = timedelta(minutes=5)

_REJECTED = (401, 403)
_METER_ZONE = ZoneInfo("Europe/Helsinki")


class EleniaApiClient:
    """Talks to Elenia on behalf of one Aina account.

    The session must be an HA-managed session with its own cookie jar
    (`async_create_clientsession`). Raises EleniaAuthError when the Aina account
    credentials are rejected, EleniaConnectionError when Elenia is unreachable,
    and EleniaError for any other unusable answer.
    """

    def __init__(
        self, session: aiohttp.ClientSession, email: str, password: str
    ) -> None:
        self._session = session
        self._auth = AinaAuth(session, email, password)
        self._customer_token: str | None = None
        self._customer_token_expires_at = dt_util.utcnow()
        self._auth_retry_after = dt_util.utcnow()
        self._customers: dict[str, dict] = {}

    async def async_get_customers(self) -> dict[str, dict]:
        """Return the customers of the Aina account, keyed by customer ID.

        Also obtains the customer token for the data calls; while that token is
        valid, the customers from the last fetch are returned.
        """
        if self._customer_token and dt_util.utcnow() < self._customer_token_expires_at:
            return self._customers

        if dt_util.utcnow() < self._auth_retry_after:
            raise EleniaConnectionError("Customer token renewal temporarily delayed")
        return await self._async_renew_customers()

    async def _async_renew_customers(self) -> dict[str, dict]:
        """Replace cached credentials only after a complete successful login."""
        applications_token = await self._auth.async_get_applications_token()
        status, data = await self._async_get(
            CUSTOMER_DATA_URL, applications_token, None, "Customer data"
        )
        if status in _REJECTED:
            # A brand-new applications token was refused: the Aina account
            # can't use Elenia's data.
            raise EleniaAuthError("Customer data: applications token rejected")
        if status != 200 or not isinstance(data, dict):
            raise EleniaError(f"Customer data: HTTP {status}")

        token = data.get("token")
        if not token:
            raise EleniaError("Customer data contained no customer token")
        self._customer_token = token
        self._customer_token_expires_at = dt_util.utcnow() + CUSTOMER_TOKEN_LIFETIME
        self._customers = data.get("customer_datas") or {}
        _LOGGER.debug("Fetched customer data and a new customer token")
        return self._customers

    async def async_get_meter_readings(
        self, customer_id: str, gsrn: str
    ) -> Measurements:
        """Read today's Finland-local data, or yesterday if today is still empty."""
        day = dt_util.utcnow().astimezone(_METER_ZONE).date()
        params = {
            "customer_ids": customer_id,
            "gsrn": gsrn,
            "day": day.isoformat(),
        }
        data = await self._async_get_customer_resource(
            METER_READING_URL, params, "Meter readings"
        )
        if data == []:
            # At midnight the current day may not have its first reading yet.
            # One previous-day request avoids a gap without scanning older days.
            params["day"] = (day - timedelta(days=1)).isoformat()
            data = await self._async_get_customer_resource(
                METER_READING_URL, params, "Meter readings"
            )
        if not isinstance(data, list) or not data:
            raise EleniaError("Meter readings: no readings in answer")
        return data

    async def async_get_relay_schedule(
        self, gsrn: str, serialnumber: str | None
    ) -> RelayData | None:
        """Return the relay schedules of a metering point's meter."""
        if not serialnumber:
            return None
        data = await self._async_get_customer_resource(
            RELAY_CONTROL_URL,
            {"gsrn": gsrn, "serialnumber": serialnumber},
            "Relay schedule",
        )
        if data is None:
            return None
        if not isinstance(data, dict):
            raise EleniaError("Relay schedule: unexpected answer")
        try:
            return RelayData(
                relay1=parse_relay(data.get("relay1")),
                relay2=parse_relay(data.get("relay2")),
                revision=json.dumps([data.get("modified_utc"), data.get("message_id")]),
            )
        except (KeyError, TypeError, ValueError) as err:
            raise EleniaError("Relay schedule: invalid data") from err

    async def async_get_market_data(
        self, gsrn: str, relay: Literal[1, 2]
    ) -> RelayMarketDataList:
        """Return the market data of one relay of a metering point."""
        data = await self._async_get_customer_resource(
            RELAY_MARKET_URL, {"gsrn": gsrn, "relay": relay}, "Market data"
        )
        if data is None:
            return RelayMarketDataList()
        if not isinstance(data, list):
            raise EleniaError("Market data: unexpected answer")
        return RelayMarketDataList.from_json(data)

    async def _async_get_customer_resource(
        self, url: str, params: dict[str, Any], what: str
    ) -> Any:
        """GET a resource that the customer token unlocks.

        If the customer token is rejected, signs in again once and retries.
        The cooldown is shared by all endpoints, so an unavailable optional
        service cannot trigger a new login for each subsequent resource.
        """
        await self.async_get_customers()
        status, data = await self._async_get(url, self._customer_token, params, what)
        if status in _REJECTED and dt_util.utcnow() >= self._auth_retry_after:
            _LOGGER.debug("%s: customer token rejected, signing in again", what)
            self._auth_retry_after = dt_util.utcnow() + AUTH_RETRY_COOLDOWN
            await self._async_renew_customers()
            status, data = await self._async_get(
                url, self._customer_token, params, what
            )
            # Keep the renewed token: other resources may still accept it.
            # A second rejection is retried only after the cooldown.
        if status != 200:
            raise EleniaError(f"{what}: HTTP {status}")
        return data

    async def _async_get(
        self, url: str, bearer: str | None, params: dict[str, Any] | None, what: str
    ) -> tuple[int, Any]:
        async with (
            translate_network_errors(what),
            self._session.get(
                url,
                headers={
                    "Authorization": f"Bearer {bearer}",
                    "Accept": "application/json",
                },
                params=params,
            ) as resp,
        ):
            raise_for_server_error(resp.status, what)
            if resp.status != 200:
                return resp.status, None
            try:
                return resp.status, await resp.json(content_type=None)
            except ValueError as err:
                raise EleniaError(f"{what}: unreadable answer") from err
