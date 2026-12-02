"""Constants for the Heat Pump Monitor integration."""

DOMAIN = "heat_pump_monitor"

# Configuration keys
CONF_INSIDE_TEMP = "inside_temp_sensor"
CONF_OUTSIDE_TEMP = "outside_temp_sensor"
CONF_POWER_IN_SENSOR = "power_in_sensor"
CONF_POWER_OUT_SENSOR = "power_out_sensor"
CONF_MODE_SENSOR = "mode_sensor"
CONF_IMMERSION_POWER_SENSOR = "immersion_power_sensor"
CONF_BACKFILL_DAYS = "backfill_days"
CONF_FORCE_BACKFILL = "force_backfill"
CONF_DESIGN_TEMP = "design_temperature"
CONF_SETPOINT = "setpoint"
CONF_INFLUXDB_ENABLED = "influxdb_enabled"
CONF_INFLUXDB_HOST = "influxdb_host"
CONF_INFLUXDB_TOKEN = "influxdb_token"
CONF_INFLUXDB_ORG = "influxdb_org"
CONF_INFLUXDB_BUCKET = "influxdb_bucket"

# Default values
DEFAULT_BACKFILL_DAYS = 30
DEFAULT_FORCE_BACKFILL = False
DEFAULT_DESIGN_TEMP = -3.2
DEFAULT_SETPOINT = 21.0
DEFAULT_INFLUXDB_ENABLED = False
DEFAULT_INFLUXDB_HOST = "http://localhost:8086"
DEFAULT_INFLUXDB_ORG = ""
DEFAULT_INFLUXDB_BUCKET = "homeassistant"

# Mode values
MODE_CH = "CH"
MODE_DHW = "DHW"

# Sensor unique ID suffixes
SENSOR_MEAN_INSIDE_TEMP = "daily_mean_inside_temp"
SENSOR_MEAN_OUTSIDE_TEMP = "daily_mean_outside_temp"
SENSOR_COMBINED_ENERGY_IN = "daily_combined_energy_in"
SENSOR_COMBINED_ENERGY_OUT = "daily_combined_energy_out"
SENSOR_CH_ENERGY_IN = "daily_ch_energy_in"
SENSOR_CH_ENERGY_OUT = "daily_ch_energy_out"
SENSOR_DHW_ENERGY_IN = "daily_dhw_energy_in"
SENSOR_DHW_ENERGY_OUT = "daily_dhw_energy_out"
SENSOR_IMMERSION_ENERGY = "daily_immersion_energy"
SENSOR_COMBINED_SCOP = "daily_combined_scop"
SENSOR_CH_SCOP = "daily_ch_scop"
SENSOR_DHW_SCOP = "daily_dhw_scop"

# Sensor display names
SENSOR_NAMES = {
    SENSOR_MEAN_INSIDE_TEMP: "Daily Mean Inside Temperature",
    SENSOR_MEAN_OUTSIDE_TEMP: "Daily Mean Outside Temperature",
    SENSOR_COMBINED_ENERGY_IN: "Daily Combined Energy In",
    SENSOR_COMBINED_ENERGY_OUT: "Daily Combined Energy Out",
    SENSOR_CH_ENERGY_IN: "Daily CH Energy In",
    SENSOR_CH_ENERGY_OUT: "Daily CH Energy Out",
    SENSOR_DHW_ENERGY_IN: "Daily DHW Energy In",
    SENSOR_DHW_ENERGY_OUT: "Daily DHW Energy Out",
    SENSOR_IMMERSION_ENERGY: "Daily Immersion Energy",
    SENSOR_COMBINED_SCOP: "Daily Combined SCOP",
    SENSOR_CH_SCOP: "Daily CH SCOP",
    SENSOR_DHW_SCOP: "Daily DHW SCOP",
}
