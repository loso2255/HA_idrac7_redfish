"""Constants for the ha_idrac_redfish integration."""
from __future__ import annotations

DOMAIN = "ha_idrac_redfish"

# ---------------------------------------------------------------------------
# Config entry data layout
# ---------------------------------------------------------------------------
# {
#     "authdata": {host, username, password, idrac_version, time_delay},
#     "info": {
#         "ServiceTag": "...",
#         "Members":  [{"id": "System.Embedded.x", "enable": bool}, ...],
#         "Managers": [{"id": "iDRAC.Embedded.x",  "enable": bool}, ...],
#     },
# }

# ---------------------------------------------------------------------------
# Connection settings
# ---------------------------------------------------------------------------
DELAY_TIME = "time_delay"
CONF_IDRAC_VERSION = "idrac_version"

IDRAC_VERSION_AUTO = "auto"
IDRAC_VERSION_7 = "idrac7"
IDRAC_VERSION_8 = "idrac8"
IDRAC_VERSION_9 = "idrac9"

IDRAC_VERSIONS = [
    IDRAC_VERSION_AUTO,
    IDRAC_VERSION_7,
    IDRAC_VERSION_8,
    IDRAC_VERSION_9,
]

# ---------------------------------------------------------------------------
# Sub-device & Chassis Unit monitoring options (all enabled by default)
# ---------------------------------------------------------------------------
CONF_ENABLE_CPUS = "enable_cpus"
CONF_ENABLE_MEMORY = "enable_memory"
CONF_ENABLE_DISKS = "enable_disks"
CONF_ENABLE_PCIE = "enable_pcie"
CONF_ENABLE_FANS = "enable_fans"
CONF_ENABLE_PSUS = "enable_psus"

# ---------------------------------------------------------------------------
# Polling intervals (seconds)
# ---------------------------------------------------------------------------
SERVER_POWER_STATUS_POOL = 5
UPDATE_INTERVAL_NORMAL = 60

# ---------------------------------------------------------------------------
# Sensor kinds (keys used by chassis telemetry compatibility helpers)
# ---------------------------------------------------------------------------
FANS = "Fan"
WATTSENSOR = "Watt"
TEMPERATURE = "Temp"
PSU = "PSU"

TotalWattConsumption = "PowerConsumedWatts"
