"""Signing in to Aina with an Aina account.

The API client only asks this module for an applications token. The Aina
login is a cookie session guarded by a CSRF token:

1. GET csrf-token sets the csrf_token cookie.
2. POST the email and password; Aina sets the session cookies (and a new
   csrf_token cookie).
3. GET customerships gives the user ID.
4. POST for the user's applications token.

Every Aina call sends the csrf_token cookie's value as it is right before
that call, since Aina rotates it. Cookies, the CSRF value and tokens are never
logged.
"""

import json
import logging
from typing import Any
from urllib.parse import quote

import aiohttp
from yarl import URL

from .const import AINA_API_URL, AINA_ORIGIN
from .exceptions import (
    EleniaAuthError,
    EleniaConnectionError,
    EleniaError,
    raise_for_server_error,
    translate_network_errors,
)

_LOGGER = logging.getLogger(__name__)

# Aina only answers calls that look like they come from the Aina portal.
_AINA_HEADERS = {
    "Origin": AINA_ORIGIN,
    "Referer": f"{AINA_ORIGIN}/",
    "Accept": "application/json",
}
_AINA_URL = URL(AINA_API_URL)
# Aina sets its cookies for the whole Aina domain.
_AINA_COOKIE_DOMAIN = "aina.elenia.fi"
_CSRF_COOKIE = "csrf_token"
_REJECTED = (401, 403)
_RATE_LIMITED = 429


class AinaAuth:
    """Signs in to Aina with an Aina account and hands out applications tokens.

    The session's cookie jar holds the Aina session, so the session must not
    be shared with other Aina accounts.
    """

    def __init__(
        self, session: aiohttp.ClientSession, email: str, password: str
    ) -> None:
        self._session = session
        self._email = email
        self._password = password

    async def async_get_applications_token(self) -> str:
        """Sign in to Aina from scratch and return a new applications token.

        Every call is a full login, and Aina rate-limits logins: ask only when
        a new customer token is needed. Raises EleniaAuthError if Aina rejects
        the Aina account (wrong email or password, or the account needs strong
        authentication), EleniaConnectionError if Aina is unreachable or
        rate-limits the login, and EleniaError for any other unusable answer.
        """
        self._session.cookie_jar.clear_domain(_AINA_COOKIE_DOMAIN)
        await self._async_call("GET", "csrf-token", "Aina CSRF token", csrf=False)

        body = await self._async_call(
            "POST",
            "auth/login/credentials-authentication",
            "Aina login",
            payload={"email": self._email, "password": self._password},
        )
        if isinstance(body, dict) and body.get("error"):
            raise EleniaAuthError("Aina login: rejected")

        body = await self._async_call("GET", "customerships", "Aina customerships")
        user_id = _user_id(body)
        if not user_id:
            raise EleniaError("Aina customerships: no user ID")

        body = await self._async_call(
            "POST",
            f"auth/access/token/{quote(user_id, safe='')}/v2/bearer",
            "Aina applications token",
            payload={},
        )
        token = _applications_token(body)
        if not token:
            raise EleniaError("Aina applications token: no token in answer")
        _LOGGER.debug("Signed in to Aina")
        return token

    async def _async_call(
        self,
        method: str,
        path: str,
        what: str,
        *,
        payload: dict[str, Any] | None = None,
        csrf: bool = True,
    ) -> Any:
        """Make one Aina call and return its decoded body (None if empty)."""
        headers = dict(_AINA_HEADERS)
        if csrf:
            headers["x-csrf-token"] = self._csrf_token(what)
        async with (
            translate_network_errors(what),
            self._session.request(
                method, f"{AINA_API_URL}/{path}", json=payload, headers=headers
            ) as resp,
        ):
            raise_for_server_error(resp.status, what)
            if resp.status in _REJECTED:
                raise EleniaAuthError(f"{what}: HTTP {resp.status}")
            if resp.status == _RATE_LIMITED:
                raise EleniaConnectionError(f"{what}: rate limited")
            if not 200 <= resp.status < 300:
                raise EleniaError(f"{what}: HTTP {resp.status}")
            raw = await resp.read()
        if not raw:
            return None
        try:
            return json.loads(raw)
        except ValueError as err:
            raise EleniaError(f"{what}: unreadable answer") from err

    def _csrf_token(self, what: str) -> str:
        """The csrf_token cookie's value as it would be sent to Aina now."""
        cookie = self._session.cookie_jar.filter_cookies(_AINA_URL).get(_CSRF_COOKIE)
        if cookie is None or not cookie.value:
            raise EleniaError(f"{what}: Aina set no CSRF cookie")
        return cookie.value


def _user_id(body: Any) -> str | None:
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, dict):
        return None
    user = data.get("user")
    if isinstance(user, dict) and user.get("userId"):
        return str(user["userId"])
    for mandated in data.get("mandatedUsers") or []:
        if isinstance(mandated, dict) and mandated.get("userId"):
            return str(mandated["userId"])
    return None


def _applications_token(body: Any) -> str | None:
    """The token from data.token or data.data.token; Aina has used both."""
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, dict):
        return None
    inner = data.get("data")
    token = data.get("token") or (
        inner.get("token") if isinstance(inner, dict) else None
    )
    return str(token) if token else None
