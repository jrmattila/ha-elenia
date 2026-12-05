# Changelog

## 2.0.0

- Restore Aina email/password login, rotated CSRF cookies, customer-token reuse
  and renewal, and Home Assistant reauthentication.
- Use HA-managed HTTP sessions and standard setup/retry/auth-failure handling.
- Keep consumption updating when optional relay or market endpoints are missing.
  Calendar-controlled relays can have null market data.
- Publish four cumulative energy sensors, three current EUR/kWh price sensors
  and two planned-state binary sensors. Update cached current values on each
  quarter-hour boundary, using Helsinki delivery days and UTC meter timestamps.
- Support hourly and quarter-hour market data, hourly distribution normalization,
  and elapsed slots across DST transitions. No live DST capture verified yet.
- Cache complete delivery-day prices and reuse available tomorrow data at midnight.
  Bound missing-data retries; refresh dynamic plans when controls change and at
  six-hour intervals, independently of daily price reuse.
- Keep history/statistics native to HA. No custom archive or historical backfill.
- Require Home Assistant 2026.1.0 or newer.

### Breaking changes

Old hourly price/relay entities and their configuration options are removed.
Current price and relay entities also get new unique IDs: units change from
ambiguous `cent` to EUR/kWh, and relays now use the binary-sensor platform with
explicit planned-state meaning. Dashboard cards, templates and automations
must be updated. No old-data or entity migration is provided. Old entities may
remain unavailable until removed from the entity registry. Consumption unique
IDs are retained. The major beta version replaces the earlier 1.2.0-beta.1 plan.
