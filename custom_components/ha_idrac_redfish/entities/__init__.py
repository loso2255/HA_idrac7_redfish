"""Home Assistant entity implementations for Dell iDRAC Redfish."""
from __future__ import annotations

from .base import GenericHealthBinarySensor, GenericMetricSensor, MetricSpec
from .chassis_units import build_chassis_unit_binary_sensors, build_chassis_unit_sensors
from .manager import (
    ManagerEventServiceSensor,
    ManagerHealthBinarySensor,
    ManagerRebootButton,
    ManagerResetButton,
)
from .subdevices import build_subdevice_binary_sensors, build_subdevice_sensors
from .system import (
    ElectricitySensor,
    HealthStatusBinarySensor,
    PowerStatusBinarySensor,
    ServerPowerButton,
    SystemTotalMemorySensor,
    TemperatureSensor,
)

__all__ = [
    "ElectricitySensor",
    "GenericHealthBinarySensor",
    "GenericMetricSensor",
    "HealthStatusBinarySensor",
    "ManagerEventServiceSensor",
    "ManagerHealthBinarySensor",
    "ManagerRebootButton",
    "ManagerResetButton",
    "MetricSpec",
    "PowerStatusBinarySensor",
    "ServerPowerButton",
    "SystemTotalMemorySensor",
    "TemperatureSensor",
    "build_chassis_unit_binary_sensors",
    "build_chassis_unit_sensors",
    "build_subdevice_binary_sensors",
    "build_subdevice_sensors",
]
