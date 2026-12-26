"""DeviceInfo/ChildDeviceInfo builders, Redfish correlation, and DeviceRegistry helpers."""
from __future__ import annotations

from collections.abc import Iterable, Mapping
import inspect
import logging
from typing import Any

try:
    import annotationlib  # Python 3.14+ PEP 649/749

    _SIGNATURE_KWARGS: dict[str, Any] = {
        "annotation_format": annotationlib.Format.STRING
    }
except ImportError:
    _SIGNATURE_KWARGS = {}

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo

try:
    from homeassistant.helpers.device_registry import ChildDeviceInfo
except ImportError:
    ChildDeviceInfo = None  # type: ignore[assignment,misc]

from .connectors.models import (
    DriveReading,
    FanReading,
    ManagerInfo,
    MemoryReading,
    PCIeDeviceReading,
    PSUReading,
    ProcessorReading,
    SystemInfo,
)
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


# ------------------------------------------------------------------
# Python 3.14 PEP 649 Safe Signature Inspection
# ------------------------------------------------------------------


def safe_signature_params(func: Any) -> Mapping[str, inspect.Parameter]:
    """Inspect callable parameters without evaluating PEP 649 lazy annotations (Python 3.14+)."""
    try:
        return inspect.signature(func, **_SIGNATURE_KWARGS).parameters
    except Exception:
        pass

    try:
        target = inspect.unwrap(func)
    except Exception:
        target = func

    is_bound = inspect.ismethod(target)
    raw_fn = getattr(target, "__func__", target)
    if not inspect.isfunction(raw_fn) and hasattr(target, "__call__"):
        is_bound = True
        raw_fn = getattr(target.__call__, "__func__", target.__call__)

    code = getattr(raw_fn, "__code__", None)
    if code is None:
        return {}

    posonly_end = code.co_posonlyargcount
    pos_end = code.co_argcount
    kwonly_end = pos_end + code.co_kwonlyargcount
    varnames = code.co_varnames
    start_idx = 1 if is_bound and pos_end > 0 else 0

    params: dict[str, inspect.Parameter] = {}
    for idx in range(start_idx, pos_end):
        kind = (
            inspect.Parameter.POSITIONAL_ONLY
            if idx < posonly_end
            else inspect.Parameter.POSITIONAL_OR_KEYWORD
        )
        name = varnames[idx]
        params[name] = inspect.Parameter(name, kind)

    for idx in range(pos_end, kwonly_end):
        name = varnames[idx]
        params[name] = inspect.Parameter(name, inspect.Parameter.KEYWORD_ONLY)

    var_idx = kwonly_end
    if code.co_flags & inspect.CO_VARARGS:
        name = varnames[var_idx]
        params[name] = inspect.Parameter(name, inspect.Parameter.VAR_POSITIONAL)
        var_idx += 1
    if code.co_flags & inspect.CO_VARKEYWORDS:
        name = varnames[var_idx]
        params[name] = inspect.Parameter(name, inspect.Parameter.VAR_KEYWORD)

    return params


# ------------------------------------------------------------------
# Canonical Device Identifiers
# ------------------------------------------------------------------


def system_device_identifier(service_tag: str, system_id: str) -> tuple[str, str]:
    """Return the canonical Device Registry identifier tuple for a System.Embedded."""
    return (DOMAIN, f"{service_tag}_{system_id}")


def manager_device_identifier(service_tag: str, manager_id: str) -> tuple[str, str]:
    """Return the canonical Device Registry identifier tuple for an iDRAC Controller."""
    return (DOMAIN, f"{service_tag}_{manager_id}")


def fan_device_identifier(
    service_tag: str, chassis_id: str, fan_id: str
) -> tuple[str, str]:
    """Return the canonical standalone Device Registry identifier for a Chassis Cooling Fan."""
    return (DOMAIN, f"{service_tag}_chassis_{chassis_id}_fan_{fan_id}")


def psu_device_identifier(
    service_tag: str, chassis_id: str, psu_id: str
) -> tuple[str, str]:
    """Return the canonical standalone Device Registry identifier for a Chassis PSU."""
    return (DOMAIN, f"{service_tag}_chassis_{chassis_id}_psu_{psu_id}")


# ------------------------------------------------------------------
# Redfish Topological Correlation (ManagedBy, CooledBy, PoweredBy)
# ------------------------------------------------------------------


def correlate_manager_for_system(
    sys_info: SystemInfo,
    available_manager_ids: Iterable[str],
) -> str | None:
    """Resolve the manager_id managing `sys_info` via Links.ManagedBy or Dell naming fallback."""
    mgr_list = list(available_manager_ids)
    if not mgr_list:
        return None
    mgr_set = set(mgr_list)

    # 1. Authoritative Redfish ComputerSystem.Links.ManagedBy reference
    for mgr_id in sys_info.managed_by:
        if mgr_id in mgr_set:
            return mgr_id

    # 2. Dell naming convention fallback (System.Embedded.1 -> iDRAC.Embedded.1)
    parts = sys_info.id.split(".")
    if len(parts) >= 3:
        candidate = f"iDRAC.{parts[1]}.{parts[2]}"
        if candidate in mgr_set:
            return candidate

    replaced = sys_info.id.replace("System", "iDRAC")
    if replaced in mgr_set:
        return replaced

    # 3. Single-controller server fallback
    if len(mgr_list) == 1:
        return mgr_list[0]

    return None


def resolve_served_systems_for_fan(
    fan_id: str,
    chassis_id: str,
    systems_info: Mapping[str, SystemInfo],
) -> tuple[str, ...]:
    """Resolve which active Embedded System(s) a Cooling Fan cools via Links.CooledBy or Chassis."""
    explicit = [sid for sid, info in systems_info.items() if fan_id in info.cooled_by]
    if explicit:
        return tuple(explicit)
    return tuple(
        sid for sid, info in systems_info.items() if (info.chassis_id or sid) == chassis_id
    )


def resolve_served_systems_for_psu(
    psu_id: str,
    chassis_id: str,
    systems_info: Mapping[str, SystemInfo],
) -> tuple[str, ...]:
    """Resolve which active Embedded System(s) a PSU powers via Links.PoweredBy or Chassis."""
    explicit = [sid for sid, info in systems_info.items() if psu_id in info.powered_by]
    if explicit:
        return tuple(explicit)
    return tuple(
        sid for sid, info in systems_info.items() if (info.chassis_id or sid) == chassis_id
    )


# ------------------------------------------------------------------
# DeviceInfo & ChildDeviceInfo Builders
# ------------------------------------------------------------------


def _via_kwargs(
    *,
    via_device_id: str | None,
    via_identifier: tuple[str, str] | None,
    supports_via_device_id: bool,
) -> dict[str, Any]:
    if supports_via_device_id and via_device_id is not None:
        return {"via_device_id": via_device_id}
    if not supports_via_device_id and via_identifier is not None:
        return {"via_device": via_identifier}
    return {}


def build_system_device_info(
    service_tag: str,
    system_id: str,
    sys_info: SystemInfo,
    *,
    configuration_url: str | None = None,
    via_manager_device_id: str | None = None,
    via_manager_identifier: tuple[str, str] | None = None,
    supports_via_device_id: bool = False,
) -> DeviceInfo:
    """Build DeviceInfo for a System.Embedded server device, linked via its iDRAC Controller."""
    display_name = sys_info.name or f"{system_id} ({service_tag})"
    return DeviceInfo(
        identifiers={system_device_identifier(service_tag, system_id)},
        name=display_name,
        manufacturer=sys_info.manufacturer or "Dell Inc.",
        model=sys_info.model,
        sw_version=sys_info.bios_version,
        serial_number=service_tag,
        configuration_url=configuration_url,
        **_via_kwargs(
            via_device_id=via_manager_device_id,
            via_identifier=via_manager_identifier,
            supports_via_device_id=supports_via_device_id,
        ),
    )


def build_manager_device_info(
    service_tag: str,
    manager_id: str,
    mgr_info: ManagerInfo,
    *,
    idrac_version_label: str,
    configuration_url: str | None = None,
) -> DeviceInfo:
    """Build DeviceInfo for a root iDRAC Controller device."""
    raw_name = (mgr_info.name or "").strip()
    if not raw_name or raw_name.lower() == "manager":
        display_name = f"iDRAC ({manager_id} - {service_tag})"
    else:
        display_name = f"{raw_name} ({manager_id})"

    return DeviceInfo(
        identifiers={manager_device_identifier(service_tag, manager_id)},
        name=display_name,
        manufacturer=mgr_info.manufacturer or "Dell Inc.",
        model=mgr_info.model or idrac_version_label.upper(),
        sw_version=mgr_info.firmware_version,
        serial_number=service_tag,
        configuration_url=configuration_url,
    )


def _build_subdevice_info(
    identifiers: set[tuple[str, str]],
    short_name: str,
    *,
    parent_device_id: str | None = None,
    **fallback_device_kwargs: Any,
) -> Any:
    """Return native ChildDeviceInfo (HA 2026.11+) when parent_device_id is available, else DeviceInfo."""
    if ChildDeviceInfo is not None and parent_device_id is not None:
        return ChildDeviceInfo(
            identifiers=identifiers,
            name=short_name,
            parent_device_id=parent_device_id,
        )
    return DeviceInfo(
        identifiers=identifiers,
        name=short_name,
        **fallback_device_kwargs,
    )


def build_cpu_device_info(
    service_tag: str,
    system_id: str,
    cpu: ProcessorReading,
    *,
    parent_device_id: str | None = None,
) -> Any:
    """Build ChildDeviceInfo (or DeviceInfo fallback) for a CPU under System.Embedded."""
    label = cpu.socket or cpu.name or cpu.id
    return _build_subdevice_info(
        {(DOMAIN, f"{service_tag}_{system_id}_cpu_{cpu.id}")},
        label,
        parent_device_id=parent_device_id,
        manufacturer=cpu.manufacturer,
        model=cpu.model,
    )


def build_memory_device_info(
    service_tag: str,
    system_id: str,
    dimm: MemoryReading,
    *,
    parent_device_id: str | None = None,
) -> Any:
    """Build ChildDeviceInfo (or DeviceInfo fallback) for a RAM DIMM under System.Embedded."""
    model_parts = [p for p in (dimm.memory_device_type, dimm.part_number) if p]
    return _build_subdevice_info(
        {(DOMAIN, f"{service_tag}_{system_id}_ram_{dimm.id}")},
        dimm.name,
        parent_device_id=parent_device_id,
        manufacturer=dimm.manufacturer,
        model=" ".join(model_parts) if model_parts else None,
        serial_number=dimm.serial_number,
    )


def build_drive_device_info(
    service_tag: str,
    system_id: str,
    drive: DriveReading,
    *,
    parent_device_id: str | None = None,
) -> Any:
    """Build ChildDeviceInfo (or DeviceInfo fallback) for a Disk under System.Embedded."""
    type_tag = " ".join(p for p in (drive.protocol, drive.media_type) if p)
    model_str = (
        f"{drive.model} ({type_tag})"
        if drive.model and type_tag
        else (drive.model or type_tag or None)
    )
    return _build_subdevice_info(
        {(DOMAIN, f"{service_tag}_{system_id}_disk_{drive.id}")},
        drive.name,
        parent_device_id=parent_device_id,
        manufacturer=drive.manufacturer,
        model=model_str,
        serial_number=drive.serial_number,
        sw_version=drive.revision,
    )


def build_pcie_device_info(
    service_tag: str,
    system_id: str,
    pcie: PCIeDeviceReading,
    *,
    parent_device_id: str | None = None,
) -> Any:
    """Build ChildDeviceInfo (or DeviceInfo fallback) for a PCIe device under System.Embedded."""
    suffix = "" if pcie.id in pcie.name else f" [{pcie.id}]"
    return _build_subdevice_info(
        {(DOMAIN, f"{service_tag}_{system_id}_pcie_{pcie.id}")},
        f"{pcie.name}{suffix}",
        parent_device_id=parent_device_id,
        manufacturer=pcie.manufacturer,
        model=pcie.model or pcie.part_number or pcie.description,
        serial_number=pcie.serial_number,
        sw_version=pcie.firmware_version,
    )


def build_fan_device_info(
    service_tag: str,
    chassis_id: str,
    fan_id: str,
    fan: FanReading | None,
    *,
    prefix_label: str,
    via_system_device_id: str | None = None,
    via_system_identifier: tuple[str, str] | None = None,
    supports_via_device_id: bool = False,
) -> DeviceInfo:
    """Build DeviceInfo for a standalone Chassis Cooling Fan correlated via CooledBy."""
    fan_label = (fan.name if fan and fan.name else fan_id).strip()
    return DeviceInfo(
        identifiers={fan_device_identifier(service_tag, chassis_id, fan_id)},
        name=f"{prefix_label} - {fan_label}",
        manufacturer=(fan.manufacturer if fan else None) or "Dell Inc.",
        model=(fan.model or fan.part_number if fan else None) or "Cooling Fan",
        serial_number=fan.serial_number if fan else None,
        **_via_kwargs(
            via_device_id=via_system_device_id,
            via_identifier=via_system_identifier,
            supports_via_device_id=supports_via_device_id,
        ),
    )


def build_psu_device_info(
    service_tag: str,
    chassis_id: str,
    psu_id: str,
    psu: PSUReading | None,
    *,
    prefix_label: str,
    via_system_device_id: str | None = None,
    via_system_identifier: tuple[str, str] | None = None,
    supports_via_device_id: bool = False,
) -> DeviceInfo:
    """Build DeviceInfo for a standalone Chassis PSU correlated via PoweredBy."""
    psu_label = (psu.name if psu and psu.name else psu_id).strip()
    return DeviceInfo(
        identifiers={psu_device_identifier(service_tag, chassis_id, psu_id)},
        name=f"{prefix_label} - {psu_label}",
        manufacturer=(psu.manufacturer if psu else None) or "Dell Inc.",
        model=(psu.model or psu.part_number if psu else None) or "Power Supply Unit",
        serial_number=psu.serial_number if psu else None,
        sw_version=psu.firmware_version if psu else None,
        **_via_kwargs(
            via_device_id=via_system_device_id,
            via_identifier=via_system_identifier,
            supports_via_device_id=supports_via_device_id,
        ),
    )


# ------------------------------------------------------------------
# DeviceRegistry & EntityRegistry Helpers
# ------------------------------------------------------------------


def register_device_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    device_info: Any,
) -> str | None:
    """Pre-register a DeviceEntry so children and via_device links can reference its ID."""
    dev_reg = dr.async_get(hass)
    if hasattr(dev_reg, "async_get_or_create_from_info") and not isinstance(device_info, dict):
        try:
            entry = dev_reg.async_get_or_create_from_info(
                config_entry_id=config_entry.entry_id,
                device_info=device_info,
            )
            return entry.id
        except Exception as err:
            _LOGGER.debug("Could not pre-register device via from_info: %s", err)

    info_dict = (
        device_info.as_dict()
        if hasattr(device_info, "as_dict")
        else dict(device_info)
    )
    try:
        entry = dev_reg.async_get_or_create(
            config_entry_id=config_entry.entry_id,
            **info_dict,
        )
        return entry.id
    except Exception as err:
        _LOGGER.debug("Could not pre-register device entry: %s", err)
        return None


def discover_persisted_chassis_unit_ids(
    dev_reg: dr.DeviceRegistry,
    entry_id: str,
    prefix: str,
) -> list[str]:
    """Return unit IDs previously saved in DeviceRegistry matching `prefix` (for powered-off restarts)."""
    unit_ids: list[str] = []
    for dev in dr.async_entries_for_config_entry(dev_reg, entry_id):
        for dom, key in dev.identifiers:
            if dom == DOMAIN and key.startswith(prefix):
                uid = key[len(prefix) :]
                if uid and uid not in unit_ids:
                    unit_ids.append(uid)
    return unit_ids


def cleanup_disabled_hardware_registries(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    disabled_prefixes: list[str],
    desired_via_by_ident: Mapping[str, str | None] | None = None,
) -> None:
    """Remove entities/devices for user-disabled hardware categories and sync `via_device_id`."""
    dev_reg = dr.async_get(hass)
    ent_reg = er.async_get(hass)
    update_dev_params = safe_signature_params(dev_reg.async_update_device)

    if disabled_prefixes:
        for ent in list(er.async_entries_for_config_entry(ent_reg, config_entry.entry_id)):
            uid = ent.unique_id or ""
            if any(uid.startswith(prefix) for prefix in disabled_prefixes):
                ent_reg.async_remove(ent.entity_id)

    for dev in list(dr.async_entries_for_config_entry(dev_reg, config_entry.entry_id)):
        keys = [key for dom, key in dev.identifiers if dom == DOMAIN]
        if not keys:
            continue
        if disabled_prefixes and any(
            key.startswith(prefix) for key in keys for prefix in disabled_prefixes
        ):
            dev_reg.async_remove_device(dev.id)
            continue

        if desired_via_by_ident and "via_device_id" in update_dev_params:
            for key in keys:
                if key in desired_via_by_ident:
                    target_via = desired_via_by_ident[key]
                    if getattr(dev, "via_device_id", None) != target_via:
                        try:
                            dev_reg.async_update_device(dev.id, via_device_id=target_via)
                        except Exception as err:
                            _LOGGER.debug("Could not sync via_device_id for %s: %s", dev.id, err)
                    break
