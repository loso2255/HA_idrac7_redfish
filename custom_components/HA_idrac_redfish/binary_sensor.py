"""Binary sensor platform for System.Embedded, iDRAC Controller, Sub-Devices, and Chassis Units."""
from __future__ import annotations

import logging

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import IdracEntryRuntimeData, SystemStatusCoordinator
from .entities import (
    HealthStatusBinarySensor,
    ManagerHealthBinarySensor,
    PowerStatusBinarySensor,
    build_chassis_unit_binary_sensors,
    build_subdevice_binary_sensors,
)

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up binary sensors for Systems, Managers, Sub-Devices, and Chassis Units."""
    runtime: IdracEntryRuntimeData = hass.data[DOMAIN][config_entry.entry_id]
    entities: list[BinarySensorEntity] = []

    for sys_id, sys_runtime in runtime.systems.items():
        _LOGGER.debug(
            "Setting up binary sensors for Server %s system %s",
            runtime.service_tag,
            sys_id,
        )
        status_coord = sys_runtime.status_coordinator
        if status_coord is None:
            status_coord = SystemStatusCoordinator(hass, runtime.api, sys_id)
            await status_coord.async_config_entry_first_refresh()
            sys_runtime.status_coordinator = status_coord

        entities.extend(
            [
                PowerStatusBinarySensor(
                    status_coord,
                    sys_runtime.service_tag,
                    sys_id,
                    sys_runtime.device_info,
                ),
                HealthStatusBinarySensor(
                    status_coord,
                    sys_runtime.service_tag,
                    sys_id,
                    sys_runtime.device_info,
                ),
            ]
        )
        entities.extend(build_subdevice_binary_sensors(sys_runtime))

    for mgr_id, mgr_runtime in runtime.managers.items():
        entities.append(
            ManagerHealthBinarySensor(
                coordinator=mgr_runtime.coordinator,
                service_tag=runtime.service_tag,
                manager_id=mgr_id,
                device_info=mgr_runtime.device_info,
            )
        )

    entities.extend(build_chassis_unit_binary_sensors(runtime))

    if entities:
        async_add_entities(entities)
