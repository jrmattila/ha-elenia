"""One planned-state entity per relay; this does not report physical contacts."""

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.util import dt as dt_util

from .entity import CurrentEntity
from .types import MARKET_ZONE


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities([RelaySensor(entry.runtime_data, relay) for relay in (1, 2)])


class RelaySensor(CurrentEntity, BinarySensorEntity):
    def __init__(self, coordinator, relay):
        super().__init__(coordinator)
        self.relay = relay
        self._attr_name = f"Relay {relay} planned state"
        self._attr_unique_id = f"elenia_{coordinator.gsrn}_relay_{relay}_planned"

    def _schedule(self):
        schedule = self.coordinator.data.relay_schedule_data
        return getattr(schedule, f"relay{self.relay}") if schedule else None

    @property
    def is_on(self):
        schedule = self._schedule()
        if schedule is None:
            return None
        now = dt_util.utcnow()
        if schedule.control_type == "calendar":
            return bool(schedule.hours_on[now.astimezone(MARKET_ZONE).hour])
        market = getattr(self.coordinator.data, f"relay{self.relay}_market_data")
        slot = market.slot(now)
        return slot.planned_on if slot else None

    @property
    def available(self):
        return super().available and self.is_on is not None

    @property
    def extra_state_attributes(self):
        schedule = self._schedule()
        return {"control_mode": schedule.control_type} if schedule else {}
