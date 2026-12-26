"""Generation-neutral BaseRedfishConnector shared across Dell iDRAC generations."""
from __future__ import annotations

import logging
import re
from typing import Any

from .base import RedfishApi
from .models import (
    BootInfo,
    DiscoveredEndpoint,
    DriveReading,
    FanReading,
    ManagerInfo,
    MemoryReading,
    PCIeDeviceReading,
    PSUReading,
    PowerConsumption,
    PowerTelemetry,
    ProcessorReading,
    RedfishCommandError,
    RedfishDiscoveryInfo,
    SSESupportInfo,
    SystemInfo,
    TemperatureReading,
    ThermalTelemetry,
)
from .parsing import (
    extract_health,
    is_absent,
    is_cpu_die_temperature_name,
    is_subresource_uri,
    match_cpu_die_index,
    tail_id,
    to_number,
)
from .transport import (
    FAST_STATUS_LOCK_TIMEOUT,
    FAST_STATUS_TIMEOUT,
    RedfishTransport,
)

_LOGGER = logging.getLogger(__name__)

ROOT_PATH = "/redfish/v1/"
SYSTEMS_PATH = "/redfish/v1/Systems"
MANAGERS_PATH = "/redfish/v1/Managers"
EVENT_SERVICE_PATH = "/redfish/v1/EventService"


class BaseRedfishConnector(RedfishApi):
    """Extensible generation-neutral Redfish baseline implementing modern standard Redfish.

    Peer generation adapters (Idrac7Connector, Idrac8Connector, Idrac9Connector, and
    future generations such as iDRAC10) inherit this baseline and override declarative
    capability flags or protected `_fetch_*` hooks only where their dialect diverges.
    """

    supports_expand: bool = True
    requires_patch_etag: bool = False
    check_chassis_pcie_collection: bool = True

    def __init__(self, transport: RedfishTransport) -> None:
        super().__init__(transport)
        self._chassis_id_cache: dict[str, str] = {}

    # ------------------------------------------------------------------
    # Path & Collection Helpers
    # ------------------------------------------------------------------

    def _system_path(self, system_id: str) -> str:
        return f"{SYSTEMS_PATH}/{system_id}"

    def _manager_path(self, manager_id: str) -> str:
        return f"{MANAGERS_PATH}/{manager_id}"

    def _resolve_chassis_id(self, system_id: str) -> str:
        """Resolve and cache the Redfish Chassis ID linked to an Embedded System."""
        cached = self._chassis_id_cache.get(system_id)
        if cached:
            return cached

        sys_data = self._transport.get_json(self._system_path(system_id))
        links = sys_data.get("Links")
        if isinstance(links, dict):
            for item in links.get("Chassis") or []:
                if isinstance(item, dict) and is_subresource_uri(item.get("@odata.id")):
                    chassis_id = tail_id(str(item["@odata.id"]))
                    self._chassis_id_cache[system_id] = chassis_id
                    return chassis_id

        self._chassis_id_cache[system_id] = system_id
        return system_id

    def _chassis_path(self, system_id: str) -> str:
        return f"/redfish/v1/Chassis/{self._resolve_chassis_id(system_id)}"

    def _parse_collection_endpoints(self, collection_path: str) -> list[DiscoveredEndpoint]:
        data = self._transport.get_json(collection_path)
        endpoints: list[DiscoveredEndpoint] = []
        for elm in data.get("Members") or []:
            if not isinstance(elm, dict):
                continue
            odata_id = elm.get("@odata.id")
            if not odata_id:
                continue
            odata_str = str(odata_id)
            endpoints.append(
                DiscoveredEndpoint(
                    id=tail_id(odata_str),
                    odata_id=odata_str,
                    enabled=False,
                )
            )
        return endpoints

    def _fetch_collection_items(
        self, collection_path: str, *, use_expand: bool | None = None
    ) -> list[dict[str, Any]]:
        """Fetch all member objects from a Redfish collection, optionally using $expand."""
        expand = self.supports_expand if use_expand is None else use_expand
        data: dict[str, Any] = {}
        if expand:
            data = self._transport.get_json(f"{collection_path}?$expand=*($levels=1)")
        if not data:
            data = self._transport.get_json(collection_path)

        items: list[dict[str, Any]] = []
        for member in data.get("Members") or []:
            if not isinstance(member, dict):
                continue
            if any(not k.startswith("@odata.") for k in member):
                items.append(member)
            elif is_subresource_uri(member.get("@odata.id")):
                sub = self._transport.get_json(str(member["@odata.id"]))
                if sub:
                    items.append(sub)
        return items

    def _read_environment_metrics(
        self, data: dict[str, Any]
    ) -> tuple[float | int | None, float | int | None]:
        """Extract (temperature_celsius, power_watts) from inline fields or EnvironmentMetrics."""
        t_raw = data.get("TemperatureCelsius")
        p_raw = data.get("PowerWatts")
        temp = to_number(t_raw.get("Reading") if isinstance(t_raw, dict) else t_raw)
        power = to_number(p_raw.get("Reading") if isinstance(p_raw, dict) else p_raw)

        env_ref = data.get("EnvironmentMetrics")
        if (
            (temp is None or power is None)
            and isinstance(env_ref, dict)
            and is_subresource_uri(env_ref.get("@odata.id"))
        ):
            env_data = self._transport.get_json(str(env_ref["@odata.id"]))
            if temp is None:
                t_obj = env_data.get("TemperatureCelsius")
                temp = to_number(t_obj.get("Reading") if isinstance(t_obj, dict) else t_obj)
            if power is None:
                p_obj = env_data.get("PowerWatts")
                power = to_number(p_obj.get("Reading") if isinstance(p_obj, dict) else p_obj)

        return temp, power

    # ------------------------------------------------------------------
    # Discovery & Static Identity
    # ------------------------------------------------------------------

    def get_redfish_info(self) -> RedfishDiscoveryInfo:
        root_data = self._transport.get_json(ROOT_PATH)
        redfish_version = str(root_data.get("RedfishVersion", "unknown"))
        systems = self.get_embedded_systems()
        managers = self.get_embedded_managers()

        oem_dell = (root_data.get("Oem") or {}).get("Dell") or {}
        service_tag = oem_dell.get("ServiceTag") or self._fallback_service_tag(systems)

        return RedfishDiscoveryInfo(
            service_tag=str(service_tag),
            detected_version=self.version,
            redfish_version=redfish_version,
            systems=systems,
            managers=managers,
        )

    def _fallback_service_tag(self, systems: list[DiscoveredEndpoint] | None = None) -> str:
        discovered = systems if systems is not None else self.get_embedded_systems()
        for system in discovered:
            sys_data = self._transport.get_json(self._system_path(system.id))
            tag = sys_data.get("SKU") or sys_data.get("SerialNumber")
            if tag:
                return str(tag)
            chassis_data = self._transport.get_json(self._chassis_path(system.id))
            c_tag = chassis_data.get("SKU") or chassis_data.get("SerialNumber")
            if c_tag:
                return str(c_tag)
        raise KeyError("Unable to find Dell ServiceTag in Redfish root, Systems, or Chassis")

    def get_service_tag(self) -> str:
        root_data = self._transport.get_json(ROOT_PATH)
        oem_dell = (root_data.get("Oem") or {}).get("Dell") or {}
        service_tag = oem_dell.get("ServiceTag")
        return str(service_tag) if service_tag else self._fallback_service_tag()

    def get_embedded_systems(self) -> list[DiscoveredEndpoint]:
        return self._parse_collection_endpoints(SYSTEMS_PATH)

    def get_embedded_managers(self) -> list[DiscoveredEndpoint]:
        return self._parse_collection_endpoints(MANAGERS_PATH)

    def get_system_info(self, system_id: str) -> SystemInfo:
        data = self._transport.get_json(self._system_path(system_id))
        info = SystemInfo.from_redfish(system_id, data)
        if info.chassis_id:
            self._chassis_id_cache[system_id] = info.chassis_id
        return info

    def get_manager_info(self, manager_id: str) -> ManagerInfo:
        data = self._transport.get_json(self._manager_path(manager_id))
        return ManagerInfo.from_redfish(manager_id, data)

    # ------------------------------------------------------------------
    # System State & Health
    # ------------------------------------------------------------------

    def get_power_state(self, system_id: str) -> str | None:
        data = self._transport.get_json(self._system_path(system_id))
        state = data.get("PowerState")
        return str(state) if state is not None else None

    def get_health_status(self, system_id: str) -> str | None:
        data = self._transport.get_json(self._system_path(system_id))
        return extract_health(data)

    def get_system_status(self, system_id: str) -> tuple[str | None, str | None]:
        """Fetch PowerState and rollup Health together in a single bounded GET /Systems/{id}."""
        try:
            data = self._transport.get_json(
                self._system_path(system_id),
                timeout=FAST_STATUS_TIMEOUT,
                max_retry=0,
                lock_timeout=FAST_STATUS_LOCK_TIMEOUT,
            )
        except TypeError:
            data = self._transport.get_json(self._system_path(system_id))
        state = data.get("PowerState")
        power_state = str(state) if state is not None else None
        return power_state, extract_health(data)

    # ------------------------------------------------------------------
    # Chassis Telemetry (Combined Thermal & Combined Power)
    # ------------------------------------------------------------------

    def _parse_inline_thermal(self, thermal_data: dict[str, Any]) -> ThermalTelemetry:
        """Parse inline Fans and Temperatures from a single /Thermal document."""
        fans: dict[str, FanReading] = {}
        for idx, fan_item in enumerate(thermal_data.get("Fans") or []):
            if not isinstance(fan_item, dict) or is_absent(fan_item):
                continue
            if any(
                k in fan_item
                for k in ("Reading", "ReadingRPM", "FanName", "Name", "MemberId", "Id", "Status")
            ):
                fan = FanReading.from_redfish(fan_item, idx=idx)
                fans[fan.id] = fan

        temperatures: dict[str, TemperatureReading] = {}
        for idx, temp_item in enumerate(thermal_data.get("Temperatures") or []):
            if not isinstance(temp_item, dict):
                continue
            if "Name" in temp_item and "ReadingCelsius" in temp_item:
                temp = TemperatureReading.from_redfish(temp_item, idx=idx)
                temperatures[temp.name] = temp

        return ThermalTelemetry(fans=fans, temperatures=temperatures)

    def _fetch_thermal_telemetry(
        self, system_id: str, chassis_path: str
    ) -> ThermalTelemetry:
        """Overridable hook: default modern Redfish reads inline /Thermal in 1 GET."""
        thermal_data = self._transport.get_json(f"{chassis_path}/Thermal")
        return self._parse_inline_thermal(thermal_data)

    def get_thermal_telemetry(self, system_id: str) -> ThermalTelemetry:
        return self._fetch_thermal_telemetry(system_id, self._chassis_path(system_id))

    def _parse_inline_power(self, power_data: dict[str, Any]) -> PowerTelemetry:
        """Parse inline PowerControl and PowerSupplies from a single /Power document."""
        consumption = PowerConsumption()
        power_control = power_data.get("PowerControl")
        if isinstance(power_control, list) and power_control and isinstance(power_control[0], dict):
            consumption = PowerConsumption.from_redfish(power_control[0])
        elif isinstance(power_control, dict):
            consumption = PowerConsumption.from_redfish(power_control)

        psus: dict[str, PSUReading] = {}
        for idx, psu_item in enumerate(power_data.get("PowerSupplies") or []):
            if not isinstance(psu_item, dict) or is_absent(psu_item):
                continue
            if any(
                k in psu_item
                for k in (
                    "LineInputVoltage",
                    "PowerCapacityWatts",
                    "CapacityWatts",
                    "Name",
                    "MemberId",
                    "Id",
                    "Status",
                )
            ):
                psu = PSUReading.from_redfish(psu_item, idx=idx)
                psus[psu.id] = psu

        return PowerTelemetry(consumption=consumption, psus=psus)

    def _fetch_power_telemetry(
        self, system_id: str, chassis_path: str
    ) -> PowerTelemetry:
        """Overridable hook: default modern Redfish reads inline /Power in 1 GET."""
        power_data = self._transport.get_json(f"{chassis_path}/Power")
        return self._parse_inline_power(power_data)

    def get_power_telemetry(self, system_id: str) -> PowerTelemetry:
        return self._fetch_power_telemetry(system_id, self._chassis_path(system_id))

    # ------------------------------------------------------------------
    # Populated Sub-Devices (CPUs, RAM DIMMs, Physical Drives, PCIe Devices)
    # ------------------------------------------------------------------

    @staticmethod
    def _match_cpu_thermal_temp(
        cpu_id: str,
        socket: str | None,
        temperatures: dict[str, TemperatureReading],
    ) -> float | int | None:
        """Correlate CPU.Socket.N strictly with CPU die sensors like 'CPU1 Temp'."""
        if not temperatures:
            return None
        match = re.search(r"(\d+)", socket or cpu_id)
        if not match:
            return None
        idx_num = int(match.group(1))
        for name, reading in temperatures.items():
            if match_cpu_die_index(name) == idx_num and reading.reading_celsius is not None:
                return reading.reading_celsius
        return None

    def get_processors(self, system_id: str) -> dict[str, ProcessorReading]:
        items = self._fetch_collection_items(f"{self._system_path(system_id)}/Processors")
        if not items:
            return {}

        thermal_temps: dict[str, TemperatureReading] | None = None
        processors: dict[str, ProcessorReading] = {}

        for idx, data in enumerate(items):
            if is_absent(data):
                continue
            temp_c, power_w = self._read_environment_metrics(data)
            parsed = ProcessorReading.from_redfish(
                data, idx=idx, temperature_celsius=temp_c, power_watts=power_w
            )
            if parsed is None:
                continue
            if parsed.temperature_celsius is None:
                if thermal_temps is None:
                    thermal_temps = self.get_thermal_telemetry(system_id).temperatures
                die_temp = self._match_cpu_thermal_temp(parsed.id, parsed.socket, thermal_temps)
                if die_temp is not None:
                    parsed = ProcessorReading.from_redfish(
                        data, idx=idx, temperature_celsius=die_temp, power_watts=power_w
                    )
                    if parsed is None:
                        continue
            processors[parsed.id] = parsed
        return processors

    def get_memory_modules(self, system_id: str) -> dict[str, MemoryReading]:
        items = self._fetch_collection_items(f"{self._system_path(system_id)}/Memory")
        modules: dict[str, MemoryReading] = {}
        for idx, data in enumerate(items):
            if is_absent(data):
                continue
            temp_c, power_w = self._read_environment_metrics(data)
            parsed = MemoryReading.from_redfish(
                data, idx=idx, temperature_celsius=temp_c, power_watts=power_w
            )
            if parsed is not None:
                modules[parsed.id] = parsed
        return modules

    def _read_drives_from_simple_storage(self, system_id: str) -> dict[str, DriveReading]:
        """Protected helper for reading drives from legacy Redfish 1.0 SimpleStorage."""
        controllers = self._fetch_collection_items(
            f"{self._system_path(system_id)}/SimpleStorage", use_expand=False
        )
        drives: dict[str, DriveReading] = {}
        for ctrl in controllers:
            odata_id = ctrl.get("@odata.id")
            ctrl_id = str(
                ctrl.get("Id")
                or (tail_id(str(odata_id)) if is_subresource_uri(odata_id) else "Storage")
            )
            for idx, dev in enumerate(ctrl.get("Devices") or []):
                if not isinstance(dev, dict):
                    continue
                parsed = DriveReading.from_simple_storage(dev, controller_id=ctrl_id, idx=idx)
                if parsed is not None:
                    drives[parsed.id] = parsed
        return drives

    def _read_drives_from_storage(self, system_id: str) -> dict[str, DriveReading]:
        """Protected helper for reading physical drives from Redfish Storage -> Drives."""
        controllers = self._fetch_collection_items(f"{self._system_path(system_id)}/Storage")
        drives: dict[str, DriveReading] = {}
        seen_uris: set[str] = set()

        for ctrl in controllers:
            ctrl_odata = ctrl.get("@odata.id")
            ctrl_id = str(
                ctrl.get("Id")
                or (tail_id(str(ctrl_odata)) if is_subresource_uri(ctrl_odata) else "Storage")
            )
            for idx, drv_ref in enumerate(ctrl.get("Drives") or []):
                if not isinstance(drv_ref, dict):
                    continue
                if any(not k.startswith("@odata.") for k in drv_ref):
                    drv = drv_ref
                else:
                    uri = drv_ref.get("@odata.id")
                    if not is_subresource_uri(uri) or str(uri) in seen_uris:
                        continue
                    seen_uris.add(str(uri))
                    drv = self._transport.get_json(str(uri))

                if not drv or is_absent(drv):
                    continue
                temp_c, power_w = self._read_environment_metrics(drv)
                parsed = DriveReading.from_redfish(
                    drv,
                    controller_id=ctrl_id,
                    idx=idx,
                    temperature_celsius=temp_c,
                    power_watts=power_w,
                )
                if parsed is not None:
                    drives[parsed.id] = parsed
        return drives

    def _fetch_storage_drives(self, system_id: str) -> dict[str, DriveReading]:
        """Overridable hook: default modern Redfish reads /Storage -> Drives."""
        return self._read_drives_from_storage(system_id)

    def get_storage_drives(self, system_id: str) -> dict[str, DriveReading]:
        return self._fetch_storage_drives(system_id)

    def _fetch_pcie_devices(self, system_id: str) -> dict[str, PCIeDeviceReading]:
        """Overridable hook: reads /Chassis/{id}/PCIeDevices (if supported) or ComputerSystem links."""
        devices: dict[str, PCIeDeviceReading] = {}

        if self.check_chassis_pcie_collection:
            chassis = self._chassis_path(system_id)
            for idx, item in enumerate(self._fetch_collection_items(f"{chassis}/PCIeDevices")):
                if is_absent(item):
                    continue
                temp_c, power_w = self._read_environment_metrics(item)
                parsed = PCIeDeviceReading.from_redfish(
                    item, idx=idx, temperature_celsius=temp_c, power_watts=power_w
                )
                if parsed is not None:
                    devices[parsed.id] = parsed
            if devices:
                return devices

        sys_data = self._transport.get_json(self._system_path(system_id))
        seen: set[str] = set()
        for idx, ref in enumerate(sys_data.get("PCIeDevices") or []):
            if not isinstance(ref, dict):
                continue
            if any(not k.startswith("@odata.") for k in ref):
                item = ref
            else:
                uri = ref.get("@odata.id")
                if not is_subresource_uri(uri) or str(uri) in seen:
                    continue
                seen.add(str(uri))
                item = self._transport.get_json(str(uri))
            if not item or is_absent(item):
                continue
            temp_c, power_w = self._read_environment_metrics(item)
            parsed = PCIeDeviceReading.from_redfish(
                item, idx=idx, temperature_celsius=temp_c, power_watts=power_w
            )
            if parsed is not None:
                devices[parsed.id] = parsed

        return devices

    def get_pcie_devices(self, system_id: str) -> dict[str, PCIeDeviceReading]:
        return self._fetch_pcie_devices(system_id)

    # ------------------------------------------------------------------
    # Commands: Power Actions, Boot Override & Manager Reset
    # ------------------------------------------------------------------

    def _extract_reset_actions(
        self, resource_data: dict[str, Any], action_key: str
    ) -> tuple[list[str], str | None]:
        """Auto-detect allowable ResetType values and target URI (no hardcoded fallback)."""
        actions = resource_data.get("Actions")
        if not isinstance(actions, dict):
            return [], None

        reset_block = actions.get(action_key)
        if not isinstance(reset_block, dict):
            return [], None

        target_uri = reset_block.get("target")
        target_str = str(target_uri) if is_subresource_uri(target_uri) else None

        inline_allowable = reset_block.get("ResetType@Redfish.AllowableValues")
        if isinstance(inline_allowable, list) and inline_allowable:
            return [str(val) for val in inline_allowable if val is not None], target_str

        action_info_uri = reset_block.get("@Redfish.ActionInfo")
        if is_subresource_uri(action_info_uri):
            info_data = self._transport.get_json(str(action_info_uri))
            for param in info_data.get("Parameters") or []:
                if isinstance(param, dict) and param.get("Name") == "ResetType":
                    values = param.get("AllowableValues")
                    if isinstance(values, list):
                        return [str(val) for val in values if val is not None], target_str

        return [], target_str

    def get_available_power_actions(self, system_id: str) -> list[str]:
        data = self._transport.get_json(self._system_path(system_id))
        allowable, _ = self._extract_reset_actions(data, "#ComputerSystem.Reset")
        return allowable

    def trigger_power_action(self, system_id: str, action: str) -> None:
        data = self._transport.get_json(self._system_path(system_id))
        _, target_uri = self._extract_reset_actions(data, "#ComputerSystem.Reset")
        path = target_uri or f"{self._system_path(system_id)}/Actions/ComputerSystem.Reset"
        self._transport.post_action(path, body={"ResetType": action})

    def get_available_manager_reset_actions(self, manager_id: str) -> list[str]:
        data = self._transport.get_json(self._manager_path(manager_id))
        allowable, _ = self._extract_reset_actions(data, "#Manager.Reset")
        return allowable

    def trigger_manager_reset(
        self, manager_id: str, reset_type: str = "GracefulRestart"
    ) -> None:
        data = self._transport.get_json(self._manager_path(manager_id))
        _, target_uri = self._extract_reset_actions(data, "#Manager.Reset")
        path = target_uri or f"{self._manager_path(manager_id)}/Actions/Manager.Reset"
        self._transport.post_action(path, body={"ResetType": reset_type})

    def get_boot_info(self, system_id: str) -> BootInfo:
        data = self._transport.get_json(self._system_path(system_id))
        boot = data.get("Boot") or {}
        if not isinstance(boot, dict):
            return BootInfo()

        allowable = boot.get("BootSourceOverrideTarget@Redfish.AllowableValues") or []
        return BootInfo(
            target=boot.get("BootSourceOverrideTarget"),
            enabled=boot.get("BootSourceOverrideEnabled"),
            mode=boot.get("BootSourceOverrideMode"),
            allowable_targets=[str(v) for v in allowable if v is not None],
        )

    def _build_boot_patch_payload(
        self, target: str, enabled: str, mode: str | None
    ) -> dict[str, Any]:
        """Overridable hook to construct the Boot PATCH dictionary."""
        boot_payload: dict[str, Any] = {
            "BootSourceOverrideTarget": target,
            "BootSourceOverrideEnabled": enabled,
        }
        if mode is not None:
            boot_payload["BootSourceOverrideMode"] = mode
        return {"Boot": boot_payload}

    def set_next_boot_device(
        self,
        system_id: str,
        target: str,
        enabled: str = "Once",
        mode: str | None = None,
    ) -> None:
        sys_path = self._system_path(system_id)
        payload = self._build_boot_patch_payload(target, enabled, mode)

        if not self.requires_patch_etag:
            self._transport.patch_resource(sys_path, body=payload)
            return

        _, etag = self._transport.get_json_with_etag(sys_path)
        try:
            self._transport.patch_resource(sys_path, body=payload, etag=etag)
        except RedfishCommandError as err:
            if etag and err.status in (412, 428):
                self._transport.patch_resource(sys_path, body=payload)
            else:
                raise

    # ------------------------------------------------------------------
    # EventService / SSE Inspection
    # ------------------------------------------------------------------

    def check_sse_support(self) -> SSESupportInfo:
        try:
            root_data = self._transport.get_json(ROOT_PATH)
            redfish_ver = str(root_data.get("RedfishVersion", "unknown"))

            event_resp = self._transport.request("GET", EVENT_SERVICE_PATH)
            if event_resp.status != 200:
                return SSESupportInfo(
                    redfish_version=redfish_ver,
                    message="EventService is not supported, SSE not available",
                )

            event_data = self._transport.get_json(EVENT_SERVICE_PATH)
            sse_uri = event_data.get("ServerSentEventUri")
            supports_sse = bool(sse_uri)

            sub_resp = self._transport.request("GET", f"{EVENT_SERVICE_PATH}/Subscriptions")
            sub_supported = sub_resp.status == 200

            msg = (
                "SSE is supported"
                if supports_sse
                else "EventService is supported, but SSE delivery is not available"
            )
            return SSESupportInfo(
                supports_sse=supports_sse,
                event_service_supported=True,
                subscription_supported=sub_supported,
                redfish_version=redfish_ver,
                sse_uri=str(sse_uri) if sse_uri else None,
                message=msg,
            )
        except Exception as err:
            _LOGGER.error("Error checking SSE support: %s", err)
            return SSESupportInfo(message=f"Error checking SSE support: {err}")


__all__ = [
    "BaseRedfishConnector",
    "EVENT_SERVICE_PATH",
    "MANAGERS_PATH",
    "ROOT_PATH",
    "SYSTEMS_PATH",
    "is_cpu_die_temperature_name",
]
