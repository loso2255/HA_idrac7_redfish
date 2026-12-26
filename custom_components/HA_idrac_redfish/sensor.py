"""Sensor platform for Embedded Systems, iDRAC Controllers, Sub-Devices, and Chassis Units."""
from __future__ import annotations

import logging

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .connectors import is_cpu_die_temperature_name
from .const import DOMAIN, TotalWattConsumption
from .coordinator import ChassisTelemetryCoordinator, IdracEntryRuntimeData
from .entities import (
    ElectricitySensor,
    ManagerEventServiceSensor,
    SystemTotalMemorySensor,
    TemperatureSensor,
    build_chassis_unit_sensors,
    build_subdevice_sensors,
)

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up sensors for Embedded Systems, iDRAC Controllers, Sub-Devices, and Chassis Units."""
    runtime: IdracEntryRuntimeData = hass.data[DOMAIN][config_entry.entry_id]
    persisted = runtime.persisted_unique_ids
    entities: list[SensorEntity] = []

    for sys_id, sys_runtime in runtime.systems.items():
        _LOGGER.debug("Setting up sensors for system %s", sys_id)
        coordinator = sys_runtime.chassis_coordinator
        if coordinator is None:
            chassis_id = sys_runtime.system_info.chassis_id or sys_id
            coordinator = ChassisTelemetryCoordinator(
                hass, runtime.api, sys_id, chassis_id, sys_runtime.polling_seconds
            )
            await coordinator.async_config_entry_first_refresh()

        snap = coordinator.data

        # Total Embedded System Power Consumption
        watt_uid = f"{sys_runtime.service_tag}_{sys_id}_{TotalWattConsumption}"
        consumed_watts = snap.power.consumption.consumed_watts if snap else None
        if consumed_watts is not None or watt_uid in persisted:
            entities.append(
                ElectricitySensor(
                    coordinator=coordinator,
                    service_tag=sys_runtime.service_tag,
                    system_id=sys_id,
                    device_info=sys_runtime.device_info,
                    metric_key=TotalWattConsumption,
                )
            )

        # Non-CPU board/chassis temperatures (CPU die temps belong strictly to CPU sub-devices)
        temps_map = snap.thermal.temperatures if snap else {}
        for temp_name, temp_reading in temps_map.items():
            if is_cpu_die_temperature_name(temp_name):
                continue
            temp_uid = f"{sys_runtime.service_tag}_{sys_id}_{temp_name}"
            if temp_reading.reading_celsius is not None or temp_uid in persisted:
                entities.append(
                    TemperatureSensor(
                        coordinator=coordinator,
                        service_tag=sys_runtime.service_tag,
                        system_id=sys_id,
                        sensor_name=temp_name,
                        device_info=sys_runtime.device_info,
                    )
                )

        # Total System Memory summary on System.Embedded
        mem_uid = f"{sys_runtime.service_tag}_{sys_id}_total_memory_gib"
        if sys_runtime.system_info.total_memory_gib is not None or mem_uid in persisted:
            entities.append(SystemTotalMemorySensor(sys_runtime))

        # Internal Populated Sub-Device Sensors (CPUs, RAM DIMMs, Disks, PCIe cards)
        entities.extend(build_subdevice_sensors(sys_runtime, persisted))

    for mgr_id, mgr_runtime in runtime.managers.items():
        entities.append(
            ManagerEventServiceSensor(
                coordinator=mgr_runtime.coordinator,
                service_tag=runtime.service_tag,
                manager_id=mgr_id,
                device_info=mgr_runtime.device_info,
            )
        )

    entities.extend(build_chassis_unit_sensors(runtime))

    if entities:
        async_add_entities(entities)
