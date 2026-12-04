"""Bounded, in-memory delivery-day data for one metering point and relay."""

from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import Literal

from homeassistant.util import dt as dt_util

from .api import EleniaApiClient
from .exceptions import EleniaAuthError, EleniaError
from .types import MARKET_ZONE, Relay, RelayMarketData, RelayMarketDataList

PLAN_REFRESH_INTERVAL = timedelta(hours=6)
MIN_RETRY_INTERVAL = timedelta(hours=1)
MAX_RETRY_INTERVAL = timedelta(hours=4)


class RelayMarketCache:
    """Reuse daily prices, while invalidating and periodically checking plans."""

    def __init__(
        self, client: EleniaApiClient, gsrn: str, relay: Literal[1, 2]
    ) -> None:
        self._client = client
        self._gsrn = gsrn
        self._relay = relay
        self._days: dict[datetime, RelayMarketData] = {}
        self._control: tuple[Relay | None, str] | None = None
        self._day: date | None = None
        self._retry_after = dt_util.utcnow()
        self._retry_delay = MIN_RETRY_INTERVAL
        self._plan_refresh_after = dt_util.utcnow()

    async def async_get(
        self, relay: Relay | None, revision: str
    ) -> RelayMarketDataList:
        now = dt_util.utcnow()
        today = now.astimezone(MARKET_ZONE).date()
        tomorrow = today + timedelta(days=1)
        self._days = {
            start: row
            for start, row in self._days.items()
            if today <= start.astimezone(MARKET_ZONE).date() <= tomorrow
        }
        changed = self._control != (relay, revision)
        self._control = (relay, revision)
        if changed or self._day != today:
            # A new control or delivery day must not inherit an old failure's wait.
            self._retry_after = now
            self._retry_delay = MIN_RETRY_INTERVAL
        self._day = today
        if changed:
            self._clear_plans()

        current = self._current(now)
        dynamic = relay is not None and relay.control_type == "dynamic"
        needs_prices = current is None or not current.complete_prices
        needs_plan = dynamic and (
            current is None
            or current.hours_on is None
            or now >= self._plan_refresh_after
        )
        if (needs_prices or needs_plan) and now >= self._retry_after:
            self._retry_after = now + self._retry_delay
            self._retry_delay = min(self._retry_delay * 2, MAX_RETRY_INTERVAL)
            # Prices survive failed or partial refreshes; unconfirmed plans don't.
            self._clear_plans()
            try:
                response = await self._client.async_get_market_data(
                    self._gsrn, self._relay
                )
            except EleniaAuthError:
                raise
            except EleniaError:
                response = RelayMarketDataList()
            for row in response.data:
                if today <= row.start.astimezone(MARKET_ZONE).date() <= tomorrow:
                    old = self._days.get(row.start)
                    if old is not None:
                        row = replace(
                            row,
                            prices=old.prices
                            if all(v is not None for v in old.prices)
                            else row.prices,
                            distribution_prices=old.distribution_prices
                            if all(v is not None for v in old.distribution_prices)
                            else row.distribution_prices,
                        )
                    self._days[row.start] = row
            current = self._current(now)
            if current is not None and (not dynamic or current.hours_on is not None):
                self._plan_refresh_after = now + PLAN_REFRESH_INTERVAL
                if current.complete_prices:
                    self._retry_delay = MIN_RETRY_INTERVAL
                    self._retry_after = now
        return RelayMarketDataList(tuple(self._days.values()))

    def _current(self, now: datetime) -> RelayMarketData | None:
        return next(
            (row for row in self._days.values() if row.start <= now < row.end), None
        )

    def _clear_plans(self) -> None:
        self._days = {
            start: replace(row, hours_on=None) for start, row in self._days.items()
        }
