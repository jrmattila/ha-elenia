"""Common device metadata and clock updates for current schedule values."""

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.event import async_track_utc_time_change
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import EleniaCoordinator


class EleniaEntity(CoordinatorEntity[EleniaCoordinator]):
    @property
    def device_info(self):
        return DeviceInfo(
            identifiers={(DOMAIN, self.coordinator.gsrn)},
            manufacturer="Elenia",
            name=self.coordinator.name,
        )


class CurrentEntity(EleniaEntity):
    """Re-evaluate cached schedules on the boundary without a network request."""

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(
            async_track_utc_time_change(
                self.hass, self._clock_changed, minute=[0, 15, 30, 45], second=0
            )
        )

    @callback
    def _clock_changed(self, now):
        self.async_write_ha_state()
