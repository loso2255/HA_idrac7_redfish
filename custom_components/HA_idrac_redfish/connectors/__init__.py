"""Version-specific Dell iDRAC Redfish peer adapters and shared base package."""
from __future__ import annotations

from .base import RedfishApi
from .common import BaseRedfishConnector
from .factory import CONNECTOR_REGISTRY, create_redfish_api, detect_idrac_version
from .idrac7 import Idrac7Connector
from .idrac8 import Idrac8Connector
from .idrac9 import Idrac9Connector
from .models import (
    BootInfo,
    DiscoveredEndpoint,
    DriveReading,
    FanReading,
    IdracVersion,
    ManagerInfo,
    MemoryReading,
    PCIeDeviceReading,
    PSUReading,
    PowerConsumption,
    PowerTelemetry,
    ProcessorReading,
    RedfishCommandError,
    RedfishDiscoveryInfo,
    RedfishError,
    SSESupportInfo,
    SystemInfo,
    TemperatureReading,
    ThermalTelemetry,
)
from .parsing import is_cpu_die_temperature_name
from .transport import RedfishTransport, normalize_base_url

__all__ = [
    "BaseRedfishConnector",
    "BootInfo",
    "CONNECTOR_REGISTRY",
    "DiscoveredEndpoint",
    "DriveReading",
    "FanReading",
    "Idrac7Connector",
    "Idrac8Connector",
    "Idrac9Connector",
    "IdracVersion",
    "ManagerInfo",
    "MemoryReading",
    "PCIeDeviceReading",
    "PSUReading",
    "PowerConsumption",
    "PowerTelemetry",
    "ProcessorReading",
    "RedfishApi",
    "RedfishCommandError",
    "RedfishDiscoveryInfo",
    "RedfishError",
    "RedfishTransport",
    "SSESupportInfo",
    "SystemInfo",
    "TemperatureReading",
    "ThermalTelemetry",
    "create_redfish_api",
    "detect_idrac_version",
    "is_cpu_die_temperature_name",
    "normalize_base_url",
]
