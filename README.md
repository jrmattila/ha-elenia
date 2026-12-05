# Elenia for Home Assistant

Electricity consumption, current prices and planned relay states from Elenia.
Requires Home Assistant 2026.1.0 or newer and a newer meter that provides
five-minute consumption readings.

## Setup

Download **Elenia** from HACS and restart Home Assistant.

1. Open **Settings → Devices & services → Add integration → Elenia**.
2. Enter your Aina account email and password.
3. Select the metering point.

Bank and mobile ID login are not supported. If an existing entry uses something
other than your Aina email, remove it and add the integration again.

## Sensors

| Sensor | What it shows |
| --- | --- |
| Electric consumption total and phases 1–3 | Cumulative energy readings in kWh |
| Current spot price | Spot price in EUR/kWh |
| Current distribution price | Distribution price in EUR/kWh |
| Current spot and distribution price | The sum of those two prices in EUR/kWh |
| Relay 1 / Relay 2 planned state | Whether each relay is scheduled to be on right now |

Meter readings and relay settings are checked hourly. Current prices and relay
states update every 15 minutes using cached data. Missing price or relay data
doesn't prevent consumption readings from updating.

Relay sensors report the schedule only. **Off** means the relay isn't scheduled
on during the current interval. **Unavailable** means its current schedule is
unknown.

## Tracking consumption

The consumption sensors show running totals. To track hourly or daily usage,
create a [Utility Meter helper](https://www.home-assistant.io/integrations/utility_meter/)
under **Settings → Devices & services → Helpers → Create helper**.

Select the total consumption sensor as the input, choose an hourly or daily
cycle, and leave **Delta values** disabled. Tracking starts when the helper is
created. Delayed readings can affect which period the usage is counted in.

## Upgrading from 1.x

Version 2 replaces the old hourly price and relay entities. Update your
dashboards and automations to use the new sensors, then remove any unused old
entities. Consumption entities are unchanged. Old price and relay history is
not migrated.

---

This is an unofficial integration, not affiliated with or endorsed by Elenia
Verkko Oyj.
