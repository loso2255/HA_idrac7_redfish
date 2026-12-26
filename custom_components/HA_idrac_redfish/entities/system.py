"""Embedded System (System.Embedded) entities: status, power, temperature, memory, buttons."""
from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.components.button import (
    ButtonDeviceClass,
    ButtonEntity,
    ButtonEntityDescription,
)
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfInformation, UnitOfPower, UnitOfTemperature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity, DataUpdateCoordinator

from ..connectors import RedfishApi
from ..const import TotalWattConsumption
from ..coordinator import (
    ChassisTelemetryCoordinator,
    SystemRuntimeData,
    SystemStatusCoordinator,
)

_LOGGER = logging.getLogger(__name__)


class PowerStatusBinarySensor(
    CoordinatorEntity[SystemStatusCoordinator], BinarySensorEntity
):
    """BinarySensor reporting the Embedded System's current power state."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: SystemStatusCoordinator,
        service_tag: str,
        system_id: str,
        device_info: DeviceInfo,
    ) -> None:
        super().__init__(coordinator, context=system_id)
        self._system_id = system_id
        self.entity_description = BinarySensorEntityDescription(
            key="Power Status",
            name="Power Status",
            icon="mdi:power",
            device_class=BinarySensorDeviceClass.RUNNING,
        )
        self._attr_device_info = device_info
        self._attr_unique_id = f"{service_tag}_{system_id}_status"
        self._sync_from_coordinator()

    def _sync_from_coordinator(self) -> None:
        data = self.coordinator.data
        if data is not None:
            self._attr_is_on = data.power_state == "On"

    @callback
    def _handle_coordinator_update(self) -> None:
        _LOGGER.debug(
            "Coordinator data Power Status (%s): %s", self._system_id, self.coordinator.data
        )
        self._sync_from_coordinator()
        self.async_write_ha_state()


class HealthStatusBinarySensor(
    CoordinatorEntity[SystemStatusCoordinator], BinarySensorEntity
):
    """BinarySensor reporting the Embedded System's rollup health state."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: SystemStatusCoordinator,
        service_tag: str,
        system_id: str,
        device_info: DeviceInfo,
    ) -> None:
        super().__init__(coordinator, context=system_id)
        self._system_id = system_id
        self.entity_description = BinarySensorEntityDescription(
            key="Health Status",
            name="Health Status",
            icon="mdi:check-circle",
            device_class=BinarySensorDeviceClass.PROBLEM,
        )
        self._attr_device_info = device_info
        self._attr_unique_id = f"{service_tag}_{system_id}_Health"
        self._sync_from_coordinator()

    def _sync_from_coordinator(self) -> None:
        data = self.coordinator.data
        if data is None:
            self._attr_is_on = True
            return
        health = data.health
        if health is None or health == "None":
            self._attr_is_on = True
        elif health == "OK":
            self._attr_is_on = False
        else:
            self._attr_is_on = True

    @callback
    def _handle_coordinator_update(self) -> None:
        _LOGGER.debug(
            "Coordinator data Health (%s): %s", self._system_id, self.coordinator.data
        )
        self._sync_from_coordinator()
        self.async_write_ha_state()


class ElectricitySensor(
    CoordinatorEntity[ChassisTelemetryCoordinator], SensorEntity
):
    """Total power consumption (W) sensor on an Embedded System."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: ChassisTelemetryCoordinator,
        service_tag: str,
        system_id: str,
        device_info: DeviceInfo,
        metric_key: str = TotalWattConsumption,
    ) -> None:
        super().__init__(coordinator, context=metric_key)
        self._metric_key = metric_key
        self.entity_description = SensorEntityDescription(
            key=f"Watt{metric_key}",
            name=metric_key,
            icon="mdi:lightning-bolt",
            native_unit_of_measurement=UnitOfPower.WATT,
            device_class=SensorDeviceClass.POWER,
            state_class=SensorStateClass.MEASUREMENT,
        )
        self._attr_device_info = device_info
        self._attr_unique_id = f"{service_tag}_{system_id}_{metric_key}"
        self._sync_from_coordinator()

    def _sync_from_coordinator(self) -> None:
        snap = self.coordinator.data
        if snap is None:
            self._attr_native_value = None
            return
        if self._metric_key == TotalWattConsumption:
            value = snap.power.consumption.consumed_watts
        else:
            value = snap.power.consumption.to_dict().get(self._metric_key)
        self._attr_native_value = None if value in (None, "None") else value

    @property
    def available(self) -> bool:
        data = self.coordinator.data
        power_ok = data.power_ok if data is not None else False
        return super().available and power_ok and self._attr_native_value is not None

    @callback
    def _handle_coordinator_update(self) -> None:
        self._sync_from_coordinator()
        self.async_write_ha_state()


class TemperatureSensor(
    CoordinatorEntity[ChassisTelemetryCoordinator], SensorEntity
):
    """Board/chassis temperature sensor (non-CPU die) attached to an Embedded System."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: ChassisTelemetryCoordinator,
        service_tag: str,
        system_id: str,
        sensor_name: str,
        device_info: DeviceInfo,
    ) -> None:
        super().__init__(coordinator, context=sensor_name)
        self._sensor_name = sensor_name
        self.entity_description = SensorEntityDescription(
            key=f"Temp{sensor_name}",
            name=sensor_name,
            icon="mdi:thermometer",
            native_unit_of_measurement=UnitOfTemperature.CELSIUS,
            device_class=SensorDeviceClass.TEMPERATURE,
            state_class=SensorStateClass.MEASUREMENT,
        )
        self._attr_device_info = device_info
        self._attr_unique_id = f"{service_tag}_{system_id}_{sensor_name}"
        self._sync_from_coordinator()

    def _sync_from_coordinator(self) -> None:
        snap = self.coordinator.data
        reading = snap.thermal.temperatures.get(self._sensor_name) if snap else None
        val = reading.reading_celsius if reading is not None else None
        self._attr_native_value = None if val in (None, "None") else val

    @property
    def available(self) -> bool:
        data = self.coordinator.data
        thermal_ok = data.thermal_ok if data is not None else False
        return super().available and thermal_ok and self._attr_native_value is not None

    @callback
    def _handle_coordinator_update(self) -> None:
        self._sync_from_coordinator()
        self.async_write_ha_state()


class SystemTotalMemorySensor(SensorEntity):
    """Diagnostic sensor reporting total installed RAM from ComputerSystem.MemorySummary."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_should_poll = False

    def __init__(self, sys_runtime: SystemRuntimeData) -> None:
        super().__init__()
        self._sys_info = sys_runtime.system_info
        self._attr_device_info = sys_runtime.device_info
        self._attr_unique_id = (
            f"{sys_runtime.service_tag}_{sys_runtime.system_id}_total_memory_gib"
        )
        self.entity_description = SensorEntityDescription(
            key="total_system_memory",
            name="Total System Memory",
            icon="mdi:memory",
            device_class=SensorDeviceClass.DATA_SIZE,
            native_unit_of_measurement=UnitOfInformation.GIBIBYTES,
        )
        self._attr_native_value = self._sys_info.total_memory_gib

    @property
    def available(self) -> bool:
        return self._attr_native_value is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        if self._sys_info.memory_health is not None:
            return {"memory_health": self._sys_info.memory_health}
        return {}


class ServerPowerButton(ButtonEntity):
    """Auto-detected ComputerSystem.Reset power button for an Embedded System."""

    _attr_has_entity_name = True

    def __init__(
        self,
        hass: HomeAssistant,
        api: RedfishApi,
        service_tag: str,
        system_id: str,
        action: str,
        device_info: DeviceInfo,
        status_coordinator: DataUpdateCoordinator[Any] | None = None,
    ) -> None:
        super().__init__()
        self.hass = hass
        self._api = api
        self._system_id = system_id
        self._action = action
        self._status_coordinator = status_coordinator

        is_restart = "restart" in action.lower() or "powercycle" in action.lower()
        self.entity_description = ButtonEntityDescription(
            key=f"Power Actions {action}",
            name=f"Power Actions {action}",
            icon="mdi:restart" if is_restart else "mdi:power",
            device_class=ButtonDeviceClass.RESTART if is_restart else None,
        )
        self._attr_device_info = device_info
        self._attr_unique_id = f"{service_tag}_{system_id}_{action}"

    async def async_press(self) -> None:
        await self.hass.async_add_executor_job(
            self._api.trigger_power_action, self._system_id, self._action
        )
        if self._status_coordinator is not None:
            await self._status_coordinator.async_request_refresh()
