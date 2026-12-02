"""Config flow for Heat Pump Monitor integration."""
from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers import selector

from .const import (
    DOMAIN,
    CONF_INSIDE_TEMP,
    CONF_OUTSIDE_TEMP,
    CONF_POWER_IN_SENSOR,
    CONF_POWER_OUT_SENSOR,
    CONF_MODE_SENSOR,
    CONF_IMMERSION_POWER_SENSOR,
    CONF_BACKFILL_DAYS,
    CONF_FORCE_BACKFILL,
    CONF_DESIGN_TEMP,
    CONF_SETPOINT,
    CONF_INFLUXDB_ENABLED,
    CONF_INFLUXDB_HOST,
    CONF_INFLUXDB_TOKEN,
    CONF_INFLUXDB_ORG,
    CONF_INFLUXDB_BUCKET,
    DEFAULT_BACKFILL_DAYS,
    DEFAULT_FORCE_BACKFILL,
    DEFAULT_DESIGN_TEMP,
    DEFAULT_SETPOINT,
    DEFAULT_INFLUXDB_ENABLED,
    DEFAULT_INFLUXDB_HOST,
    DEFAULT_INFLUXDB_ORG,
    DEFAULT_INFLUXDB_BUCKET,
)

_LOGGER = logging.getLogger(__name__)


class HeatPumpMonitorConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Heat Pump Monitor."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Handle the initial step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            # Validate that entities exist
            inside_temp = user_input[CONF_INSIDE_TEMP]
            outside_temp = user_input[CONF_OUTSIDE_TEMP]
            energy_in_sensor = user_input[CONF_POWER_IN_SENSOR]
            power_out_sensor = user_input[CONF_POWER_OUT_SENSOR]
            mode_sensor = user_input[CONF_MODE_SENSOR]
            immersion_energy_sensor = user_input.get(CONF_IMMERSION_POWER_SENSOR)

            # Check if entities exist
            if not self.hass.states.get(inside_temp):
                errors[CONF_INSIDE_TEMP] = "entity_not_found"
            if not self.hass.states.get(outside_temp):
                errors[CONF_OUTSIDE_TEMP] = "entity_not_found"
            if not self.hass.states.get(energy_in_sensor):
                errors[CONF_POWER_IN_SENSOR] = "entity_not_found"
            if not self.hass.states.get(power_out_sensor):
                errors[CONF_POWER_OUT_SENSOR] = "entity_not_found"
            if not self.hass.states.get(mode_sensor):
                errors[CONF_MODE_SENSOR] = "entity_not_found"
            if immersion_energy_sensor and not self.hass.states.get(immersion_energy_sensor):
                errors[CONF_IMMERSION_POWER_SENSOR] = "entity_not_found"

            if not errors:
                # Create a unique ID based on the entities
                await self.async_set_unique_id(
                    f"{inside_temp}_{outside_temp}_{energy_in_sensor}_{power_out_sensor}_{mode_sensor}"
                )
                self._abort_if_unique_id_configured()

                return self.async_create_entry(
                    title="Heat Pump Monitor",
                    data=user_input,
                )

        # Show the form
        data_schema = vol.Schema(
            {
                vol.Required(CONF_INSIDE_TEMP): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor")
                ),
                vol.Required(CONF_OUTSIDE_TEMP): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor")
                ),
                vol.Required(CONF_POWER_IN_SENSOR): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor")
                ),
                vol.Required(CONF_POWER_OUT_SENSOR): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor")
                ),
                vol.Required(CONF_MODE_SENSOR): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor")
                ),
                vol.Optional(CONF_IMMERSION_POWER_SENSOR): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor")
                ),
                vol.Optional(
                    CONF_DESIGN_TEMP, default=DEFAULT_DESIGN_TEMP
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        mode="box", min=-30, max=20, step=0.1, unit_of_measurement="°C"
                    )
                ),
                vol.Optional(
                    CONF_SETPOINT, default=DEFAULT_SETPOINT
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        mode="box", min=10, max=30, step=0.1, unit_of_measurement="°C"
                    )
                ),
                vol.Optional(
                    CONF_BACKFILL_DAYS, default=DEFAULT_BACKFILL_DAYS
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(mode="box", min=0, max=3650)
                ),
                vol.Optional(
                    CONF_FORCE_BACKFILL, default=DEFAULT_FORCE_BACKFILL
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_INFLUXDB_ENABLED, default=DEFAULT_INFLUXDB_ENABLED
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_INFLUXDB_HOST, default=DEFAULT_INFLUXDB_HOST
                ): selector.TextSelector(),
                vol.Optional(
                    CONF_INFLUXDB_TOKEN, default=""
                ): selector.TextSelector(
                    selector.TextSelectorConfig(type="password")
                ),
                vol.Optional(
                    CONF_INFLUXDB_ORG, default=DEFAULT_INFLUXDB_ORG
                ): selector.TextSelector(),
                vol.Optional(
                    CONF_INFLUXDB_BUCKET, default=DEFAULT_INFLUXDB_BUCKET
                ): selector.TextSelector(),
            }
        )

        return self.async_show_form(
            step_id="user",
            data_schema=data_schema,
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> HeatPumpMonitorOptionsFlow:
        """Get the options flow for this handler."""
        return HeatPumpMonitorOptionsFlow(config_entry)


class HeatPumpMonitorOptionsFlow(config_entries.OptionsFlow):
    """Handle options flow for Heat Pump Monitor."""

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        """Initialize options flow."""
        self.config_entry = config_entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Manage the options."""
        errors: dict[str, str] = {}

        if user_input is not None:
            # Validate entities
            inside_temp = user_input.get(
                CONF_INSIDE_TEMP, self.config_entry.data[CONF_INSIDE_TEMP]
            )
            outside_temp = user_input.get(
                CONF_OUTSIDE_TEMP, self.config_entry.data[CONF_OUTSIDE_TEMP]
            )
            energy_in_sensor = user_input.get(
                CONF_POWER_IN_SENSOR, self.config_entry.data[CONF_POWER_IN_SENSOR]
            )
            power_out_sensor = user_input.get(
                CONF_POWER_OUT_SENSOR, self.config_entry.data[CONF_POWER_OUT_SENSOR]
            )
            mode_sensor = user_input.get(
                CONF_MODE_SENSOR, self.config_entry.data[CONF_MODE_SENSOR]
            )
            immersion_energy_sensor = user_input.get(
                CONF_IMMERSION_POWER_SENSOR, self.config_entry.data.get(CONF_IMMERSION_POWER_SENSOR)
            )

            if not self.hass.states.get(inside_temp):
                errors[CONF_INSIDE_TEMP] = "entity_not_found"
            if not self.hass.states.get(outside_temp):
                errors[CONF_OUTSIDE_TEMP] = "entity_not_found"
            if not self.hass.states.get(energy_in_sensor):
                errors[CONF_POWER_IN_SENSOR] = "entity_not_found"
            if not self.hass.states.get(power_out_sensor):
                errors[CONF_POWER_OUT_SENSOR] = "entity_not_found"
            if not self.hass.states.get(mode_sensor):
                errors[CONF_MODE_SENSOR] = "entity_not_found"
            if immersion_energy_sensor and not self.hass.states.get(immersion_energy_sensor):
                errors[CONF_IMMERSION_POWER_SENSOR] = "entity_not_found"

            if not errors:
                # Update config entry data
                self.hass.config_entries.async_update_entry(
                    self.config_entry, data=user_input
                )
                return self.async_create_entry(title="", data={})

        # Show current configuration
        data_schema = vol.Schema(
            {
                vol.Required(
                    CONF_INSIDE_TEMP,
                    default=self.config_entry.data.get(CONF_INSIDE_TEMP),
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor")
                ),
                vol.Required(
                    CONF_OUTSIDE_TEMP,
                    default=self.config_entry.data.get(CONF_OUTSIDE_TEMP),
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor")
                ),
                vol.Required(
                    CONF_POWER_IN_SENSOR,
                    default=self.config_entry.data.get(CONF_POWER_IN_SENSOR),
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor")
                ),
                vol.Required(
                    CONF_POWER_OUT_SENSOR,
                    default=self.config_entry.data.get(CONF_POWER_OUT_SENSOR),
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor")
                ),
                vol.Required(
                    CONF_MODE_SENSOR,
                    default=self.config_entry.data.get(CONF_MODE_SENSOR),
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor")
                ),
                vol.Optional(
                    CONF_IMMERSION_POWER_SENSOR,
                    default=self.config_entry.data.get(CONF_IMMERSION_POWER_SENSOR),
                ): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor")
                ),
                vol.Optional(
                    CONF_DESIGN_TEMP,
                    default=self.config_entry.data.get(CONF_DESIGN_TEMP, DEFAULT_DESIGN_TEMP),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        mode="box", min=-30, max=20, step=0.1, unit_of_measurement="°C"
                    )
                ),
                vol.Optional(
                    CONF_SETPOINT,
                    default=self.config_entry.data.get(CONF_SETPOINT, DEFAULT_SETPOINT),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(
                        mode="box", min=10, max=30, step=0.1, unit_of_measurement="°C"
                    )
                ),
                vol.Optional(
                    CONF_BACKFILL_DAYS,
                    default=self.config_entry.data.get(
                        CONF_BACKFILL_DAYS, DEFAULT_BACKFILL_DAYS
                    ),
                ): selector.NumberSelector(
                    selector.NumberSelectorConfig(mode="box", min=0, max=3650)
                ),
                vol.Optional(
                    CONF_FORCE_BACKFILL,
                    default=self.config_entry.data.get(
                        CONF_FORCE_BACKFILL, DEFAULT_FORCE_BACKFILL
                    ),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_INFLUXDB_ENABLED,
                    default=self.config_entry.data.get(
                        CONF_INFLUXDB_ENABLED, DEFAULT_INFLUXDB_ENABLED
                    ),
                ): selector.BooleanSelector(),
                vol.Optional(
                    CONF_INFLUXDB_HOST,
                    default=self.config_entry.data.get(
                        CONF_INFLUXDB_HOST, DEFAULT_INFLUXDB_HOST
                    ),
                ): selector.TextSelector(),
                vol.Optional(
                    CONF_INFLUXDB_TOKEN,
                    default=self.config_entry.data.get(CONF_INFLUXDB_TOKEN, ""),
                ): selector.TextSelector(
                    selector.TextSelectorConfig(type="password")
                ),
                vol.Optional(
                    CONF_INFLUXDB_ORG,
                    default=self.config_entry.data.get(
                        CONF_INFLUXDB_ORG, DEFAULT_INFLUXDB_ORG
                    ),
                ): selector.TextSelector(),
                vol.Optional(
                    CONF_INFLUXDB_BUCKET,
                    default=self.config_entry.data.get(
                        CONF_INFLUXDB_BUCKET, DEFAULT_INFLUXDB_BUCKET
                    ),
                ): selector.TextSelector(),
            }
        )

        return self.async_show_form(
            step_id="init",
            data_schema=data_schema,
            errors=errors,
        )
