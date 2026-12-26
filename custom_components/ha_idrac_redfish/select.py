"""Select platform for configuring Dell iDRAC Next Boot Device Override."""
from __future__ import annotations

from typing import Any

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .connectors import RedfishApi
from .const import DOMAIN
from .coordinator import IdracEntryRuntimeData, SystemBootCoordinator

DEFAULT_BOOT_TARGETS = [
    "None",
    "Pxe",
    "Hdd",
    "Cd",
    "Usb",
    "BiosSetup",
    "Utilities",
]


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Next Boot Device Override select entities for enabled systems."""
    runtime: IdracEntryRuntimeData = hass.data[DOMAIN][config_entry.entry_id]
    entities = [
        ServerNextBootSelect(
            coordinator=sys_runtime.boot_coordinator,
            api=runtime.api,
            service_tag=runtime.service_tag,
            system_id=sys_id,
            device_info=sys_runtime.device_info,
        )
        for sys_id, sys_runtime in runtime.systems.items()
        if sys_runtime.boot_coordinator is not None
    ]
    if entities:
        async_add_entities(entities)


class ServerNextBootSelect(CoordinatorEntity[SystemBootCoordinator], SelectEntity):
    """Dropdown entity to view and set the Next Boot Override target on System.Embedded."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: SystemBootCoordinator,
        api: RedfishApi,
        service_tag: str,
        system_id: str,
        device_info: DeviceInfo,
    ) -> None:
        super().__init__(coordinator)
        self._api = api
        self._system_id = system_id
        self._attr_device_info = device_info
        self._attr_unique_id = f"{service_tag}_{system_id}_next_boot_override"
        self.entity_description = SelectEntityDescription(
            key="next_boot_override",
            name="Next Boot Override",
            icon="mdi:boot",
        )

    @property
    def options(self) -> list[str]:
        boot = self.coordinator.data
        allowable = (
            list(boot.allowable_targets)
            if boot and boot.allowable_targets
            else list(DEFAULT_BOOT_TARGETS)
        )
        if "None" not in allowable:
            allowable.insert(0, "None")
        if boot and boot.target and boot.target not in allowable:
            allowable.append(boot.target)
        return allowable

    @property
    def current_option(self) -> str | None:
        boot = self.coordinator.data
        if boot is None:
            return None
        if not boot.target or (boot.enabled and boot.enabled.lower() == "disabled"):
            return "None"
        return boot.target

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        boot = self.coordinator.data
        if boot is None:
            return {}
        attrs: dict[str, Any] = {}
        if boot.enabled is not None:
            attrs["override_enabled"] = boot.enabled
        if boot.mode is not None:
            attrs["boot_mode"] = boot.mode
        return attrs

    async def async_select_option(self, option: str) -> None:
        enabled_flag = "Disabled" if option == "None" else "Once"
        await self.hass.async_add_executor_job(
            self._api.set_next_boot_device,
            self._system_id,
            option,
            enabled_flag,
        )
        await self.coordinator.async_request_refresh()
