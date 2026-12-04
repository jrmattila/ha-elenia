from datetime import timedelta

DOMAIN = "elenia"
PLATFORMS = ["sensor", "binary_sensor"]
AINA_API_URL = "https://api.aina.elenia.fi/api"
# The Aina portal's own address; Aina checks that calls come from it.
AINA_ORIGIN = "https://aina.elenia.fi"
API_URL = "https://public.sgp-prod.aws.elenia.fi/api"
CUSTOMER_DATA_URL = API_URL + "/gen/customer_data_and_token"
METER_READING_URL = API_URL + "/gen/meter_reading"
RELAY_CONTROL_URL = API_URL + "/gen/relay_control"
RELAY_MARKET_URL = API_URL + "/gen/relay_market"
UPDATE_INTERVAL = timedelta(hours=1)
CONF_CUSTOMER_ID = "customer_id"
CONF_GSRN = "gsrn"
CONF_PRICE_SENSOR_FOR_EACH_HOUR = "price_sensor_for_each_hour"
CONF_RELAY_SENSOR_FOR_EACH_HOUR = "relay_sensor_for_each_hour"
