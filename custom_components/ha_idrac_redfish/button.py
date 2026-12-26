"""Button platform for auto-detected System.Embedded and iDRAC Manager reset actions."""
from __future__ import annotations

import logging

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import IdracEntryRuntimeData
from .entities import ManagerResetButton, ServerPowerButton

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up strictly auto-detected reset/power buttons for Systems and iDRAC Managers."""
    runtime: IdracEntryRuntimeData = hass.data[DOMAIN][config_entry.entry_id]
    entities: list[ButtonEntity] = []

    for sys_id, sys_runtime in runtime.systems.items():
        _LOGGER.debug(
            "Auto-detected power actions for %s: %s",
            sys_id,
            sys_runtime.available_power_actions,
        )
        for action in sys_runtime.available_power_actions:
            if action == "Nmi":
                continue
            entities.append(
                ServerPowerButton(
                    hass=hass,
                    api=runtime.api,
                    service_tag=runtime.service_tag,
                    system_id=sys_id,
                    action=action,
                    device_info=sys_runtime.device_info,
                    status_coordinator=sys_runtime.status_coordinator,
                )
            )

    for mgr_id, mgr_runtime in runtime.managers.items():
        _LOGGER.debug(
            "Auto-detected manager reset actions for %s: %s",
            mgr_id,
            mgr_runtime.available_reset_actions,
        )
        for action in mgr_runtime.available_reset_actions:
            entities.append(
                ManagerResetButton(
                    hass=hass,
                    api=runtime.api,
                    service_tag=runtime.service_tag,
                    manager_id=mgr_id,
                    reset_action=action,
                    device_info=mgr_runtime.device_info,
                )
            )

    if entities:
        async_add_entities(entities)
