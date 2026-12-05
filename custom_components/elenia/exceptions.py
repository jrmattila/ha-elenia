"""Errors raised by the Elenia API client, and how network failures become them."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import aiohttp

REQUEST_TIMEOUT = 10  # seconds


class EleniaError(Exception):
    """Elenia answered with something the client can't use."""


class EleniaConnectionError(EleniaError):
    """Elenia couldn't be reached, timed out, or answered with a server error."""


class EleniaAuthError(EleniaError):
    """Elenia rejected the Aina account credentials."""


@asynccontextmanager
async def translate_network_errors(what: str) -> AsyncIterator[None]:
    """Time-limit a request and turn network failures into EleniaConnectionError.

    `what` names the request in the error message; it must not contain secrets.
    """
    try:
        async with asyncio.timeout(REQUEST_TIMEOUT):
            yield
    except (TimeoutError, aiohttp.ClientError) as err:
        raise EleniaConnectionError(f"{what}: {type(err).__name__}") from err


def raise_for_server_error(status: int, what: str) -> None:
    """Treat a 5xx answer like an unreachable Elenia."""
    if status >= 500:
        raise EleniaConnectionError(f"{what}: HTTP {status}")
