"""Sensor platform for Heat Pump Monitor."""
from __future__ import annotations

import aiohttp
from datetime import datetime, timedelta
import logging
from typing import Any

from homeassistant.components.recorder import get_instance, history
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    statistics_during_period,
)
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfEnergy, UnitOfPower, UnitOfTemperature
from homeassistant.helpers import entity_registry as er
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.start import async_at_started
from homeassistant.util import dt as dt_util

from .const import (
    CONF_BACKFILL_DAYS,
    CONF_POWER_IN_SENSOR,
    CONF_FORCE_BACKFILL,
    CONF_IMMERSION_POWER_SENSOR,
    CONF_INFLUXDB_BUCKET,
    CONF_INFLUXDB_ENABLED,
    CONF_INFLUXDB_HOST,
    CONF_INFLUXDB_ORG,
    CONF_INFLUXDB_TOKEN,
    CONF_INSIDE_TEMP,
    CONF_MODE_SENSOR,
    CONF_OUTSIDE_TEMP,
    CONF_POWER_OUT_SENSOR,
    DEFAULT_BACKFILL_DAYS,
    DEFAULT_FORCE_BACKFILL,
    DOMAIN,
    MODE_CH,
    MODE_DHW,
    SENSOR_CH_ENERGY_IN,
    SENSOR_CH_ENERGY_OUT,
    SENSOR_CH_SCOP,
    SENSOR_COMBINED_ENERGY_IN,
    SENSOR_COMBINED_ENERGY_OUT,
    SENSOR_COMBINED_SCOP,
    SENSOR_DHW_ENERGY_IN,
    SENSOR_DHW_ENERGY_OUT,
    SENSOR_DHW_SCOP,
    SENSOR_IMMERSION_ENERGY,
    SENSOR_MEAN_INSIDE_TEMP,
    SENSOR_MEAN_OUTSIDE_TEMP,
    SENSOR_NAMES,
)

_LOGGER = logging.getLogger(__name__)

# Warn when more than this share of a day's energy in had no valid mode
MODE_WARN_FRACTION = 0.2
MODE_WARN_MIN_KWH = 0.5
# How far back to look for the mode in force at the start of a day (InfluxDB)
MODE_LOOKBACK = timedelta(days=7)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Heat Pump Monitor sensors."""
    _LOGGER.info("Setting up Heat Pump Monitor integration")

    # Get configuration
    inside_temp_entity = config_entry.data[CONF_INSIDE_TEMP]
    outside_temp_entity = config_entry.data[CONF_OUTSIDE_TEMP]
    energy_in_entity = config_entry.data[CONF_POWER_IN_SENSOR]
    power_out_entity = config_entry.data[CONF_POWER_OUT_SENSOR]
    mode_entity = config_entry.data[CONF_MODE_SENSOR]
    immersion_energy_entity = config_entry.data.get(CONF_IMMERSION_POWER_SENSOR)
    backfill_days = config_entry.data.get(CONF_BACKFILL_DAYS, DEFAULT_BACKFILL_DAYS)
    force_backfill = config_entry.data.get(CONF_FORCE_BACKFILL, DEFAULT_FORCE_BACKFILL)

    # Get InfluxDB configuration
    influxdb_enabled = config_entry.data.get(CONF_INFLUXDB_ENABLED, False)
    influxdb_host = config_entry.data.get(CONF_INFLUXDB_HOST, "")
    influxdb_token = config_entry.data.get(CONF_INFLUXDB_TOKEN, "")
    influxdb_org = config_entry.data.get(CONF_INFLUXDB_ORG, "")
    influxdb_bucket = config_entry.data.get(CONF_INFLUXDB_BUCKET, "")

    _LOGGER.info(
        "Configuration: inside_temp=%s, outside_temp=%s, energy_in=%s, power_out=%s, mode=%s, immersion_energy=%s, backfill_days=%d, influxdb_enabled=%s",
        inside_temp_entity,
        outside_temp_entity,
        energy_in_entity,
        power_out_entity,
        mode_entity,
        immersion_energy_entity,
        backfill_days,
        influxdb_enabled,
    )

    # Create the data calculator (coordinator)
    calculator = HeatPumpDataCalculator(
        hass,
        config_entry.entry_id,
        inside_temp_entity,
        outside_temp_entity,
        energy_in_entity,
        power_out_entity,
        mode_entity,
        immersion_energy_entity,
        backfill_days,
        force_backfill,
        influxdb_enabled,
        influxdb_host,
        influxdb_token,
        influxdb_org,
        influxdb_bucket,
    )

    # Create all sensor entities
    sensors = [
        DailyMeanInsideTempSensor(calculator, config_entry.entry_id),
        DailyMeanOutsideTempSensor(calculator, config_entry.entry_id),
        DailyCombinedEnergyInSensor(calculator, config_entry.entry_id),
        DailyCombinedEnergyOutSensor(calculator, config_entry.entry_id),
        DailyCHEnergyInSensor(calculator, config_entry.entry_id),
        DailyCHEnergyOutSensor(calculator, config_entry.entry_id),
        DailyDHWEnergyInSensor(calculator, config_entry.entry_id),
        DailyDHWEnergyOutSensor(calculator, config_entry.entry_id),
        DailyImmersionEnergySensor(calculator, config_entry.entry_id),
        DailyCombinedSCOPSensor(calculator, config_entry.entry_id),
        DailyCHSCOPSensor(calculator, config_entry.entry_id),
        DailyDHWSCOPSensor(calculator, config_entry.entry_id),
    ]

    _LOGGER.info("Adding %d sensor entities", len(sensors))
    async_add_entities(sensors, True)

    # Stop the nightly update when the entry is unloaded or reloaded
    config_entry.async_on_unload(calculator.async_stop)

    if backfill_days <= 0:
        _LOGGER.info("No backfill requested (backfill_days=0)")
        return

    async def _run_backfill() -> None:
        _LOGGER.info("Starting backfill process for %d days", backfill_days)
        try:
            await calculator.async_backfill_data()
        except Exception as err:  # noqa: BLE001 - log and carry on; nightly update still runs
            _LOGGER.error("Backfill process failed: %s", err, exc_info=True)
            return
        _LOGGER.info("Backfill process completed")
        if force_backfill:
            # One-shot: otherwise every restart recalculates the whole range
            hass.config_entries.async_update_entry(
                config_entry, data={**config_entry.data, CONF_FORCE_BACKFILL: False}
            )
            _LOGGER.info("Force backfill finished; switched it off in the configuration")

    @callback
    def _start_backfill(_hass: HomeAssistant) -> None:
        # Run in the background once HA has started, so a long backfill never holds up startup
        config_entry.async_create_background_task(
            hass, _run_backfill(), "heat_pump_monitor_backfill"
        )

    config_entry.async_on_unload(async_at_started(hass, _start_backfill))


class HeatPumpDataCalculator:
    """Calculate and store daily heat pump statistics."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        inside_temp_entity: str,
        outside_temp_entity: str,
        energy_in_entity: str,
        power_out_entity: str,
        mode_entity: str,
        immersion_energy_entity: str | None,
        backfill_days: int,
        force_backfill: bool = False,
        influxdb_enabled: bool = False,
        influxdb_host: str = "",
        influxdb_token: str = "",
        influxdb_org: str = "",
        influxdb_bucket: str = "",
    ) -> None:
        """Initialize the data calculator."""
        self.hass = hass
        self._entry_id = entry_id
        self._inside_temp_entity = inside_temp_entity
        self._outside_temp_entity = outside_temp_entity
        self._power_in_entity = energy_in_entity
        self._power_out_entity = power_out_entity
        self._mode_entity = mode_entity
        self._immersion_power_entity = immersion_energy_entity
        self._backfill_days = backfill_days
        self._force_backfill = force_backfill

        # InfluxDB configuration
        self._influxdb_enabled = influxdb_enabled
        self._influxdb_host = influxdb_host
        self._influxdb_token = influxdb_token
        self._influxdb_org = influxdb_org
        self._influxdb_bucket = influxdb_bucket

        # Track scheduled update
        self._remove_listener = None

        # Schedule daily update at midnight + 5 minutes
        self._remove_listener = async_track_time_change(
            self.hass, self._daily_update_callback, hour=0, minute=5, second=0
        )

    def _get_statistic_id(self, sensor_type: str) -> str:
        """Get the statistic ID for a sensor type."""
        return f"{DOMAIN}:{sensor_type}_{self._entry_id}"

    def _get_entity_id_for_sensor_type(self, sensor_type: str) -> str | None:
        """Get the actual entity_id from the registry for a sensor type.

        Returns the entity_id without domain prefix (e.g., 'daily_mean_inside_temperature'),
        or None if not found.
        """
        registry = er.async_get(self.hass)
        unique_id = f"{self._entry_id}_{sensor_type}"

        # Look up the entity by unique_id
        entity_entry = registry.async_get_entity_id("sensor", DOMAIN, unique_id)

        if entity_entry:
            # Strip 'sensor.' prefix to get just the entity_id part
            return entity_entry.split('.', 1)[1] if '.' in entity_entry else entity_entry

        # Fallback: use sensor_type if not found in registry
        _LOGGER.warning(
            "Could not find entity_id in registry for sensor_type '%s', using sensor_type as fallback",
            sensor_type
        )
        return sensor_type

    def _get_power_unit_conversion_factor(self, entity_id: str) -> float:
        """Get the conversion factor to convert power to kW.

        Returns:
            1.0 if unit is kW (no conversion needed)
            0.001 if unit is W (Watts to kilowatts)
            1.0 as default if unit cannot be determined
        """
        state = self.hass.states.get(entity_id)
        if not state:
            _LOGGER.warning(
                "Could not get state for entity %s to detect unit, assuming kW",
                entity_id
            )
            return 1.0

        # Get unit of measurement from entity attributes
        unit = state.attributes.get("unit_of_measurement", "kW").upper()

        if unit == "W":
            _LOGGER.info(
                "Entity %s uses Watts (W), will convert to kW (factor: 0.001)",
                entity_id
            )
            return 0.001
        elif unit == "KW":
            _LOGGER.debug(
                "Entity %s uses kilowatts (kW), no conversion needed",
                entity_id
            )
            return 1.0
        else:
            _LOGGER.warning(
                "Entity %s has unexpected unit '%s', assuming kW (no conversion)",
                entity_id,
                unit
            )
            return 1.0

    @callback
    def async_stop(self) -> None:
        """Cancel the nightly update."""
        if self._remove_listener:
            self._remove_listener()
            self._remove_listener = None

    async def _daily_update_callback(self, now: datetime) -> None:
        """Handle daily update at midnight."""
        _LOGGER.info("Running daily heat pump statistics update")
        # Calculate for yesterday
        yesterday = now - timedelta(days=1)
        await self._calculate_daily_statistics(yesterday)

    async def async_backfill_data(self) -> None:
        """Backfill historical statistics."""
        if self._backfill_days <= 0:
            _LOGGER.info("Backfill skipped: backfill_days is 0")
            return

        _LOGGER.info(
            "Starting backfill for %d days of heat pump data", self._backfill_days
        )

        now = dt_util.now()
        end_date = now.replace(hour=0, minute=0, second=0, microsecond=0)
        start_date = end_date - timedelta(days=self._backfill_days)

        _LOGGER.info(
            "Backfill: Current time is %s (timezone: %s)", now, now.tzinfo
        )
        _LOGGER.info(
            "Backfill: Processing date range %s to %s (exclusive of end_date)",
            start_date.date(),
            end_date.date(),
        )
        _LOGGER.info(
            "Backfill: Will process dates from %s to %s inclusive",
            start_date.date(),
            (end_date - timedelta(days=1)).date(),
        )

        # Get existing statistics to avoid recalculation (unless force_backfill is enabled)
        existing_stats = set()
        if not self._force_backfill:
            _LOGGER.info("Checking for existing statistics...")
            existing_stats = await self._get_existing_statistic_dates(start_date, end_date)
            _LOGGER.info("Found %d days with existing statistics", len(existing_stats))
        else:
            _LOGGER.info("Force backfill enabled - will recalculate all statistics")

        # Process each day
        days_processed = 0
        days_skipped = 0
        days_failed = 0
        current_date = start_date
        while current_date < end_date:
            _LOGGER.debug(
                "Backfill loop: checking date %s (current_date < end_date: %s < %s = %s)",
                current_date.date(),
                current_date,
                end_date,
                current_date < end_date,
            )
            if not self._force_backfill and current_date.date() in existing_stats:
                _LOGGER.debug("Skipping %s - already has statistics", current_date.date())
                days_skipped += 1
            else:
                try:
                    _LOGGER.info("Processing backfill for %s", current_date.date())
                    await self._calculate_daily_statistics(current_date)
                    days_processed += 1
                except Exception as err:
                    _LOGGER.warning(
                        "Failed to backfill %s: %s", current_date.date(), err, exc_info=True
                    )
                    days_failed += 1

            current_date += timedelta(days=1)

        _LOGGER.info(
            "Backfill loop ended at date %s (reached end_date %s)",
            current_date.date() if current_date else "None",
            end_date.date(),
        )
        _LOGGER.info(
            "Backfill completed: %d days processed, %d days skipped (existing data), %d days failed",
            days_processed,
            days_skipped,
            days_failed,
        )

    async def _get_existing_statistic_dates(
        self, start_date: datetime, end_date: datetime
    ) -> set:
        """Get the local calendar dates for which we already have statistics."""
        # Check an energy statistic: it's written last, so a day that has it
        # is complete. Days with temperatures but no energy get retried.
        stat_id = self._get_statistic_id(SENSOR_CH_ENERGY_IN)

        existing_stats = await get_instance(self.hass).async_add_executor_job(
            statistics_during_period,
            self.hass,
            start_date,
            end_date,
            {stat_id},
            "day",
            None,
            {"mean"},
        )

        if stat_id not in existing_stats:
            return set()

        # Convert to set of dates
        existing_dates = set()
        for stat in existing_stats[stat_id]:
            stat_time = stat["start"]
            if isinstance(stat_time, (int, float)):
                stat_date = dt_util.utc_from_timestamp(stat_time)
            else:
                stat_date = stat_time
            # Daily statistics start at local midnight, which is 23:00 UTC the
            # day before during summer time, so compare local calendar dates.
            existing_dates.add(dt_util.as_local(stat_date).date())

        return existing_dates

    async def _calculate_daily_statistics(self, date: datetime) -> None:
        """Calculate and store all statistics for a specific day."""
        start = date.replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=1)

        _LOGGER.debug("Calculating statistics for %s", start.date())

        # Calculate temperature means
        inside_temp = await self._get_daily_mean(self._inside_temp_entity, start, end)
        outside_temp = await self._get_daily_mean(self._outside_temp_entity, start, end)

        if inside_temp is None:
            _LOGGER.warning("Missing inside temperature data for %s (sensor: %s)", start.date(), self._inside_temp_entity)
            return

        if outside_temp is None:
            _LOGGER.warning("Missing outside temperature data for %s (sensor: %s)", start.date(), self._outside_temp_entity)
            return

        _LOGGER.debug(
            "Temperature data for %s: inside=%.1f°C, outside=%.1f°C",
            start.date(),
            inside_temp,
            outside_temp,
        )

        # Always store temperature data since we have it
        await self._store_statistic(
            SENSOR_MEAN_INSIDE_TEMP,
            SENSOR_NAMES[SENSOR_MEAN_INSIDE_TEMP],
            UnitOfTemperature.CELSIUS,
            start,
            inside_temp,
        )
        await self._store_statistic(
            SENSOR_MEAN_OUTSIDE_TEMP,
            SENSOR_NAMES[SENSOR_MEAN_OUTSIDE_TEMP],
            UnitOfTemperature.CELSIUS,
            start,
            outside_temp,
        )

        _LOGGER.debug("Temperature statistics stored for %s", start.date())

        # Calculate immersion energy if configured (by integrating power)
        if self._immersion_power_entity:
            _LOGGER.debug("Calculating immersion energy for %s", start.date())

            # Get immersion power states - try InfluxDB first if enabled
            immersion_power_list = []
            if self._influxdb_enabled:
                # Detect unit from entity (W or kW)
                state = self.hass.states.get(self._immersion_power_entity)
                immersion_unit = state.attributes.get("unit_of_measurement", "kW") if state else "kW"

                _LOGGER.debug(
                    "Querying InfluxDB for immersion power %s (unit: %s)",
                    self._immersion_power_entity,
                    immersion_unit,
                )
                influx_immersion = await self._query_influxdb_states(
                    self._immersion_power_entity, start, end, immersion_unit
                )

                if influx_immersion:
                    # Create simple state objects
                    class SimpleState:
                        """Simple state object to hold InfluxDB data."""
                        def __init__(self, timestamp: datetime, value: str):
                            self.last_changed = timestamp
                            self.state = value

                    immersion_power_list = [SimpleState(ts, val) for ts, val in influx_immersion]
                    _LOGGER.info(
                        "Retrieved %d immersion power states from InfluxDB",
                        len(immersion_power_list),
                    )

            # If no InfluxDB data for immersion, fall back to recorder
            if not immersion_power_list:
                _LOGGER.debug(
                    "No InfluxDB data for immersion power, trying HA recorder...",
                )
                immersion_states = await get_instance(self.hass).async_add_executor_job(
                    history.state_changes_during_period,
                    self.hass,
                    start,
                    end,
                    self._immersion_power_entity,
                )

                if self._immersion_power_entity in immersion_states and immersion_states[self._immersion_power_entity]:
                    immersion_power_list = immersion_states[self._immersion_power_entity]
                    _LOGGER.info(
                        "Retrieved %d immersion power states from HA recorder",
                        len(immersion_power_list),
                    )

            # Integrate immersion power to get energy
            if immersion_power_list:
                immersion_energy = 0.0
                # Get unit conversion factor for immersion power
                immersion_power_factor = self._get_power_unit_conversion_factor(self._immersion_power_entity)

                for i in range(len(immersion_power_list)):
                    try:
                        power_raw = float(immersion_power_list[i].state)
                        if power_raw < 0:
                            power_raw = 0.0

                        # Convert to kW if needed
                        power_kw = power_raw * immersion_power_factor

                        time_start = immersion_power_list[i].last_changed
                        time_end = (
                            immersion_power_list[i + 1].last_changed
                            if i < len(immersion_power_list) - 1
                            else end
                        )
                        duration_hours = (time_end - time_start).total_seconds() / 3600.0

                        energy_kwh = power_kw * duration_hours
                        immersion_energy += energy_kwh

                    except (ValueError, TypeError, AttributeError) as err:
                        _LOGGER.debug("Skipping invalid immersion power state at index %d: %s", i, err)
                        continue

                if immersion_energy > 0:
                    _LOGGER.debug(
                        "Immersion energy for %s: %.2f kWh",
                        start.date(),
                        immersion_energy,
                    )
                    await self._store_statistic(
                        SENSOR_IMMERSION_ENERGY,
                        SENSOR_NAMES[SENSOR_IMMERSION_ENERGY],
                        UnitOfEnergy.KILO_WATT_HOUR,
                        start,
                        immersion_energy,
                    )
                else:
                    _LOGGER.debug(
                        "No immersion energy accumulated for %s (all zero/negative readings)",
                        start.date(),
                    )
            else:
                _LOGGER.debug(
                    "No immersion power data for %s (sensor: %s)",
                    start.date(),
                    self._immersion_power_entity,
                )

        # Calculate energy metrics with mode splitting
        _LOGGER.debug("Calculating energy metrics for %s", start.date())
        energy_metrics = await self._calculate_energy_with_mode_split(start, end)

        if energy_metrics is None:
            _LOGGER.warning(
                "Failed to calculate energy metrics for %s - temperature data stored, but energy/SCOP data unavailable",
                start.date(),
            )
            return

        _LOGGER.debug(
            "Energy metrics for %s: combined_in=%.2f, combined_out=%.2f, ch_in=%.2f, ch_out=%.2f, dhw_in=%.2f, dhw_out=%.2f",
            start.date(),
            energy_metrics["combined_in"],
            energy_metrics["combined_out"],
            energy_metrics["ch_in"],
            energy_metrics["ch_out"],
            energy_metrics["dhw_in"],
            energy_metrics["dhw_out"],
        )

        # Calculate SCOP values
        scop_combined = (
            energy_metrics["combined_out"] / energy_metrics["combined_in"]
            if energy_metrics["combined_in"] > 0
            else 0.0
        )
        scop_ch = (
            energy_metrics["ch_out"] / energy_metrics["ch_in"]
            if energy_metrics["ch_in"] > 0
            else 0.0
        )
        scop_dhw = (
            energy_metrics["dhw_out"] / energy_metrics["dhw_in"]
            if energy_metrics["dhw_in"] > 0
            else 0.0
        )

        # Store energy statistics
        await self._store_statistic(
            SENSOR_COMBINED_ENERGY_IN,
            SENSOR_NAMES[SENSOR_COMBINED_ENERGY_IN],
            UnitOfEnergy.KILO_WATT_HOUR,
            start,
            energy_metrics["combined_in"],
        )
        await self._store_statistic(
            SENSOR_COMBINED_ENERGY_OUT,
            SENSOR_NAMES[SENSOR_COMBINED_ENERGY_OUT],
            UnitOfEnergy.KILO_WATT_HOUR,
            start,
            energy_metrics["combined_out"],
        )
        await self._store_statistic(
            SENSOR_CH_ENERGY_IN,
            SENSOR_NAMES[SENSOR_CH_ENERGY_IN],
            UnitOfEnergy.KILO_WATT_HOUR,
            start,
            energy_metrics["ch_in"],
        )
        await self._store_statistic(
            SENSOR_CH_ENERGY_OUT,
            SENSOR_NAMES[SENSOR_CH_ENERGY_OUT],
            UnitOfEnergy.KILO_WATT_HOUR,
            start,
            energy_metrics["ch_out"],
        )
        await self._store_statistic(
            SENSOR_DHW_ENERGY_IN,
            SENSOR_NAMES[SENSOR_DHW_ENERGY_IN],
            UnitOfEnergy.KILO_WATT_HOUR,
            start,
            energy_metrics["dhw_in"],
        )
        await self._store_statistic(
            SENSOR_DHW_ENERGY_OUT,
            SENSOR_NAMES[SENSOR_DHW_ENERGY_OUT],
            UnitOfEnergy.KILO_WATT_HOUR,
            start,
            energy_metrics["dhw_out"],
        )
        await self._store_statistic(
            SENSOR_COMBINED_SCOP,
            SENSOR_NAMES[SENSOR_COMBINED_SCOP],
            None,
            start,
            scop_combined,
        )
        await self._store_statistic(
            SENSOR_CH_SCOP, SENSOR_NAMES[SENSOR_CH_SCOP], None, start, scop_ch
        )
        await self._store_statistic(
            SENSOR_DHW_SCOP, SENSOR_NAMES[SENSOR_DHW_SCOP], None, start, scop_dhw
        )

        _LOGGER.debug(
            "Stored all statistics for %s: Combined IN=%.2f OUT=%.2f SCOP=%.2f, CH IN=%.2f OUT=%.2f SCOP=%.2f, DHW IN=%.2f OUT=%.2f SCOP=%.2f",
            start.date(),
            energy_metrics["combined_in"],
            energy_metrics["combined_out"],
            scop_combined,
            energy_metrics["ch_in"],
            energy_metrics["ch_out"],
            scop_ch,
            energy_metrics["dhw_in"],
            energy_metrics["dhw_out"],
            scop_dhw,
        )

    async def _calculate_energy_with_mode_split(
        self, start: datetime, end: datetime
    ) -> dict[str, float] | None:
        """Calculate energy consumption/production with CH/DHW mode splitting."""
        _LOGGER.debug(
            "Calculating energy with mode split for %s to %s", start, end
        )

        # Get power IN states - try InfluxDB first if enabled
        power_in_list = []
        if self._influxdb_enabled:
            # Detect unit from entity (W or kW)
            state = self.hass.states.get(self._power_in_entity)
            power_in_unit = state.attributes.get("unit_of_measurement", "kW") if state else "kW"

            _LOGGER.debug(
                "Querying InfluxDB for power_in %s (unit: %s)",
                self._power_in_entity,
                power_in_unit,
            )
            influx_power_in = await self._query_influxdb_states(
                self._power_in_entity, start, end, power_in_unit
            )

            if influx_power_in:
                # Create simple state objects
                class SimpleState:
                    """Simple state object to hold InfluxDB data."""
                    def __init__(self, timestamp: datetime, value: str):
                        self.last_changed = timestamp
                        self.state = value

                power_in_list = [SimpleState(ts, val) for ts, val in influx_power_in]
                _LOGGER.info(
                    "Retrieved %d power_in states from InfluxDB",
                    len(power_in_list),
                )

        # If no InfluxDB data for power_in, fall back to recorder
        if not power_in_list:
            _LOGGER.debug(
                "No InfluxDB data for power_in, trying HA recorder...",
            )
            power_in_states = await get_instance(self.hass).async_add_executor_job(
                history.state_changes_during_period,
                self.hass,
                start,
                end,
                self._power_in_entity,
            )

            if self._power_in_entity in power_in_states and power_in_states[self._power_in_entity]:
                power_in_list = power_in_states[self._power_in_entity]
                _LOGGER.info(
                    "Retrieved %d power_in states from HA recorder",
                    len(power_in_list),
                )

        if not power_in_list:
            _LOGGER.warning(
                "No power_in states for %s (sensor: %s) - tried InfluxDB and recorder",
                start.date(),
                self._power_in_entity,
            )
            return None

        # Get power OUT states - try InfluxDB first if enabled
        power_list = []
        if self._influxdb_enabled:
            # Detect unit from entity (W or kW)
            state = self.hass.states.get(self._power_out_entity)
            power_out_unit = state.attributes.get("unit_of_measurement", "kW") if state else "kW"

            _LOGGER.debug(
                "Querying InfluxDB for power_out %s (unit: %s)",
                self._power_out_entity,
                power_out_unit,
            )
            influx_power = await self._query_influxdb_states(
                self._power_out_entity, start, end, power_out_unit
            )

            if influx_power:
                # Create simple state objects
                class SimpleState:
                    """Simple state object to hold InfluxDB data."""
                    def __init__(self, timestamp: datetime, value: str):
                        self.last_changed = timestamp
                        self.state = value

                power_list = [SimpleState(ts, val) for ts, val in influx_power]
                _LOGGER.info(
                    "Retrieved %d power states from InfluxDB",
                    len(power_list),
                )

        # If no InfluxDB data for power, fall back to recorder
        if not power_list:
            _LOGGER.debug(
                "No InfluxDB data for power_out, trying HA recorder...",
            )
            power_states = await get_instance(self.hass).async_add_executor_job(
                history.state_changes_during_period,
                self.hass,
                start,
                end,
                self._power_out_entity,
            )

            if self._power_out_entity in power_states and power_states[self._power_out_entity]:
                power_list = power_states[self._power_out_entity]
                _LOGGER.info(
                    "Retrieved %d power states from HA recorder",
                    len(power_list),
                )

        # Get mode states - try InfluxDB first if enabled
        mode_list = []
        if self._influxdb_enabled:
            _LOGGER.debug(
                "Querying InfluxDB for mode %s",
                self._mode_entity,
            )
            # Mode sensor has no unit of measurement and no domain/source tags
            # Uses "state" field instead of "value" field
            influx_mode = await self._query_influxdb_states(
                self._mode_entity, start, end, unit_of_measurement=None,
                include_domain_filter=False, field_name="state"
            )

            # The mode sensor only changes a few times a day, so the range
            # query alone misses the mode in force at midnight. Look up the
            # last value before the day starts and treat it as the mode at start.
            influx_prior_mode = await self._query_influxdb_states(
                self._mode_entity, start - MODE_LOOKBACK, start, unit_of_measurement=None,
                include_domain_filter=False, field_name="state"
            )

            if influx_mode or influx_prior_mode:
                # Create simple state objects
                class SimpleState:
                    """Simple state object to hold InfluxDB data."""
                    def __init__(self, timestamp: datetime, value: str):
                        self.last_changed = timestamp
                        self.state = value

                mode_list = [SimpleState(ts, val) for ts, val in (influx_mode or [])]
                if influx_prior_mode:
                    mode_list.insert(0, SimpleState(start, influx_prior_mode[-1][1]))
                _LOGGER.info(
                    "Retrieved %d mode states from InfluxDB",
                    len(mode_list),
                )

        # If no InfluxDB data for mode, fall back to recorder
        if not mode_list:
            _LOGGER.debug(
                "No InfluxDB data for mode, trying HA recorder...",
            )
            mode_states = await get_instance(self.hass).async_add_executor_job(
                history.state_changes_during_period,
                self.hass,
                start,
                end,
                self._mode_entity,
            )

            if self._mode_entity in mode_states and mode_states[self._mode_entity]:
                mode_list = mode_states[self._mode_entity]
                _LOGGER.info(
                    "Retrieved %d mode states from HA recorder",
                    len(mode_list),
                )

        if not power_list:
            _LOGGER.warning(
                "No power_out states for %s (sensor: %s) - tried recorder and InfluxDB",
                start.date(),
                self._power_out_entity,
            )
            return None

        if not mode_list:
            _LOGGER.warning(
                "No mode states for %s (sensor: %s) - tried recorder and InfluxDB",
                start.date(),
                self._mode_entity,
            )
            return None

        _LOGGER.debug(
            "Retrieved %d power_in states, %d power_out states and %d mode states for %s",
            len(power_in_list),
            len(power_list),
            len(mode_list),
            start.date(),
        )

        # Integrate power IN and OUT by mode, defaulting to CH when mode is unknown
        ch_energy_in = 0.0
        dhw_energy_in = 0.0
        ch_energy_out = 0.0
        dhw_energy_out = 0.0

        # Statistics for mode data quality
        readings_with_valid_mode = 0
        readings_defaulted_to_ch = 0
        energy_in_defaulted_to_ch = 0.0

        # Get unit conversion factors
        power_in_factor = self._get_power_unit_conversion_factor(self._power_in_entity)
        power_out_factor = self._get_power_unit_conversion_factor(self._power_out_entity)

        # Integrate power IN
        for i in range(len(power_in_list)):
            try:
                power_in_raw = float(power_in_list[i].state)
                if power_in_raw < 0:
                    power_in_raw = 0.0

                # Convert to kW if needed
                power_in_kw = power_in_raw * power_in_factor

                time_start = power_in_list[i].last_changed
                time_end = (
                    power_in_list[i + 1].last_changed
                    if i < len(power_in_list) - 1
                    else end
                )
                duration_hours = (time_end - time_start).total_seconds() / 3600.0

                # Determine mode at this time
                mode = self._get_mode_at_time(mode_list, time_start)

                # Calculate energy for this interval
                energy_in_kwh = power_in_kw * duration_hours

                # If mode is not valid, assume CH (Central Heating)
                if mode in (MODE_CH, MODE_DHW):
                    readings_with_valid_mode += 1
                else:
                    # Default to CH when mode is unknown
                    mode = MODE_CH
                    readings_defaulted_to_ch += 1
                    energy_in_defaulted_to_ch += energy_in_kwh

                # Add energy to the appropriate category
                if mode == MODE_CH:
                    ch_energy_in += energy_in_kwh
                elif mode == MODE_DHW:
                    dhw_energy_in += energy_in_kwh

            except (ValueError, TypeError, AttributeError) as err:
                _LOGGER.debug("Skipping invalid power_in state at index %d: %s", i, err)
                continue

        # Integrate power OUT
        for i in range(len(power_list)):
            try:
                power_out_raw = float(power_list[i].state)
                if power_out_raw < 0:
                    power_out_raw = 0.0

                # Convert to kW if needed
                power_out_kw = power_out_raw * power_out_factor

                time_start = power_list[i].last_changed
                time_end = (
                    power_list[i + 1].last_changed
                    if i < len(power_list) - 1
                    else end
                )
                duration_hours = (time_end - time_start).total_seconds() / 3600.0

                # Determine mode at this time
                mode = self._get_mode_at_time(mode_list, time_start)

                # Calculate energy for this interval
                energy_out_kwh = power_out_kw * duration_hours

                # If mode is not valid, assume CH (Central Heating)
                if mode not in (MODE_CH, MODE_DHW):
                    mode = MODE_CH

                # Add energy to the appropriate category
                if mode == MODE_CH:
                    ch_energy_out += energy_out_kwh
                elif mode == MODE_DHW:
                    dhw_energy_out += energy_out_kwh

            except (ValueError, TypeError, AttributeError) as err:
                _LOGGER.debug("Skipping invalid power_out state at index %d: %s", i, err)
                continue

        combined_energy_in = ch_energy_in + dhw_energy_in
        combined_energy_out = ch_energy_out + dhw_energy_out

        # Log mode data quality statistics
        total_power_in_readings = len(power_in_list)
        _LOGGER.info(
            "Mode data quality for %s: %d power_in readings, %d with valid mode (%.1f%%), "
            "%d defaulted to CH (%.1f%%), %.2f of %.2f kWh in defaulted to CH",
            start.date(),
            total_power_in_readings,
            readings_with_valid_mode,
            100.0 * readings_with_valid_mode / total_power_in_readings if total_power_in_readings > 0 else 0,
            readings_defaulted_to_ch,
            100.0 * readings_defaulted_to_ch / total_power_in_readings if total_power_in_readings > 0 else 0,
            energy_in_defaulted_to_ch,
            combined_energy_in,
        )

        # Warn only when a meaningful share of the day's energy had no mode.
        # Unknown mode while the heat pump is idle (near-zero power) doesn't
        # affect the CH/DHW split, so counting readings gave false alarms.
        if (
            energy_in_defaulted_to_ch >= MODE_WARN_MIN_KWH
            and energy_in_defaulted_to_ch / combined_energy_in > MODE_WARN_FRACTION
        ):
            _LOGGER.warning(
                "%.0f%% of electricity in (%.2f of %.2f kWh) on %s had no valid mode and was "
                "counted as CH. Check your mode sensor (%s) - it should report 'CH' or 'DHW'.",
                100.0 * energy_in_defaulted_to_ch / combined_energy_in,
                energy_in_defaulted_to_ch,
                combined_energy_in,
                start.date(),
                self._mode_entity,
            )

        return {
            "combined_in": combined_energy_in,
            "combined_out": combined_energy_out,
            "ch_in": ch_energy_in,
            "ch_out": ch_energy_out,
            "dhw_in": dhw_energy_in,
            "dhw_out": dhw_energy_out,
        }

    def _get_mode_at_time(self, mode_states: list, target_time: datetime) -> str | None:
        """Get the mode (CH/DHW) at a specific time."""
        # Find the most recent mode state before or at target_time
        current_mode = None
        for state in mode_states:
            if state.last_changed <= target_time:
                current_mode = state.state
            else:
                break

        return self._normalize_mode(current_mode)

    def _normalize_mode(self, mode: str | None) -> str | None:
        """Normalize mode value, treating invalid values as None."""
        if mode is None:
            return None

        # Convert to uppercase for comparison
        mode_upper = str(mode).upper()

        # Check if it's a standard mode value
        if mode_upper == MODE_CH:
            return MODE_CH
        elif mode_upper == MODE_DHW:
            return MODE_DHW

        # Treat various invalid states as None
        invalid_states = ['NONE', 'UNKNOWN', 'UNAVAILABLE', 'NULL', 'N/A']
        if mode_upper in invalid_states:
            return None

        # Handle ESPAltherma and other detailed mode strings
        # DHW mode indicators (DHW is active)
        if 'DHW' in mode_upper:
            # Check if DHW is explicitly OFF
            if any(indicator in mode_upper for indicator in ['DHW_OFF', 'DHW=OFF', 'DHW:OFF']):
                # DHW is off, so this is CH mode
                return MODE_CH
            else:
                # DHW is mentioned without being off, assume DHW mode
                return MODE_DHW

        # CH mode indicators (space/central heating)
        if any(indicator in mode_upper for indicator in ['SPACE', 'HEATING', 'CH']):
            return MODE_CH

        # If we can't determine the mode, return None (will default to CH in caller)
        return None

    async def _get_daily_mean(
        self, entity_id: str, start: datetime, end: datetime
    ) -> float | None:
        """Calculate mean value for a day."""
        _LOGGER.debug(
            "Calculating daily mean for %s from %s to %s", entity_id, start, end
        )

        valid_values = []

        # Try InfluxDB first if enabled (for maximum historical depth)
        if self._influxdb_enabled:
            _LOGGER.debug(
                "Querying InfluxDB for %s between %s and %s",
                entity_id,
                start,
                end,
            )
            # Temperature sensors use °C as unit
            influx_states = await self._query_influxdb_states(entity_id, start, end, "°C")

            if influx_states:
                for timestamp, value_str in influx_states:
                    try:
                        value = float(value_str)
                        valid_values.append(value)
                    except (ValueError, TypeError):
                        continue

                if valid_values:
                    _LOGGER.info(
                        "Retrieved %d values for %s from InfluxDB",
                        len(valid_values),
                        entity_id,
                    )

        # If no InfluxDB data, fall back to Home Assistant recorder
        if not valid_values:
            _LOGGER.debug(
                "No InfluxDB data for %s, trying HA recorder...",
                entity_id,
            )
            states = await get_instance(self.hass).async_add_executor_job(
                history.state_changes_during_period,
                self.hass,
                start,
                end,
                entity_id,
            )

            if entity_id in states and states[entity_id]:
                for state in states[entity_id]:
                    try:
                        value = float(state.state)
                        valid_values.append(value)
                    except (ValueError, TypeError):
                        continue

                if valid_values:
                    _LOGGER.info(
                        "Retrieved %d values for %s from HA recorder",
                        len(valid_values),
                        entity_id,
                    )

        if not valid_values:
            _LOGGER.warning(
                "No valid numeric values found for %s between %s and %s (tried recorder and InfluxDB)",
                entity_id,
                start,
                end,
            )
            return None

        mean = sum(valid_values) / len(valid_values)
        _LOGGER.debug(
            "Calculated mean for %s: %.2f (from %d values)",
            entity_id,
            mean,
            len(valid_values),
        )
        return mean

    async def _export_to_influxdb(
        self,
        sensor_type: str,
        timestamp: datetime,
        value: float,
        unit: str | None = None,
        friendly_name: str | None = None,
    ) -> None:
        """Export a data point to InfluxDB v2 using Home Assistant's schema."""
        if not self._influxdb_enabled:
            return

        if not self._influxdb_host or not self._influxdb_token or not self._influxdb_org or not self._influxdb_bucket:
            _LOGGER.warning(
                "InfluxDB export is enabled but configuration is incomplete. "
                "Please provide host, token, org, and bucket."
            )
            return

        try:
            # Build Home Assistant-compatible InfluxDB line protocol
            # Format: <unit>,domain=sensor,entity_id=<id>,friendly_name=<name> value=<value> <timestamp>

            # Measurement = unit of measurement, or use "ratio" for dimensionless (SCOP)
            # InfluxDB requires a non-empty measurement name
            measurement = unit if unit else "ratio"

            # Get actual entity_id from registry (without domain prefix)
            # This ensures we use the same entity_id that HA assigned to the sensor
            entity_id = self._get_entity_id_for_sensor_type(sensor_type)

            # Friendly name from SENSOR_NAMES if not provided
            if friendly_name is None:
                friendly_name = SENSOR_NAMES.get(sensor_type, sensor_type)

            # Convert timestamp to UTC midnight for the date to avoid timezone issues
            utc_date = timestamp.astimezone(dt_util.UTC).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            timestamp_ns = int(utc_date.timestamp() * 1_000_000_000)

            # Build tags (escape special characters in friendly_name)
            friendly_name_escaped = friendly_name.replace('"', '\\"').replace(',', '\\,').replace('=', '\\=').replace(' ', '\\ ')
            tags = f'domain=sensor,entity_id={entity_id},friendly_name={friendly_name_escaped},source=HomeAssistant'

            # Format in Home Assistant's InfluxDB line protocol
            # Use empty string measurement for dimensionless values (SCOP sensors)
            line = f'{measurement},{tags} value={value} {timestamp_ns}'

            _LOGGER.debug(
                "InfluxDB line protocol: %s (bucket=%s, org=%s)",
                line,
                self._influxdb_bucket,
                self._influxdb_org,
            )

            # Prepare the request
            url = f"{self._influxdb_host.rstrip('/')}/api/v2/write"
            params = {
                "org": self._influxdb_org,
                "bucket": self._influxdb_bucket,
                "precision": "ns",
            }
            headers = {
                "Authorization": f"Bearer {self._influxdb_token}",
                "Content-Type": "text/plain; charset=utf-8",
            }

            # Make the HTTP request
            timeout = aiohttp.ClientTimeout(total=10)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(
                    url, params=params, headers=headers, data=line
                ) as response:
                    if response.status == 204:
                        _LOGGER.debug(
                            "Successfully exported %s (entity_id=%s) value=%.2f to InfluxDB at %s (UTC)",
                            friendly_name,
                            entity_id,
                            value,
                            utc_date,
                        )
                    else:
                        error_text = await response.text()
                        _LOGGER.error(
                            "Failed to export to InfluxDB (HTTP %d): %s",
                            response.status,
                            error_text,
                        )

        except aiohttp.ClientError as err:
            _LOGGER.error("Network error exporting to InfluxDB: %s", err)
        except Exception as err:  # pylint: disable=broad-except
            _LOGGER.error("Unexpected error exporting to InfluxDB: %s", err)

    async def _query_influxdb_states(
        self, entity_id: str, start: datetime, end: datetime, unit_of_measurement: str | None = None,
        include_domain_filter: bool = True, field_name: str = "value"
    ) -> list[tuple[datetime, str]] | None:
        """Query InfluxDB for historical states of an entity.

        Args:
            entity_id: The entity ID to query (e.g., "sensor.downstairs_hall_sensor_temperature")
            start: Start datetime for the query range
            end: End datetime for the query range
            unit_of_measurement: The unit of measurement to filter by (e.g., "°C", "kW", "kWh").
                               If None, no _measurement filter is applied.
            include_domain_filter: Whether to include domain and source filters. Set to False
                                 for sensors that don't have these tags (e.g., mode sensors).
            field_name: The field name to filter by (default: "value" for numeric sensors,
                       "state" for text/state sensors).

        Returns a list of (timestamp, state_value) tuples, or None if query fails.
        """
        if not self._influxdb_enabled or not self._influxdb_host or not self._influxdb_token:
            return None

        try:
            # Strip domain prefix from entity_id (e.g., "sensor.xxx" -> "xxx")
            # When writing to InfluxDB, we store entity_id without the domain prefix
            entity_id_without_domain = entity_id.split('.', 1)[1] if '.' in entity_id else entity_id

            # Build Flux query to get historical states for this entity
            # Home Assistant's InfluxDB integration stores data with:
            # - _measurement: unit of measurement (e.g., "°C", "kW", "kWh")
            # - domain: always "sensor" for our entities
            # - entity_id: the entity ID without domain prefix
            # - source: "HomeAssistant" for data written by HA
            # - _field: always "value" for the actual state value

            # Convert timestamps to RFC3339 format (InfluxDB Flux requirement)
            # Format: 2025-10-05T00:00:00Z (UTC with Z suffix)
            start_utc = start.astimezone(dt_util.UTC)
            end_utc = end.astimezone(dt_util.UTC)
            start_rfc3339 = start_utc.strftime('%Y-%m-%dT%H:%M:%SZ')
            end_rfc3339 = end_utc.strftime('%Y-%m-%dT%H:%M:%SZ')

            flux_query = f'''
from(bucket: "{self._influxdb_bucket}")
  |> range(start: {start_rfc3339}, stop: {end_rfc3339})'''

            # Add domain filter if requested (some sensors don't have this tag)
            if include_domain_filter:
                flux_query += '''
  |> filter(fn: (r) => r["domain"] == "sensor")'''

            # Add _measurement filter if unit is provided
            if unit_of_measurement:
                flux_query += f'''
  |> filter(fn: (r) => r["_measurement"] == "{unit_of_measurement}")'''

            flux_query += f'''
  |> filter(fn: (r) => r["entity_id"] == "{entity_id_without_domain}")'''

            # Add source filter if domain filter is included
            if include_domain_filter:
                flux_query += '''
  |> filter(fn: (r) => r["source"] == "HomeAssistant")'''

            flux_query += f'''
  |> filter(fn: (r) => r["_field"] == "{field_name}")
  |> sort(columns: ["_time"])
'''

            _LOGGER.debug(
                "Querying InfluxDB for %s from %s to %s",
                entity_id,
                start,
                end,
            )
            _LOGGER.debug(
                "Flux query:\n%s",
                flux_query,
            )

            # Make the query request
            url = f"{self._influxdb_host.rstrip('/')}/api/v2/query"
            params = {"org": self._influxdb_org}
            headers = {
                "Authorization": f"Bearer {self._influxdb_token}",
                "Content-Type": "application/vnd.flux",
                "Accept": "application/csv",
            }

            timeout = aiohttp.ClientTimeout(total=30)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(
                    url, params=params, headers=headers, data=flux_query
                ) as response:
                    if response.status != 200:
                        error_text = await response.text()
                        _LOGGER.warning(
                            "Failed to query InfluxDB for %s (HTTP %d): %s",
                            entity_id,
                            response.status,
                            error_text,
                        )
                        return None

                    # Parse CSV response
                    csv_text = await response.text()
                    _LOGGER.debug(
                        "InfluxDB CSV response for %s (first 1000 chars):\n%s",
                        entity_id,
                        csv_text[:1000],
                    )
                    states = []

                    # No points in the range: an empty response, not an error
                    if not csv_text.strip():
                        return []

                    # Parse the CSV header to find column indices
                    lines = csv_text.strip().split('\n')
                    header_idx = None
                    time_idx = None
                    value_idx = None

                    # Find the header row (starts with comma, contains column names)
                    for i, line in enumerate(lines):
                        if line.startswith(',result,'):
                            # This is the header row
                            header_idx = i
                            header_parts = line.split(',')
                            # Find _time and _value column indices
                            for j, col in enumerate(header_parts):
                                if col == '_time':
                                    time_idx = j
                                elif col == '_value':
                                    value_idx = j
                            break

                    if time_idx is None or value_idx is None:
                        _LOGGER.warning(
                            "Could not find _time or _value columns in InfluxDB response for %s",
                            entity_id,
                        )
                        return None

                    # Parse data rows (skip annotation rows starting with #)
                    for i, line in enumerate(lines):
                        if i <= header_idx:
                            continue  # Skip header and rows before it
                        if line.startswith('#'):
                            continue  # Skip annotation rows
                        if not line.strip():
                            continue  # Skip empty lines

                        parts = line.split(',')
                        if len(parts) <= max(time_idx, value_idx):
                            continue

                        try:
                            timestamp_str = parts[time_idx]
                            value_str = parts[value_idx]

                            # Parse RFC3339 timestamp
                            timestamp = datetime.fromisoformat(
                                timestamp_str.replace('Z', '+00:00')
                            )
                            states.append((timestamp, value_str))
                        except (ValueError, IndexError) as err:
                            _LOGGER.debug("Failed to parse InfluxDB row: %s (%s)", line, err)
                            continue

                    _LOGGER.debug(
                        "Retrieved %d states for %s from InfluxDB",
                        len(states),
                        entity_id,
                    )
                    return states if states else None

        except aiohttp.ClientError as err:
            _LOGGER.warning("Network error querying InfluxDB for %s: %s", entity_id, err)
            return None
        except Exception as err:  # pylint: disable=broad-except
            _LOGGER.warning("Unexpected error querying InfluxDB for %s: %s", entity_id, err)
            return None

    async def _store_statistic(
        self,
        sensor_type: str,
        name: str,
        unit: str | None,
        start: datetime,
        value: float,
    ) -> None:
        """Store a statistic value to both Home Assistant and InfluxDB."""
        statistic_id = self._get_statistic_id(sensor_type)

        _LOGGER.debug(
            "Storing statistic: sensor_type=%s, start=%s (%s), value=%.3f",
            sensor_type,
            start,
            start.date(),
            value,
        )

        metadata = {
            "source": DOMAIN,
            "statistic_id": statistic_id,
            "name": name,
            "unit_of_measurement": unit,
            "has_mean": True,
            "has_sum": False,
        }

        statistics = [
            {
                "start": start,
                "mean": value,
                "state": value,
            }
        ]

        # Store to Home Assistant's statistics database
        async_add_external_statistics(self.hass, metadata, statistics)

        # Export to InfluxDB (will overwrite if timestamp already exists)
        await self._export_to_influxdb(sensor_type, start, value, unit, name)


# Base sensor class
class HeatPumpDailySensor(SensorEntity):
    """Base class for heat pump daily sensors."""

    _attr_has_entity_name = True

    def __init__(
        self,
        calculator: HeatPumpDataCalculator,
        entry_id: str,
        sensor_type: str,
        name: str,
        device_class: SensorDeviceClass | None,
        unit: str | None,
        state_class: SensorStateClass,
    ) -> None:
        """Initialize the sensor."""
        self._calculator = calculator
        self._entry_id = entry_id
        self._sensor_type = sensor_type
        self._attr_name = name
        self._attr_device_class = device_class
        self._attr_native_unit_of_measurement = unit
        self._attr_state_class = state_class
        self._attr_unique_id = f"{entry_id}_{sensor_type}"
        self._attr_native_value = None

    @property
    def statistic_id(self) -> str:
        """Return the statistic ID."""
        return self._calculator._get_statistic_id(self._sensor_type)

    async def async_update(self) -> None:
        """Update sensor value from statistics."""
        # Get the most recent statistic
        end = dt_util.now()
        start = end - timedelta(days=7)  # Look back 7 days

        stats = await get_instance(self.hass).async_add_executor_job(
            statistics_during_period,
            self.hass,
            start,
            end,
            {self.statistic_id},
            "day",
            None,
            {"mean"},
        )

        if self.statistic_id in stats and stats[self.statistic_id]:
            # Get the most recent value
            latest = stats[self.statistic_id][-1]
            self._attr_native_value = latest.get("mean")


# Concrete sensor classes
class DailyMeanInsideTempSensor(HeatPumpDailySensor):
    """Daily mean inside temperature sensor."""

    def __init__(self, calculator: HeatPumpDataCalculator, entry_id: str) -> None:
        """Initialize the sensor."""
        super().__init__(
            calculator,
            entry_id,
            SENSOR_MEAN_INSIDE_TEMP,
            SENSOR_NAMES[SENSOR_MEAN_INSIDE_TEMP],
            SensorDeviceClass.TEMPERATURE,
            UnitOfTemperature.CELSIUS,
            SensorStateClass.MEASUREMENT,
        )


class DailyMeanOutsideTempSensor(HeatPumpDailySensor):
    """Daily mean outside temperature sensor."""

    def __init__(self, calculator: HeatPumpDataCalculator, entry_id: str) -> None:
        """Initialize the sensor."""
        super().__init__(
            calculator,
            entry_id,
            SENSOR_MEAN_OUTSIDE_TEMP,
            SENSOR_NAMES[SENSOR_MEAN_OUTSIDE_TEMP],
            SensorDeviceClass.TEMPERATURE,
            UnitOfTemperature.CELSIUS,
            SensorStateClass.MEASUREMENT,
        )


class DailyCombinedEnergyInSensor(HeatPumpDailySensor):
    """Daily combined energy in sensor."""

    def __init__(self, calculator: HeatPumpDataCalculator, entry_id: str) -> None:
        """Initialize the sensor."""
        super().__init__(
            calculator,
            entry_id,
            SENSOR_COMBINED_ENERGY_IN,
            SENSOR_NAMES[SENSOR_COMBINED_ENERGY_IN],
            SensorDeviceClass.ENERGY,
            UnitOfEnergy.KILO_WATT_HOUR,
            SensorStateClass.TOTAL_INCREASING,
        )


class DailyCombinedEnergyOutSensor(HeatPumpDailySensor):
    """Daily combined energy out sensor."""

    def __init__(self, calculator: HeatPumpDataCalculator, entry_id: str) -> None:
        """Initialize the sensor."""
        super().__init__(
            calculator,
            entry_id,
            SENSOR_COMBINED_ENERGY_OUT,
            SENSOR_NAMES[SENSOR_COMBINED_ENERGY_OUT],
            SensorDeviceClass.ENERGY,
            UnitOfEnergy.KILO_WATT_HOUR,
            SensorStateClass.TOTAL_INCREASING,
        )


class DailyCHEnergyInSensor(HeatPumpDailySensor):
    """Daily CH energy in sensor."""

    def __init__(self, calculator: HeatPumpDataCalculator, entry_id: str) -> None:
        """Initialize the sensor."""
        super().__init__(
            calculator,
            entry_id,
            SENSOR_CH_ENERGY_IN,
            SENSOR_NAMES[SENSOR_CH_ENERGY_IN],
            SensorDeviceClass.ENERGY,
            UnitOfEnergy.KILO_WATT_HOUR,
            SensorStateClass.TOTAL_INCREASING,
        )


class DailyCHEnergyOutSensor(HeatPumpDailySensor):
    """Daily CH energy out sensor."""

    def __init__(self, calculator: HeatPumpDataCalculator, entry_id: str) -> None:
        """Initialize the sensor."""
        super().__init__(
            calculator,
            entry_id,
            SENSOR_CH_ENERGY_OUT,
            SENSOR_NAMES[SENSOR_CH_ENERGY_OUT],
            SensorDeviceClass.ENERGY,
            UnitOfEnergy.KILO_WATT_HOUR,
            SensorStateClass.TOTAL_INCREASING,
        )


class DailyDHWEnergyInSensor(HeatPumpDailySensor):
    """Daily DHW energy in sensor."""

    def __init__(self, calculator: HeatPumpDataCalculator, entry_id: str) -> None:
        """Initialize the sensor."""
        super().__init__(
            calculator,
            entry_id,
            SENSOR_DHW_ENERGY_IN,
            SENSOR_NAMES[SENSOR_DHW_ENERGY_IN],
            SensorDeviceClass.ENERGY,
            UnitOfEnergy.KILO_WATT_HOUR,
            SensorStateClass.TOTAL_INCREASING,
        )


class DailyDHWEnergyOutSensor(HeatPumpDailySensor):
    """Daily DHW energy out sensor."""

    def __init__(self, calculator: HeatPumpDataCalculator, entry_id: str) -> None:
        """Initialize the sensor."""
        super().__init__(
            calculator,
            entry_id,
            SENSOR_DHW_ENERGY_OUT,
            SENSOR_NAMES[SENSOR_DHW_ENERGY_OUT],
            SensorDeviceClass.ENERGY,
            UnitOfEnergy.KILO_WATT_HOUR,
            SensorStateClass.TOTAL_INCREASING,
        )


class DailyImmersionEnergySensor(HeatPumpDailySensor):
    """Daily immersion energy sensor."""

    def __init__(self, calculator: HeatPumpDataCalculator, entry_id: str) -> None:
        """Initialize the sensor."""
        super().__init__(
            calculator,
            entry_id,
            SENSOR_IMMERSION_ENERGY,
            SENSOR_NAMES[SENSOR_IMMERSION_ENERGY],
            SensorDeviceClass.ENERGY,
            UnitOfEnergy.KILO_WATT_HOUR,
            SensorStateClass.TOTAL_INCREASING,
        )


class DailyCombinedSCOPSensor(HeatPumpDailySensor):
    """Daily combined SCOP sensor."""

    def __init__(self, calculator: HeatPumpDataCalculator, entry_id: str) -> None:
        """Initialize the sensor."""
        super().__init__(
            calculator,
            entry_id,
            SENSOR_COMBINED_SCOP,
            SENSOR_NAMES[SENSOR_COMBINED_SCOP],
            None,
            None,
            SensorStateClass.MEASUREMENT,
        )


class DailyCHSCOPSensor(HeatPumpDailySensor):
    """Daily CH SCOP sensor."""

    def __init__(self, calculator: HeatPumpDataCalculator, entry_id: str) -> None:
        """Initialize the sensor."""
        super().__init__(
            calculator,
            entry_id,
            SENSOR_CH_SCOP,
            SENSOR_NAMES[SENSOR_CH_SCOP],
            None,
            None,
            SensorStateClass.MEASUREMENT,
        )


class DailyDHWSCOPSensor(HeatPumpDailySensor):
    """Daily DHW SCOP sensor."""

    def __init__(self, calculator: HeatPumpDataCalculator, entry_id: str) -> None:
        """Initialize the sensor."""
        super().__init__(
            calculator,
            entry_id,
            SENSOR_DHW_SCOP,
            SENSOR_NAMES[SENSOR_DHW_SCOP],
            None,
            None,
            SensorStateClass.MEASUREMENT,
        )
