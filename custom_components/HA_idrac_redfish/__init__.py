"""Home Assistant integration lifecycle for Dell iDRAC Redfish."""
from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .connectors import DiscoveredEndpoint, RedfishApi, create_redfish_api
from .const import CONF_IDRAC_VERSION, DELAY_TIME, DOMAIN, IDRAC_VERSION_AUTO
from .coordinator import (
    ChassisTelemetryCoordinator,
    ChassisUnitRuntimeData,
    HardwareInventoryCoordinator,
    IdracEntryRuntimeData,
    ManagerCoordinator,
    ManagerRuntimeData,
    SubdeviceOptions,
    SystemBootCoordinator,
    SystemRuntimeData,
    SystemStatusCoordinator,
    parse_polling_seconds,
)
from .devices import (
    build_fan_device_info,
    build_manager_device_info,
    build_psu_device_info,
    build_system_device_info,
    cleanup_disabled_hardware_registries,
    correlate_manager_for_system,
    discover_persisted_chassis_unit_ids,
    manager_device_identifier,
    register_device_entry,
    resolve_served_systems_for_fan,
    resolve_served_systems_for_psu,
    safe_signature_params,
    system_device_identifier,
)

_LOGGER = logging.getLogger(__name__)
PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.SELECT,
    Platform.SENSOR,
]


def _resolve_enabled_systems(config_entry: ConfigEntry) -> list[str]:
    info_block = config_entry.data.get("info", {})
    return [
        str(m["id"])
        for m in info_block.get("Members", [])
        if isinstance(m, dict) and m.get("enable", True) and m.get("id")
    ]


def _resolve_enabled_managers(
    config_entry: ConfigEntry,
    discovered_managers: list[DiscoveredEndpoint],
    *,
    any_system_enabled: bool,
) -> list[str]:
    info_block = config_entry.data.get("info", {})
    configured = info_block.get("Managers") or [
        {"id": m.id, "enable": True} for m in discovered_managers
    ]
    enabled: list[str] = []
    for mgr in configured:
        mgr_id = mgr.get("id") if isinstance(mgr, dict) else None
        if not mgr_id:
            continue
        if mgr.get("enable", False) or (any_system_enabled and len(configured) == 1):
            enabled.append(str(mgr_id))
    return enabled


async def async_setup_entry(hass: HomeAssistant, config_entry: ConfigEntry) -> bool:
    """Set up Dell iDRAC Redfish from a flat ConfigEntry."""
    api_data = config_entry.data["authdata"]
    host = api_data.get(CONF_HOST, "")
    username = api_data.get(CONF_USERNAME, "")
    password = api_data.get(CONF_PASSWORD, "")
    idrac_version = api_data.get(CONF_IDRAC_VERSION, IDRAC_VERSION_AUTO)
    polling_seconds = parse_polling_seconds(api_data.get(DELAY_TIME, 30))

    api: RedfishApi | None = None
    try:
        api = await hass.async_add_executor_job(
            create_redfish_api, host, username, password, idrac_version
        )
        discovery = await hass.async_add_executor_job(api.get_redfish_info)
    except Exception as err:
        if api is not None:
            await hass.async_add_executor_job(api.close)
        _LOGGER.error("Failed to connect to iDRAC host %s: %s", host, err)
        raise ConfigEntryNotReady(f"Failed to connect to iDRAC: {err}") from err

    info_block = config_entry.data.get("info", {})
    service_tag = info_block.get("ServiceTag") or discovery.service_tag
    subdevice_options = SubdeviceOptions.from_config_entry(config_entry)
    config_url = api.transport.base_url

    enabled_system_ids = _resolve_enabled_systems(config_entry)
    enabled_manager_ids = _resolve_enabled_managers(
        config_entry,
        discovery.managers,
        any_system_enabled=bool(enabled_system_ids),
    )

    ent_reg = er.async_get(hass)
    persisted_unique_ids = frozenset(
        ent.unique_id
        for ent in er.async_entries_for_config_entry(ent_reg, config_entry.entry_id)
        if ent.unique_id
    )

    runtime = IdracEntryRuntimeData(
        api=api,
        service_tag=service_tag,
        polling_seconds=polling_seconds,
        subdevice_options=subdevice_options,
        persisted_unique_ids=persisted_unique_ids,
    )

    dev_reg = dr.async_get(hass)
    supports_via_device_id = (
        "via_device_id" in safe_signature_params(dev_reg.async_get_or_create)
    )
    chassis_coordinators: dict[str, ChassisTelemetryCoordinator] = {}
    disabled_prefixes: list[str] = []
    desired_via_by_ident: dict[str, str | None] = {}

    try:
        # 1. Initialize iDRAC Controllers first so Systems can reference via_device_id
        for mgr_id in enabled_manager_ids:
            try:
                mgr_coord = ManagerCoordinator(hass, api, mgr_id, polling_seconds)
                await mgr_coord.async_config_entry_first_refresh()
                mgr_reset_actions = await hass.async_add_executor_job(
                    api.get_available_manager_reset_actions, mgr_id
                )
                mgr_device_info = build_manager_device_info(
                    service_tag,
                    mgr_id,
                    mgr_coord.data.info,
                    idrac_version_label=api.version.value,
                    configuration_url=config_url,
                )
                mgr_dev_id = register_device_entry(hass, config_entry, mgr_device_info)

                runtime.managers[mgr_id] = ManagerRuntimeData(
                    manager_id=mgr_id,
                    service_tag=service_tag,
                    device_info=mgr_device_info,
                    coordinator=mgr_coord,
                    device_entry_id=mgr_dev_id,
                    available_reset_actions=mgr_reset_actions,
                )
            except Exception as mgr_err:
                _LOGGER.warning(
                    "Skipping iDRAC Manager device %s due to probe error: %s",
                    mgr_id,
                    mgr_err,
                )

        # 2. Initialize enabled Embedded Systems and their shared coordinators
        for sys_id in enabled_system_ids:
            sys_info = await hass.async_add_executor_job(api.get_system_info, sys_id)
            managing_mgr_id = correlate_manager_for_system(sys_info, runtime.managers.keys())
            managing_mgr = runtime.managers.get(managing_mgr_id) if managing_mgr_id else None
            via_mgr_dev_id = managing_mgr.device_entry_id if managing_mgr else None
            via_mgr_ident = (
                manager_device_identifier(service_tag, managing_mgr.manager_id)
                if managing_mgr
                else None
            )

            sys_prefix = f"{service_tag}_{sys_id}"
            desired_via_by_ident[sys_prefix] = via_mgr_dev_id
            if not subdevice_options.enable_cpus:
                disabled_prefixes.append(f"{sys_prefix}_cpu_")
            if not subdevice_options.enable_memory:
                disabled_prefixes.append(f"{sys_prefix}_ram_")
            if not subdevice_options.enable_disks:
                disabled_prefixes.append(f"{sys_prefix}_disk_")
            if not subdevice_options.enable_pcie:
                disabled_prefixes.append(f"{sys_prefix}_pcie_")

            power_actions = await hass.async_add_executor_job(
                api.get_available_power_actions, sys_id
            )
            sys_device_info = build_system_device_info(
                service_tag,
                sys_id,
                sys_info,
                configuration_url=config_url,
                via_manager_device_id=via_mgr_dev_id,
                via_manager_identifier=via_mgr_ident,
                supports_via_device_id=supports_via_device_id,
            )
            sys_dev_id = register_device_entry(hass, config_entry, sys_device_info)

            chassis_id = sys_info.chassis_id or sys_id
            chassis_coord = chassis_coordinators.get(chassis_id)
            if chassis_coord is None:
                chassis_coord = ChassisTelemetryCoordinator(
                    hass, api, sys_id, chassis_id, polling_seconds
                )
                await chassis_coord.async_config_entry_first_refresh()
                chassis_coordinators[chassis_id] = chassis_coord

            hw_coord: HardwareInventoryCoordinator | None = None
            if subdevice_options.any_system_subdevice_enabled:
                hw_coord = HardwareInventoryCoordinator(
                    hass, api, sys_id, subdevice_options, polling_seconds
                )
                await hw_coord.async_config_entry_first_refresh()

            boot_coord = SystemBootCoordinator(hass, api, sys_id, polling_seconds)
            await boot_coord.async_config_entry_first_refresh()

            status_coord = SystemStatusCoordinator(hass, api, sys_id)
            await status_coord.async_config_entry_first_refresh()

            runtime.systems[sys_id] = SystemRuntimeData(
                system_id=sys_id,
                service_tag=service_tag,
                polling_seconds=polling_seconds,
                system_info=sys_info,
                device_info=sys_device_info,
                device_entry_id=sys_dev_id,
                subdevice_options=subdevice_options,
                available_power_actions=power_actions,
                hardware_coordinator=hw_coord,
                boot_coordinator=boot_coord,
                chassis_coordinator=chassis_coord,
                status_coordinator=status_coord,
            )

        # 3. Initialize standalone Chassis Units (Cooling Fans & PSUs)
        systems_info_map = {sid: srt.system_info for sid, srt in runtime.systems.items()}
        for chassis_id, chassis_coord in chassis_coordinators.items():
            snap = chassis_coord.data
            ch_unit = ChassisUnitRuntimeData(
                chassis_id=chassis_id,
                service_tag=service_tag,
                coordinator=chassis_coord,
            )
            if not subdevice_options.enable_fans:
                disabled_prefixes.append(f"{service_tag}_chassis_{chassis_id}_fan_")
            else:
                fan_prefix = f"{service_tag}_chassis_{chassis_id}_fan_"
                fan_ids = list(snap.thermal.fans.keys()) if snap else []
                for fid in discover_persisted_chassis_unit_ids(
                    dev_reg, config_entry.entry_id, fan_prefix
                ):
                    if fid not in fan_ids:
                        fan_ids.append(fid)

                for fan_id in fan_ids:
                    fan_reading = snap.thermal.fans.get(fan_id) if snap else None
                    cooled_sys = resolve_served_systems_for_fan(
                        fan_id, chassis_id, systems_info_map
                    )
                    if len(cooled_sys) == 1 and cooled_sys[0] in runtime.systems:
                        sole_sys = runtime.systems[cooled_sys[0]]
                        prefix_lbl = sole_sys.system_info.name or sole_sys.system_id
                        via_sys_id = sole_sys.device_entry_id
                        via_sys_ident = system_device_identifier(service_tag, sole_sys.system_id)
                    else:
                        prefix_lbl = chassis_id
                        via_sys_id = None
                        via_sys_ident = None

                    desired_via_by_ident[f"{fan_prefix}{fan_id}"] = via_sys_id
                    ch_unit.fan_cooled_systems[fan_id] = cooled_sys
                    ch_unit.fan_devices[fan_id] = build_fan_device_info(
                        service_tag,
                        chassis_id,
                        fan_id,
                        fan_reading,
                        prefix_label=prefix_lbl,
                        via_system_device_id=via_sys_id,
                        via_system_identifier=via_sys_ident,
                        supports_via_device_id=supports_via_device_id,
                    )

            if not subdevice_options.enable_psus:
                disabled_prefixes.append(f"{service_tag}_chassis_{chassis_id}_psu_")
            else:
                psu_prefix = f"{service_tag}_chassis_{chassis_id}_psu_"
                psu_ids = list(snap.power.psus.keys()) if snap else []
                for pid in discover_persisted_chassis_unit_ids(
                    dev_reg, config_entry.entry_id, psu_prefix
                ):
                    if pid not in psu_ids:
                        psu_ids.append(pid)

                for psu_id in psu_ids:
                    psu_reading = snap.power.psus.get(psu_id) if snap else None
                    powered_sys = resolve_served_systems_for_psu(
                        psu_id, chassis_id, systems_info_map
                    )
                    if len(powered_sys) == 1 and powered_sys[0] in runtime.systems:
                        sole_sys = runtime.systems[powered_sys[0]]
                        prefix_lbl = sole_sys.system_info.name or sole_sys.system_id
                        via_sys_id = sole_sys.device_entry_id
                        via_sys_ident = system_device_identifier(service_tag, sole_sys.system_id)
                    else:
                        prefix_lbl = chassis_id
                        via_sys_id = None
                        via_sys_ident = None

                    desired_via_by_ident[f"{psu_prefix}{psu_id}"] = via_sys_id
                    ch_unit.psu_powered_systems[psu_id] = powered_sys
                    ch_unit.psu_devices[psu_id] = build_psu_device_info(
                        service_tag,
                        chassis_id,
                        psu_id,
                        psu_reading,
                        prefix_label=prefix_lbl,
                        via_system_device_id=via_sys_id,
                        via_system_identifier=via_sys_ident,
                        supports_via_device_id=supports_via_device_id,
                    )

            runtime.chassis_units[chassis_id] = ch_unit

        cleanup_disabled_hardware_registries(
            hass, config_entry, disabled_prefixes, desired_via_by_ident
        )

        hass.data.setdefault(DOMAIN, {})[config_entry.entry_id] = runtime
        await hass.config_entries.async_forward_entry_setups(config_entry, PLATFORMS)
    except Exception:
        hass.data.get(DOMAIN, {}).pop(config_entry.entry_id, None)
        await hass.async_add_executor_job(api.close)
        raise

    config_entry.async_on_unload(config_entry.add_update_listener(async_reload_entry))
    return True


async def async_unload_entry(hass: HomeAssistant, config_entry: ConfigEntry) -> bool:
    """Unload a config entry and close its single Redfish session."""
    unload_ok = await hass.config_entries.async_unload_platforms(
        config_entry, PLATFORMS
    )
    if unload_ok:
        runtime: IdracEntryRuntimeData = hass.data[DOMAIN].pop(config_entry.entry_id)
        await hass.async_add_executor_job(runtime.api.close)

    return unload_ok


async def async_reload_entry(hass: HomeAssistant, config_entry: ConfigEntry) -> None:
    """Reload a config entry when its data or options change."""
    _LOGGER.debug(
        "Reloading iDRAC %s due to config changes",
        config_entry.data.get("info", {}).get("ServiceTag", config_entry.entry_id),
    )
    await hass.config_entries.async_reload(config_entry.entry_id)
