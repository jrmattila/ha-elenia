"""Small parsed values; schedules stay in memory, never in entity attributes."""

import json
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from math import isfinite
from zoneinfo import ZoneInfo

MARKET_ZONE = ZoneInfo("Europe/Helsinki")
type Measurements = list[dict]


def number(value) -> float | None:
    """Only finite JSON numbers are measurements (not flags or numeric strings)."""
    if (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and isfinite(value)
    ):
        return float(value)
    return None


def measurement_time(row: dict) -> datetime | None:
    try:
        stamp = datetime.fromisoformat(row["dt"])
        return (
            stamp.replace(tzinfo=UTC) if stamp.tzinfo is None else stamp.astimezone(UTC)
        )
    except (KeyError, TypeError, ValueError):
        return None


@dataclass(frozen=True)
class Relay:
    control_type: str
    subtype: str
    hours_on: tuple[int, ...] = ()
    control_snapshot: str = field(default="", repr=False)


def parse_relay(data) -> Relay | None:
    if not isinstance(data, dict):
        return None
    mode, subtype = data.get("control_type"), data.get("subtype")
    # Compare every control parameter, including dynamic hours/price/zones.
    # Names are presentation only; none of this snapshot goes on an entity.
    control_snapshot = json.dumps(
        {key: value for key, value in data.items() if key != "relayname_user"},
        sort_keys=True,
    )
    if (mode, subtype) == ("dynamic", "market"):
        return Relay("dynamic", "market", control_snapshot=control_snapshot)
    if (mode, subtype) == ("calendar", "hours"):
        hours = data.get("hours_on")
        if (
            isinstance(hours, list)
            and len(hours) == 24
            and all(type(h) is int and h in (0, 1) for h in hours)
        ):
            return Relay("calendar", "hours", tuple(hours), control_snapshot)
    # Default control does not specify the meter's actual fallback plan.
    return None


@dataclass(frozen=True)
class RelayData:
    relay1: Relay | None
    relay2: Relay | None
    revision: str = field(default="", repr=False)


@dataclass(frozen=True)
class MarketSlot:
    spot: float | None
    distribution: float | None
    planned_on: bool | None


@dataclass(frozen=True)
class RelayMarketData:
    start: datetime
    end: datetime
    prices: tuple[float | None, ...]
    distribution_prices: tuple[float | None, ...]
    hours_on: frozenset[int] | None

    @property
    def complete_prices(self) -> bool:
        return all(
            value is not None for value in self.prices + self.distribution_prices
        )

    @classmethod
    def from_json(cls, row: dict):
        day = date.fromisoformat(row["day"])
        start = datetime.combine(day, time(), MARKET_ZONE).astimezone(UTC)
        end = datetime.combine(day + timedelta(days=1), time(), MARKET_ZONE).astimezone(
            UTC
        )
        quarters = int((end - start).total_seconds() // 900)
        raw_prices = row.get("prices")
        prices = _quarters(raw_prices, quarters)
        distribution = _quarters(row.get("distribution_prices"), quarters)
        on = row.get("hours_on")
        selected = None
        if (
            row.get("status") == "valid"
            and isinstance(raw_prices, list)
            and len(raw_prices) in (quarters, quarters // 4)
            and isinstance(on, list)
            and all(type(i) is int and 0 <= i < len(raw_prices) for i in on)
        ):
            factor = 4 if len(raw_prices) == quarters // 4 else 1
            selected = frozenset(i * factor + q for i in on for q in range(factor))
        return cls(start, end, prices, distribution, selected)

    def slot(self, now: datetime) -> MarketSlot | None:
        now = now.astimezone(UTC)
        if not self.start <= now < self.end:
            return None
        index = int((now - self.start).total_seconds() // 900)
        return MarketSlot(
            self.prices[index],
            self.distribution_prices[index],
            index in self.hours_on if self.hours_on is not None else None,
        )


def _quarters(values, count: int) -> tuple[float | None, ...]:
    """Normalize elapsed hourly/quarter-hour prices from cents/kWh to EUR/kWh."""
    if not isinstance(values, list) or len(values) not in (count, count // 4):
        return (None,) * count
    factor = 4 if len(values) == count // 4 else 1
    return tuple(
        None if (n := number(v)) is None else n / 100
        for v in values
        for _ in range(factor)
    )


@dataclass(frozen=True)
class RelayMarketDataList:
    data: tuple[RelayMarketData, ...] = ()

    @classmethod
    def from_json(cls, rows):
        items = []
        for row in rows:
            try:
                items.append(RelayMarketData.from_json(row))
            except (KeyError, TypeError, ValueError):
                continue
        return cls(tuple(items))

    def slot(self, now: datetime) -> MarketSlot | None:
        return next(
            (slot for day in self.data if (slot := day.slot(now)) is not None), None
        )
