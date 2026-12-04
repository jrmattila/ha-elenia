"""Latest cumulative readings and current quarter-hour prices."""

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import UnitOfEnergy
from homeassistant.util import dt as dt_util

from .entity import CurrentEntity, EleniaEntity
from .types import measurement_time, number


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data
    async_add_entities(
        [
            *(ConsumptionSensor(coordinator, attr) for attr in ("a", "a1", "a2", "a3")),
            *(
                PriceSensor(coordinator, kind)
                for kind in ("prices", "distribution_prices", "total")
            ),
        ]
    )


class ConsumptionSensor(EleniaEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_state_class = SensorStateClass.TOTAL_INCREASING

    def __init__(self, coordinator, attribute):
        super().__init__(coordinator)
        self.attribute = attribute
        suffix = "total" if attribute == "a" else f"phase {attribute[-1]}"
        self._attr_name = f"Electric consumption {suffix}"
        self._attr_unique_id = f"elenia_{coordinator.gsrn}_{attribute}"

    def _latest(self):
        rows = [
            (stamp, row)
            for row in self.coordinator.data.consumption_data
            if isinstance(row, dict) and (stamp := measurement_time(row)) is not None
        ]
        return max(rows, key=lambda pair: pair[0]) if rows else (None, {})

    @property
    def native_value(self):
        _, row = self._latest()
        value = number(row.get(self.attribute))
        return value / 1000 if value is not None else None

    @property
    def available(self):
        return super().available and self.native_value is not None

    @property
    def extra_state_attributes(self):
        stamp, _ = self._latest()
        return {"latest_measurement_time": stamp.isoformat()} if stamp else {}


class PriceSensor(CurrentEntity, SensorEntity):
    _attr_native_unit_of_measurement = "EUR/kWh"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, kind):
        super().__init__(coordinator)
        self.kind = kind
        self._attr_unique_id = f"elenia_{coordinator.gsrn}_current_{kind}"
        self._attr_name = {
            "prices": "Current spot price",
            "distribution_prices": "Current distribution price",
            "total": "Current spot and distribution price",
        }[kind]

    @property
    def native_value(self):
        # Prefer relay 2 for continuity; fall back to relay 1 if it has this value.
        data = self.coordinator.data
        for market in (data.relay2_market_data, data.relay1_market_data):
            slot = market.slot(dt_util.utcnow())
            if slot is None:
                continue
            if self.kind == "prices":
                value = slot.spot
            elif self.kind == "distribution_prices":
                value = slot.distribution
            else:
                value = (
                    slot.spot + slot.distribution
                    if slot.spot is not None and slot.distribution is not None
                    else None
                )
            if value is not None:
                return value
        return None

    @property
    def available(self):
        return super().available and self.native_value is not None
