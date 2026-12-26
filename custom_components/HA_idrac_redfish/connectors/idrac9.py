"""Peer adapter for Dell iDRAC9 (14th-16th Generation PowerEdge, Redfish 1.6+)."""
from __future__ import annotations

from .common import BaseRedfishConnector
from .models import (
    FanReading,
    IdracVersion,
    PSUReading,
    PowerConsumption,
    PowerTelemetry,
    TemperatureReading,
    ThermalTelemetry,
)
from .parsing import is_absent, is_subresource_uri, tail_id, to_float, to_number


class Idrac9Connector(BaseRedfishConnector):
    """Peer generation adapter for Dell 14G-16G (iDRAC9, firmware 3.x -> 7.x).

    Capabilities enabled on top of BaseRedfishConnector:
    - OData `$expand=*($levels=1)` for single-GET CPU, Memory, Storage, and PCIe collections
    - Automatic `ETag` (`If-Match`) precondition header on Boot Override `PATCH`
    - Modern Redfish 1.11+ `/ThermalSubsystem` and `/PowerSubsystem` support when
      classic `/Thermal` or `/Power` resources are omitted
    """

    supports_expand = True
    requires_patch_etag = True
    check_chassis_pcie_collection = True

    @property
    def version(self) -> IdracVersion:
        return IdracVersion.IDRAC9

    def _read_thermal_subsystem(self, chassis_path: str) -> ThermalTelemetry:
        """Read fans and temperatures from Redfish 1.11+ /ThermalSubsystem."""
        fans: dict[str, FanReading] = {}
        for idx, fan_data in enumerate(
            self._fetch_collection_items(f"{chassis_path}/ThermalSubsystem/Fans")
        ):
            if is_absent(fan_data):
                continue
            fan = FanReading.from_redfish(fan_data, idx=idx)
            fans[fan.id] = fan

        metrics = self._transport.get_json(f"{chassis_path}/ThermalSubsystem/ThermalMetrics")
        temperatures: dict[str, TemperatureReading] = {}
        for idx, sensor_data in enumerate(metrics.get("TemperatureReadingsCelsius") or []):
            if not isinstance(sensor_data, dict):
                continue
            name = str(
                sensor_data.get("DeviceName")
                or sensor_data.get("DataSourceUri")
                or f"Temp_{idx}"
            )
            temperatures[name] = TemperatureReading(
                id=name,
                name=name,
                reading_celsius=to_number(sensor_data.get("Reading")),
            )

        return ThermalTelemetry(fans=fans, temperatures=temperatures)

    def _fetch_thermal_telemetry(
        self, system_id: str, chassis_path: str
    ) -> ThermalTelemetry:
        inline = super()._fetch_thermal_telemetry(system_id, chassis_path)
        if inline.fans or inline.temperatures:
            return inline
        return self._read_thermal_subsystem(chassis_path)

    def _read_power_subsystem(self, chassis_path: str) -> PowerTelemetry:
        """Read power draw and PSUs from Redfish 1.11+ /EnvironmentMetrics + /PowerSubsystem."""
        consumption = PowerConsumption()
        env_metrics = self._transport.get_json(f"{chassis_path}/EnvironmentMetrics")
        power_watts = env_metrics.get("PowerWatts")
        if isinstance(power_watts, dict):
            limit_obj = env_metrics.get("PowerLimitWatts") or {}
            subsystem = self._transport.get_json(f"{chassis_path}/PowerSubsystem")
            consumption = PowerConsumption(
                consumed_watts=to_number(power_watts.get("Reading")),
                capacity_watts=to_number(subsystem.get("CapacityWatts")),
                limit_watts=(
                    to_number(limit_obj.get("SetPoint")) if isinstance(limit_obj, dict) else None
                ),
                limit_policy=(
                    limit_obj.get("ControlMode") if isinstance(limit_obj, dict) else None
                ),
            )

        psus: dict[str, PSUReading] = {}
        for idx, psu_data in enumerate(
            self._fetch_collection_items(f"{chassis_path}/PowerSubsystem/PowerSupplies")
        ):
            if is_absent(psu_data):
                continue
            odata_id = psu_data.get("@odata.id")
            psu_id = (
                tail_id(str(odata_id))
                if is_subresource_uri(odata_id)
                else str(psu_data.get("Id") or psu_data.get("Name") or idx)
            )
            voltage = to_float(psu_data.get("LineInputVoltage"))
            output_watts = to_number(
                psu_data.get("PowerOutputWatts") or psu_data.get("LastPowerOutputWatts")
            )

            metrics_ref = psu_data.get("Metrics")
            if (
                (voltage is None or output_watts is None)
                and isinstance(metrics_ref, dict)
                and is_subresource_uri(metrics_ref.get("@odata.id"))
            ):
                metrics = self._transport.get_json(str(metrics_ref["@odata.id"]))
                if voltage is None and isinstance(metrics.get("InputVoltage"), dict):
                    voltage = to_float(metrics["InputVoltage"].get("Reading"))
                if output_watts is None and isinstance(metrics.get("OutputPowerWatts"), dict):
                    output_watts = to_number(metrics["OutputPowerWatts"].get("Reading"))

            psus[psu_id] = PSUReading.from_redfish(
                psu_data,
                psu_id=psu_id,
                idx=idx,
                voltage_override=voltage,
                output_watts_override=output_watts,
            )

        return PowerTelemetry(consumption=consumption, psus=psus)

    def _fetch_power_telemetry(
        self, system_id: str, chassis_path: str
    ) -> PowerTelemetry:
        inline = super()._fetch_power_telemetry(system_id, chassis_path)
        has_consumption = (
            inline.consumption.consumed_watts is not None
            or inline.consumption.capacity_watts is not None
        )
        if has_consumption or inline.psus:
            return inline
        return self._read_power_subsystem(chassis_path)
