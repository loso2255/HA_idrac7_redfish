"""iDRAC Controller (Manager) entities: health, reset buttons, and EventService/SSE."""
from __future__ import annotations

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
from homeassistant.components.sensor import SensorEntity, SensorEntityDescription
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from ..connectors import RedfishApi
from ..coordinator import ManagerCoordinator


class ManagerHealthBinarySensor(
    CoordinatorEntity[ManagerCoordinator], BinarySensorEntity
):
    """Health problem indicator for an iDRAC Controller device."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: ManagerCoordinator,
        service_tag: str,
        manager_id: str,
        device_info: DeviceInfo,
    ) -> None:
        super().__init__(coordinator)
        self._attr_device_info = device_info
        self._attr_unique_id = f"{service_tag}_{manager_id}_health"
        self.entity_description = BinarySensorEntityDescription(
            key="idrac_health",
            name="Health Status",
            device_class=BinarySensorDeviceClass.PROBLEM,
        )

    @property
    def is_on(self) -> bool | None:
        snap = self.coordinator.data
        if snap is None or snap.info.health is None:
            return None
        return snap.info.health.upper() != "OK"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        snap = self.coordinator.data
        if snap is None:
            return {}
        attrs: dict[str, Any] = {}
        if snap.info.health is not None:
            attrs["health"] = snap.info.health
        if snap.info.state is not None:
            attrs["state"] = snap.info.state
        if snap.info.firmware_version is not None:
            attrs["firmware_version"] = snap.info.firmware_version
        return attrs


class ManagerResetButton(ButtonEntity):
    """Auto-detected Manager.Reset action button on an iDRAC Controller."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        hass: HomeAssistant,
        api: RedfishApi,
        service_tag: str,
        manager_id: str,
        reset_action: str,
        device_info: DeviceInfo,
    ) -> None:
        super().__init__()
        self.hass = hass
        self._api = api
        self._manager_id = manager_id
        self._reset_action = reset_action
        self._attr_device_info = device_info
        self._attr_unique_id = f"{service_tag}_{manager_id}_reset_{reset_action}"
        is_restart = "restart" in reset_action.lower() or "powercycle" in reset_action.lower()
        self.entity_description = ButtonEntityDescription(
            key=f"idrac_reset_{reset_action.lower()}",
            name=f"iDRAC Reset {reset_action}",
            icon="mdi:restart" if is_restart else "mdi:power",
            device_class=ButtonDeviceClass.RESTART if is_restart else None,
        )

    async def async_press(self) -> None:
        await self.hass.async_add_executor_job(
            self._api.trigger_manager_reset,
            self._manager_id,
            self._reset_action,
        )


ManagerRebootButton = ManagerResetButton


class ManagerEventServiceSensor(
    CoordinatorEntity[ManagerCoordinator], SensorEntity
):
    """Diagnostic sensor exposing Redfish EventService and SSE capability on iDRAC."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        coordinator: ManagerCoordinator,
        service_tag: str,
        manager_id: str,
        device_info: DeviceInfo,
    ) -> None:
        super().__init__(coordinator)
        self._attr_device_info = device_info
        self._attr_unique_id = f"{service_tag}_{manager_id}_sse_status"
        self.entity_description = SensorEntityDescription(
            key="event_service_status",
            name="EventService / SSE",
            icon="mdi:webhook",
        )

    @property
    def native_value(self) -> str | None:
        snap = self.coordinator.data
        if snap is None:
            return None
        if snap.sse.supports_sse:
            return "SSE Supported"
        if snap.sse.event_service_supported:
            return "EventService Only"
        return "Not Supported"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        snap = self.coordinator.data
        if snap is None:
            return {}
        return {
            "redfish_version": snap.sse.redfish_version,
            "supports_sse": snap.sse.supports_sse,
            "event_service_supported": snap.sse.event_service_supported,
            "subscription_supported": snap.sse.subscription_supported,
            "sse_uri": snap.sse.sse_uri,
            "message": snap.sse.message,
        }
