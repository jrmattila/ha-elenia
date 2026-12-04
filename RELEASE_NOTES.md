# 2.0.0

Major refactoring: login fixed, better caching for data.

**Breaking upgrade:** old hourly entities are removed. Current prices are now EUR/kWh, and relay plans are binary sensors with new IDs. 

Update dashboards and automations; old unavailable registry entries can be removed manually. 
There is no migration of old price/relay history.

Requires HA 2026.1.0+. You might need to re-add the integration if login does not work.

History and statistics use native HA storage, with hourly long-term consumption
summaries.
