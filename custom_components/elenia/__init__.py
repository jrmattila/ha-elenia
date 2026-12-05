"""The Elenia integration."""

from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .api import EleniaApiClient
from .const import PLATFORMS
from .coordinator import EleniaConfigEntry, EleniaCoordinator


async def async_setup_entry(hass: HomeAssistant, entry: EleniaConfigEntry) -> bool:
    """Set up one metering point.

    Raises ConfigEntryNotReady if Elenia is unreachable and ConfigEntryAuthFailed
    if the Aina account credentials are rejected (via the first refresh).
    """
    # Own session, so the Aina session's cookies stay separate; HA closes it
    # when the entry unloads.
    client = EleniaApiClient(
        async_create_clientsession(hass),
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
    )
    coordinator = EleniaCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: EleniaConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
