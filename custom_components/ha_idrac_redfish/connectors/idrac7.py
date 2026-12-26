"""Peer adapter for Dell iDRAC7 (12th Generation PowerEdge, Redfish 1.0.x)."""
from __future__ import annotations

from typing import Any

from .common import BaseRedfishConnector
from .models import (
    DriveReading,
    FanReading,
    IdracVersion,
    PSUReading,
    PowerConsumption,
    PowerTelemetry,
    TemperatureReading,
    ThermalTelemetry,
)
from .parsing import is_absent, is_subresource_uri, tail_id


class Idrac7Connector(BaseRedfishConnector):
    """Peer generation adapter isolating Dell 12G (iDRAC7, Redfish 1.0.2) dialect quirks.

    Differences from modern standard Redfish:
    - Does not support OData `$expand` query parameters or `/Chassis/{id}/PCIeDevices`
    - `/Thermal` contains unexpanded `@odata.id` link stubs (`/Sensors/Fans/...`,
      `/Sensors/Temperatures/...`) requiring per-sensor GETs
    - Power draw lives at `/Power/PowerControl` and PSUs at `Links.PoweredBy`
      (`/Power/PowerSupplies/{id}`)
    - Physical drives are exposed via Redfish 1.0 `/SimpleStorage` rather than `/Storage`
    """

    supports_expand = False
    requires_patch_etag = False
    check_chassis_pcie_collection = False

    @property
    def version(self) -> IdracVersion:
        return IdracVersion.IDRAC7

    def _resolve_thermal_with_stubs(
        self, system_id: str, chassis_path: str, thermal_data: dict[str, Any]
    ) -> ThermalTelemetry:
        """Resolve inline or unexpanded @odata.id sensor stubs from /Thermal."""
        fans: dict[str, FanReading] = {}
        raw_fans = thermal_data.get("Fans") or []

        if raw_fans:
            for idx, elm in enumerate(raw_fans):
                if not isinstance(elm, dict):
                    continue
                odata_id = elm.get("@odata.id")
                if "Reading" not in elm and "ReadingRPM" not in elm and is_subresource_uri(odata_id):
                    fan_data = self._transport.get_json(str(odata_id))
                    explicit_id = tail_id(str(odata_id))
                else:
                    fan_data = elm
                    explicit_id = tail_id(str(odata_id)) if is_subresource_uri(odata_id) else None

                if fan_data and not is_absent(fan_data):
                    fan = FanReading.from_redfish(fan_data, idx=idx, explicit_id=explicit_id)
                    fans[fan.id] = fan
        else:
            # Fallback to ComputerSystem.Links.CooledBy on 12G firmware if /Thermal omits Fans
            sys_data = self._transport.get_json(self._system_path(system_id))
            cooled_by = (sys_data.get("Links") or {}).get("CooledBy") or []
            for idx, link in enumerate(cooled_by):
                if not isinstance(link, dict) or not is_subresource_uri(link.get("@odata.id")):
                    continue
                fan_id = tail_id(str(link["@odata.id"]))
                fan_data = self._transport.get_json(f"{chassis_path}/Sensors/Fans/{fan_id}")
                if fan_data and not is_absent(fan_data):
                    fans[fan_id] = FanReading.from_redfish(fan_data, idx=idx, explicit_id=fan_id)

        temperatures: dict[str, TemperatureReading] = {}
        for idx, elm in enumerate(thermal_data.get("Temperatures") or []):
            if not isinstance(elm, dict):
                continue
            odata_id = elm.get("@odata.id")
            if "Name" in elm and "ReadingCelsius" in elm:
                sensor_data = elm
            elif is_subresource_uri(odata_id):
                sensor_data = self._transport.get_json(str(odata_id))
            else:
                continue

            if sensor_data:
                temp = TemperatureReading.from_redfish(sensor_data, idx=idx, odata_hint=odata_id)
                temperatures[temp.name] = temp

        return ThermalTelemetry(fans=fans, temperatures=temperatures)

    def _fetch_thermal_telemetry(
        self, system_id: str, chassis_path: str
    ) -> ThermalTelemetry:
        thermal_data = self._transport.get_json(f"{chassis_path}/Thermal")
        return self._resolve_thermal_with_stubs(system_id, chassis_path, thermal_data)

    def _fetch_power_telemetry(
        self, system_id: str, chassis_path: str
    ) -> PowerTelemetry:
        # 12G primary power consumption object: /Power/PowerControl
        consumption: PowerConsumption | None = None
        pc_data = self._transport.get_json(f"{chassis_path}/Power/PowerControl")
        if pc_data and ("PowerConsumedWatts" in pc_data or "PowerCapacityWatts" in pc_data):
            consumption = PowerConsumption.from_redfish(pc_data)

        # 12G primary PSU links: ComputerSystem.Links.PoweredBy -> /Power/PowerSupplies/{id}
        psus: dict[str, PSUReading] = {}
        sys_data = self._transport.get_json(self._system_path(system_id))
        powered_by = (sys_data.get("Links") or {}).get("PoweredBy") or []
        for link in powered_by:
            if not isinstance(link, dict) or not is_subresource_uri(link.get("@odata.id")):
                continue
            psu_id = tail_id(str(link["@odata.id"]))
            psu_data = self._transport.get_json(f"{chassis_path}/Power/PowerSupplies/{psu_id}")
            if psu_data and not is_absent(psu_data):
                psus[psu_id] = PSUReading.from_redfish(psu_data, psu_id=psu_id)

        if consumption is not None and psus:
            return PowerTelemetry(consumption=consumption, psus=psus)

        # Fallback to standard /Power if either section was absent
        inline = super()._fetch_power_telemetry(system_id, chassis_path)
        return PowerTelemetry(
            consumption=consumption if consumption is not None else inline.consumption,
            psus=psus or inline.psus,
        )

    def _fetch_storage_drives(self, system_id: str) -> dict[str, DriveReading]:
        drives = self._read_drives_from_simple_storage(system_id)
        if drives:
            return drives
        return super()._fetch_storage_drives(system_id)
