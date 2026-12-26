"""Peer adapter for Dell iDRAC8 (13th Generation PowerEdge, Redfish 1.0 -> 1.6)."""
from __future__ import annotations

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


class Idrac8Connector(BaseRedfishConnector):
    """Peer generation adapter for Dell 13G (iDRAC8, firmware 2.30 -> 2.86).

    iDRAC8 firmware >= 2.70 serves standard inline `/Thermal`, `/Power`, and `/Storage`
    documents (inherited from BaseRedfishConnector in 1 GET each), while earlier 13G
    firmware (2.30-2.65) behaves like Redfish 1.0.x with unexpanded sensor stubs and
    `SimpleStorage`. This adapter uses the single-GET modern path first and falls back
    to 13G legacy endpoints only when needed.
    """

    supports_expand = False
    requires_patch_etag = False
    check_chassis_pcie_collection = True

    @property
    def version(self) -> IdracVersion:
        return IdracVersion.IDRAC8

    def _fetch_thermal_telemetry(
        self, system_id: str, chassis_path: str
    ) -> ThermalTelemetry:
        thermal_data = self._transport.get_json(f"{chassis_path}/Thermal")
        inline = self._parse_inline_thermal(thermal_data)

        raw_fans = thermal_data.get("Fans") or []
        raw_temps = thermal_data.get("Temperatures") or []
        need_fan_stubs = bool(raw_fans) and not inline.fans
        need_temp_stubs = bool(raw_temps) and not inline.temperatures

        if not need_fan_stubs and not need_temp_stubs:
            return inline

        fans = dict(inline.fans)
        if need_fan_stubs:
            for idx, elm in enumerate(raw_fans):
                if not isinstance(elm, dict) or not is_subresource_uri(elm.get("@odata.id")):
                    continue
                uri = str(elm["@odata.id"])
                fan_data = self._transport.get_json(uri)
                if fan_data and not is_absent(fan_data):
                    fan = FanReading.from_redfish(fan_data, idx=idx, explicit_id=tail_id(uri))
                    fans[fan.id] = fan

        temperatures = dict(inline.temperatures)
        if need_temp_stubs:
            for idx, elm in enumerate(raw_temps):
                if not isinstance(elm, dict) or not is_subresource_uri(elm.get("@odata.id")):
                    continue
                uri = str(elm["@odata.id"])
                sensor_data = self._transport.get_json(uri)
                if sensor_data:
                    temp = TemperatureReading.from_redfish(sensor_data, idx=idx, odata_hint=uri)
                    temperatures[temp.name] = temp

        return ThermalTelemetry(fans=fans, temperatures=temperatures)

    def _fetch_power_telemetry(
        self, system_id: str, chassis_path: str
    ) -> PowerTelemetry:
        inline = super()._fetch_power_telemetry(system_id, chassis_path)
        has_consumption = (
            inline.consumption.consumed_watts is not None
            or inline.consumption.capacity_watts is not None
        )
        if has_consumption and inline.psus:
            return inline

        consumption = inline.consumption
        if not has_consumption:
            pc_data = self._transport.get_json(f"{chassis_path}/Power/PowerControl")
            if pc_data:
                consumption = PowerConsumption.from_redfish(pc_data)

        psus: dict[str, PSUReading] = dict(inline.psus)
        if not psus:
            sys_data = self._transport.get_json(self._system_path(system_id))
            powered_by = (sys_data.get("Links") or {}).get("PoweredBy") or []
            for link in powered_by:
                if not isinstance(link, dict) or not is_subresource_uri(link.get("@odata.id")):
                    continue
                psu_id = tail_id(str(link["@odata.id"]))
                psu_data = self._transport.get_json(f"{chassis_path}/Power/PowerSupplies/{psu_id}")
                if psu_data and not is_absent(psu_data):
                    psus[psu_id] = PSUReading.from_redfish(psu_data, psu_id=psu_id)

        return PowerTelemetry(consumption=consumption, psus=psus)

    def _fetch_storage_drives(self, system_id: str) -> dict[str, DriveReading]:
        drives = super()._fetch_storage_drives(system_id)
        if drives:
            return drives
        return self._read_drives_from_simple_storage(system_id)
