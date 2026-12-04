"""Polls Elenia for one metering point."""

import logging
from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import EleniaApiClient
from .const import CONF_CUSTOMER_ID, CONF_GSRN, UPDATE_INTERVAL
from .exceptions import EleniaAuthError, EleniaError
from .market import RelayMarketCache
from .types import Measurements, RelayData, RelayMarketDataList

_LOGGER = logging.getLogger(__name__)

type EleniaConfigEntry = ConfigEntry[EleniaCoordinator]


@dataclass
class CoordinatorData:
    metering_point: dict
    consumption_data: Measurements
    relay_schedule_data: RelayData | None
    relay1_market_data: RelayMarketDataList
    relay2_market_data: RelayMarketDataList


class EleniaCoordinator(DataUpdateCoordinator[CoordinatorData]):
    """Fetches meter readings, relay schedule and market data of a metering point."""

    config_entry: EleniaConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: EleniaConfigEntry, client: EleniaApiClient
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name="Elenia",
            update_interval=UPDATE_INTERVAL,
        )
        self.client = client
        self.customer_id: str = entry.data[CONF_CUSTOMER_ID]
        self.gsrn: str = entry.data[CONF_GSRN]
        self._market1 = RelayMarketCache(client, self.gsrn, 1)
        self._market2 = RelayMarketCache(client, self.gsrn, 2)

    async def _async_update_data(self) -> CoordinatorData:
        try:
            return await self._async_fetch()
        except EleniaAuthError as err:
            raise ConfigEntryAuthFailed("Credentials rejected by Elenia") from err
        except EleniaError as err:
            raise UpdateFailed(str(err)) from err

    async def _async_fetch(self) -> CoordinatorData:
        customers = await self.client.async_get_customers()
        metering_point = next(
            (
                point
                for point in customers.get(self.customer_id, {}).get(
                    "meteringpoints", []
                )
                if point.get("gsrn") == self.gsrn
            ),
            None,
        )
        if metering_point is None:
            raise EleniaError("Metering point not found in customer data")

        consumption = await self.client.async_get_meter_readings(
            self.customer_id, self.gsrn
        )
        schedule = await self._optional(
            self.client.async_get_relay_schedule(
                self.gsrn, metering_point.get("device_serialnumber")
            ),
            None,
        )
        return CoordinatorData(
            metering_point=metering_point,
            consumption_data=consumption,
            relay_schedule_data=schedule,
            relay1_market_data=await self._optional(
                self._market1.async_get(
                    schedule.relay1 if schedule else None,
                    schedule.revision if schedule else "",
                ),
                RelayMarketDataList(),
            ),
            relay2_market_data=await self._optional(
                self._market2.async_get(
                    schedule.relay2 if schedule else None,
                    schedule.revision if schedule else "",
                ),
                RelayMarketDataList(),
            ),
        )

    async def _optional(self, request, default):
        """Unavailable optional data must not prevent meter readings updating."""
        try:
            return await request
        except EleniaAuthError:
            raise
        except EleniaError:
            _LOGGER.debug("Optional relay resource unavailable")
            return default
