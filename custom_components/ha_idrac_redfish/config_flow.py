"""Config flow and options flow for the ha_idrac_redfish integration."""
from __future__ import annotations

import copy
import logging
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, OptionsFlowWithConfigEntry

try:
    from homeassistant.config_entries import ConfigFlowResult
except ImportError:
    from homeassistant.data_entry_flow import FlowResult as ConfigFlowResult

from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)
from redfish.rest.v1 import (
    InvalidCredentialsError,
    RetriesExhaustedError,
    ServerDownOrUnreachableError,
    SessionCreationError,
)

from .connectors import create_redfish_api
from .const import (
    CONF_ENABLE_CPUS,
    CONF_ENABLE_DISKS,
    CONF_ENABLE_FANS,
    CONF_ENABLE_MEMORY,
    CONF_ENABLE_PCIE,
    CONF_ENABLE_PSUS,
    CONF_IDRAC_VERSION,
    DELAY_TIME,
    DOMAIN,
    IDRAC_VERSIONS,
    IDRAC_VERSION_AUTO,
)
from .coordinator import SubdeviceOptions

_LOGGER = logging.getLogger(__name__)

IDRAC_VERSION_SELECTOR = SelectSelector(
    SelectSelectorConfig(
        options=IDRAC_VERSIONS,
        mode=SelectSelectorMode.DROPDOWN,
        translation_key="idrac_version",
    )
)

STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_HOST): str,
        vol.Required(CONF_USERNAME): str,
        vol.Required(CONF_PASSWORD): str,
        vol.Required(CONF_IDRAC_VERSION, default=IDRAC_VERSION_AUTO): IDRAC_VERSION_SELECTOR,
        vol.Required(DELAY_TIME, default="30"): str,
    }
)


class RedfishIdracConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle initial setup flow for Dell iDRAC Redfish."""

    VERSION = 1
    MINOR_VERSION = 1

    def __init__(self) -> None:
        self.Redfish_config: dict[str, Any] = {}
        self.EmbeddedSystem_list: list[dict[str, Any]] = []
        self.iDrac_list: list[dict[str, Any]] = []
        self.service_tag: str = ""

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial credentials and host step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            try:
                info = await validate_input(self.hass, user_input)
            except RetriesExhaustedError as err:
                _LOGGER.exception(
                    "Server [%s] retries exhausted (cause: %r)",
                    user_input.get(CONF_HOST),
                    err.__cause__,
                )
                errors["base"] = "retries_exhausted"
            except (ServerDownOrUnreachableError, SessionCreationError):
                _LOGGER.exception("Server [%s] unreachable", user_input.get(CONF_HOST))
                errors["base"] = "cannot_connect"
            except InvalidCredentialsError:
                _LOGGER.exception("Server [%s] invalid_auth", user_input.get(CONF_HOST))
                errors["base"] = "invalid_auth"
            except Exception as exp:
                _LOGGER.exception("Server [%s] unexpected error: %s", user_input.get(CONF_HOST), exp)
                errors["base"] = "unknown"
            else:
                service_tag = info["info"].get("ServiceTag", "")
                if service_tag:
                    await self.async_set_unique_id(service_tag)
                    self._abort_if_unique_id_configured()
                if await self.api_alias_already_configured(info):
                    return self.async_abort(reason="already_configured")

                self.Redfish_config = user_input
                self.EmbeddedSystem_list = info["info"].get("Members", [])
                self.iDrac_list = info["info"].get("Managers", [])
                self.service_tag = service_tag
                return await self.async_step_embsys()

        return self.async_show_form(
            step_id="user", data_schema=STEP_USER_DATA_SCHEMA, errors=errors
        )

    async def async_step_embsys(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the embedded systems selection step."""
        if user_input is not None:
            for system in self.EmbeddedSystem_list:
                system_id = system["id"]
                if system_id in user_input:
                    system["enable"] = user_input[system_id]

            self.iDrac_list = update_manager_status(self.EmbeddedSystem_list, self.iDrac_list)

            config_data = {
                "authdata": self.Redfish_config,
                "info": {
                    "ServiceTag": self.service_tag,
                    "Members": self.EmbeddedSystem_list,
                    "Managers": self.iDrac_list,
                },
            }
            entry_title = f"{self.service_tag} ({self.Redfish_config[CONF_HOST]})"
            return self.async_create_entry(title=entry_title, data=config_data)

        schema = {
            vol.Required(system["id"], default=system.get("enable", True)): bool
            for system in self.EmbeddedSystem_list
        }
        return self.async_show_form(
            step_id="embsys",
            data_schema=vol.Schema(schema),
            description_placeholders={"service_tag": self.service_tag},
        )

    async def api_alias_already_configured(self, user_input: dict[str, Any]) -> bool:
        """Return True if a ConfigEntry with the same Dell ServiceTag already exists."""
        target_tag = user_input.get("info", {}).get("ServiceTag")
        if not target_tag:
            return False
        for entry in self._async_current_entries():
            if entry.data.get("info", {}).get("ServiceTag") == target_tag:
                return True
        return False

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        """Return the options flow handler."""
        return OptionsFlowHandler(config_entry)


class OptionsFlowHandler(OptionsFlowWithConfigEntry):
    """Handle options flow for Dell iDRAC Redfish without wiping options or double-reloading."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the options menu."""
        return self.async_show_menu(
            step_id="init",
            menu_options=["credentials", "systems", "subdevices"],
        )

    async def async_step_credentials(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Update connection credentials, iDRAC version, and polling interval."""
        errors: dict[str, str] = {}

        if user_input is not None:
            try:
                await validate_input(self.hass, user_input)
            except RetriesExhaustedError as err:
                _LOGGER.error(
                    "Credentials update for [%s] exhausted retries (cause: %r)",
                    user_input.get(CONF_HOST),
                    err.__cause__,
                )
                errors["base"] = "retries_exhausted"
            except (ServerDownOrUnreachableError, SessionCreationError):
                errors["base"] = "cannot_connect"
            except InvalidCredentialsError:
                errors["base"] = "invalid_auth"
            except Exception:
                _LOGGER.exception("Unexpected error validating credentials")
                errors["base"] = "unknown"
            else:
                new_data = copy.deepcopy(dict(self.config_entry.data))
                if "authdata" in new_data:
                    new_data["authdata"].update(user_input)
                else:
                    new_data.update(user_input)

                self.hass.config_entries.async_update_entry(
                    self.config_entry, data=new_data
                )
                return self.async_create_entry(
                    title="", data=dict(self.config_entry.options)
                )

        auth_data = self.config_entry.data.get("authdata", self.config_entry.data)
        credentials_schema = vol.Schema(
            {
                vol.Required(CONF_HOST, default=auth_data.get(CONF_HOST)): str,
                vol.Required(CONF_USERNAME, default=auth_data.get(CONF_USERNAME)): str,
                vol.Required(CONF_PASSWORD): str,
                vol.Required(
                    CONF_IDRAC_VERSION,
                    default=auth_data.get(CONF_IDRAC_VERSION, IDRAC_VERSION_AUTO),
                ): IDRAC_VERSION_SELECTOR,
                vol.Required(DELAY_TIME, default=auth_data.get(DELAY_TIME, "30")): str,
            }
        )
        return self.async_show_form(
            step_id="credentials",
            data_schema=credentials_schema,
            errors=errors,
            description_placeholders={
                "service_tag": self.config_entry.data.get("info", {}).get("ServiceTag", "Unknown"),
                "host": auth_data.get(CONF_HOST),
            },
        )

    async def async_step_systems(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Enable or disable monitored Embedded Systems and their linked Managers."""
        if user_input is not None:
            new_data = copy.deepcopy(dict(self.config_entry.data))
            if "info" in new_data and "Members" in new_data["info"]:
                updated_systems = []
                for system in new_data["info"]["Members"]:
                    updated = dict(system)
                    if (sys_id := updated.get("id")) and sys_id in user_input:
                        updated["enable"] = user_input[sys_id]
                    updated_systems.append(updated)

                new_data["info"]["Members"] = updated_systems
                new_data["info"]["Managers"] = update_manager_status(
                    updated_systems, new_data["info"].get("Managers", [])
                )

            self.hass.config_entries.async_update_entry(
                self.config_entry, data=new_data
            )
            return self.async_create_entry(
                title="", data=dict(self.config_entry.options)
            )

        embedded_systems = self.config_entry.data.get("info", {}).get("Members", [])
        options_schema = {
            vol.Required(
                system["id"],
                default=system.get("enable", True),
                description={"suggested_value": system.get("enable", True)},
            ): bool
            for system in embedded_systems
        }
        return self.async_show_form(
            step_id="systems",
            data_schema=vol.Schema(options_schema),
            description_placeholders={
                "service_tag": self.config_entry.data.get("info", {}).get("ServiceTag", "Unknown"),
                "host": self.config_entry.data.get("authdata", {}).get(CONF_HOST, "Unknown"),
            },
        )

    async def async_step_subdevices(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Configure which Populated Sub-Devices and Chassis Units are registered."""
        if user_input is not None:
            toggles = {
                CONF_ENABLE_CPUS: bool(user_input.get(CONF_ENABLE_CPUS, True)),
                CONF_ENABLE_MEMORY: bool(user_input.get(CONF_ENABLE_MEMORY, True)),
                CONF_ENABLE_DISKS: bool(user_input.get(CONF_ENABLE_DISKS, True)),
                CONF_ENABLE_PCIE: bool(user_input.get(CONF_ENABLE_PCIE, True)),
                CONF_ENABLE_FANS: bool(user_input.get(CONF_ENABLE_FANS, True)),
                CONF_ENABLE_PSUS: bool(user_input.get(CONF_ENABLE_PSUS, True)),
            }
            new_options = {**dict(self.config_entry.options), "subdevices": toggles}
            return self.async_create_entry(title="", data=new_options)

        current = SubdeviceOptions.from_config_entry(self.config_entry)
        subdevices_schema = vol.Schema(
            {
                vol.Required(CONF_ENABLE_CPUS, default=current.enable_cpus): bool,
                vol.Required(CONF_ENABLE_MEMORY, default=current.enable_memory): bool,
                vol.Required(CONF_ENABLE_DISKS, default=current.enable_disks): bool,
                vol.Required(CONF_ENABLE_PCIE, default=current.enable_pcie): bool,
                vol.Required(CONF_ENABLE_FANS, default=current.enable_fans): bool,
                vol.Required(CONF_ENABLE_PSUS, default=current.enable_psus): bool,
            }
        )
        return self.async_show_form(
            step_id="subdevices",
            data_schema=subdevices_schema,
            description_placeholders={
                "service_tag": self.config_entry.data.get("info", {}).get("ServiceTag", "Unknown"),
                "host": self.config_entry.data.get("authdata", {}).get(CONF_HOST, "Unknown"),
            },
        )


async def validate_input(hass: HomeAssistant, data: dict[str, Any]) -> dict[str, Any]:
    """Validate credentials by connecting to iDRAC and discovering Redfish endpoints."""
    version = data.get(CONF_IDRAC_VERSION, IDRAC_VERSION_AUTO)
    api = await hass.async_add_executor_job(
        create_redfish_api,
        data[CONF_HOST],
        data[CONF_USERNAME],
        data[CONF_PASSWORD],
        version,
    )
    try:
        discovery = await hass.async_add_executor_job(api.get_redfish_info)
    finally:
        await hass.async_add_executor_job(api.close)

    return {
        "authdata": data,
        "info": discovery.to_config_dict(),
    }


def update_manager_status(
    embedded_systems: list[dict[str, Any]], managers: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Enable only the iDRAC Controllers linked to at least one enabled Embedded System."""
    updated_managers = [dict(m) for m in managers]
    system_manager_map: dict[str, str] = {}

    for system in embedded_systems:
        system_id = system["id"]
        manager_id = None

        if "." in system_id:
            parts = system_id.split(".")
            if len(parts) >= 3:
                manager_id = f"iDRAC.{parts[1]}.{parts[2]}"

        if not manager_id:
            for manager in updated_managers:
                if system_id.replace("System", "iDRAC") == manager["id"]:
                    manager_id = manager["id"]
                    break

        if manager_id:
            system_manager_map[system_id] = manager_id

    for manager in updated_managers:
        manager["enable"] = False

    for system in embedded_systems:
        if system.get("enable"):
            if manager_id := system_manager_map.get(system["id"]):
                for manager in updated_managers:
                    if manager["id"] == manager_id:
                        manager["enable"] = True
                        break

    return updated_managers
