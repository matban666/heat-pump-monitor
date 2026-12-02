# Heat Pump Monitor

A Home Assistant integration that turns raw heat pump sensor readings into one row of daily figures: mean inside and outside temperature, energy in and out split by space heating (CH) and hot water (DHW), immersion energy, and daily SCOP.

The figures are stored as Home Assistant **long-term statistics**, so they're kept permanently (the recorder never purges them) and can be read by dashboard cards such as:

- [Heat Pump SCOP Card](https://github.com/matban666/heat-pump-scop-card): daily SCOP vs outside temperature
- [Heat Loss Card](https://github.com/matban666/heat-loss-card): heat output vs temperature difference, extrapolated to your design temperature

## Installation

### HACS (custom repository)

1. HACS → ⋮ → **Custom repositories**
2. Repository: `https://github.com/matban666/heat-pump-monitor`, type **Integration**
3. Install **Heat Pump Monitor**, then restart Home Assistant

### Manual

Copy `custom_components/heat_pump_monitor` into your Home Assistant `custom_components` folder and restart.

## Configuration

**Settings → Devices & Services → Add Integration → Heat Pump Monitor**

| Field | Description |
|---|---|
| Inside / Outside Temperature Sensor | Temperature sensors averaged per day |
| Power In Sensor | Instantaneous electrical input power (W or kW, detected from the unit) |
| Power Out Sensor | Instantaneous heat output power (W or kW) |
| Mode Sensor | Sensor showing whether the unit is in CH or DHW mode (e.g. the 3-way valve state); used to split energy |
| Immersion Power Sensor | Optional immersion heater power |
| Design Temperature / Setpoint | Stored with the configuration (the cards take their own values) |
| Backfill Days | At every start, days without statistics in this many past days are calculated (0–3650; 0 turns it off) |
| Force Backfill | Recalculate every day in the range, including ones that already have statistics. Runs once on the next start, then switches itself off |
| Use InfluxDB (optional) | With URL, token, organisation and bucket: backfill reads raw history from InfluxDB (further back than the recorder keeps), and each day's figures are also written to InfluxDB |

All fields can be changed later under **Configure**.

## What it calculates

Every day at 00:05 it calculates the previous local day and stores one value per statistic:

| Statistic | Meaning |
|---|---|
| `daily_mean_inside_temp`, `daily_mean_outside_temp` | Mean temperature for the day (°C) |
| `daily_ch_energy_in`, `daily_ch_energy_out` | Energy in / heat out while in CH mode (kWh), integrated from power |
| `daily_dhw_energy_in`, `daily_dhw_energy_out` | The same for DHW mode |
| `daily_combined_energy_in`, `daily_combined_energy_out` | CH + DHW |
| `daily_immersion_energy` | Immersion heater energy (kWh) |
| `daily_ch_scop`, `daily_dhw_scop`, `daily_combined_scop` | Heat out ÷ energy in |

Statistic IDs are `heat_pump_monitor:<statistic>_<config entry id>`. Cards find the entry automatically.

Each power reading is assigned to CH or DHW by the mode sensor's state at that moment.

## Backfill

Once Home Assistant has started, the integration calculates any missing days in the backfill range in the background, so it never delays startup. With **Force Backfill** on it recalculates every day in the range once, then switches the option off. Raw history comes from InfluxDB when enabled, otherwise from the recorder, which only keeps its retention period (10 days by default).
