"""Typed domain models and Redfish JSON parsers for Dell iDRAC connectors."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from .parsing import (
    clean_str,
    extract_health,
    extract_item_key,
    extract_state,
    is_absent,
    is_subresource_uri,
    slug_id,
    tail_id,
    to_float,
    to_int,
    to_number,
)


class IdracVersion(StrEnum):
    """Supported Dell iDRAC generations."""

    AUTO = "auto"
    IDRAC7 = "idrac7"
    IDRAC8 = "idrac8"
    IDRAC9 = "idrac9"


class RedfishError(Exception):
    """Base error raised by Redfish connectors."""


class RedfishCommandError(RedfishError):
    """Raised when a POST/PATCH action on iDRAC returns an HTTP error."""

    def __init__(self, message: str, *, status: int | None = None, body: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.body = body


@dataclass(frozen=True, slots=True)
class DiscoveredEndpoint:
    """A discovered Embedded System or iDRAC Manager resource."""

    id: str
    odata_id: str
    enabled: bool = False

    def to_config_dict(self) -> dict[str, Any]:
        """Serialize into the format stored in Home Assistant config_entry.data."""
        return {
            "enable": self.enabled,
            "id": self.id,
        }


@dataclass(frozen=True, slots=True)
class RedfishDiscoveryInfo:
    """Initial discovery snapshot returned during setup and ConfigFlow validation."""

    service_tag: str
    detected_version: IdracVersion
    redfish_version: str = "unknown"
    systems: list[DiscoveredEndpoint] = field(default_factory=list)
    managers: list[DiscoveredEndpoint] = field(default_factory=list)

    def to_config_dict(self) -> dict[str, Any]:
        """Serialize into the format stored in Home Assistant config_entry.data['info']."""
        return {
            "ServiceTag": self.service_tag,
            "DetectedVersion": self.detected_version.value,
            "RedfishVersion": self.redfish_version,
            "Members": [s.to_config_dict() for s in self.systems],
            "Managers": [m.to_config_dict() for m in self.managers],
        }


@dataclass(frozen=True, slots=True)
class SystemInfo:
    """Hardware and firmware identity of an Embedded System."""

    id: str
    name: str | None = None
    model: str | None = None
    manufacturer: str | None = None
    bios_version: str | None = None
    serial_number: str | None = None
    sku: str | None = None
    total_memory_gib: float | int | None = None
    memory_health: str | None = None
    managed_by: tuple[str, ...] = ()
    chassis_id: str | None = None
    cooled_by: tuple[str, ...] = ()
    powered_by: tuple[str, ...] = ()

    @classmethod
    def from_redfish(cls, system_id: str, data: dict[str, Any]) -> SystemInfo:
        """Build a SystemInfo from a Redfish ComputerSystem JSON payload."""
        mem_summary = data.get("MemorySummary")
        total_mem = None
        mem_health = None
        if isinstance(mem_summary, dict):
            total_mem = to_number(mem_summary.get("TotalSystemMemoryGiB"))
            mem_health = extract_health(mem_summary)

        managed_by_ids: list[str] = []
        cooled_by_ids: list[str] = []
        powered_by_ids: list[str] = []
        chassis_id: str | None = None

        links = data.get("Links")
        if isinstance(links, dict):
            for item in links.get("ManagedBy") or []:
                if isinstance(item, dict) and is_subresource_uri(item.get("@odata.id")):
                    managed_by_ids.append(tail_id(str(item["@odata.id"])))
            for item in links.get("Chassis") or []:
                if isinstance(item, dict) and is_subresource_uri(item.get("@odata.id")):
                    chassis_id = tail_id(str(item["@odata.id"]))
                    break
            for item in links.get("CooledBy") or []:
                if isinstance(item, dict) and is_subresource_uri(item.get("@odata.id")):
                    cooled_by_ids.append(tail_id(str(item["@odata.id"])))
            for item in links.get("PoweredBy") or []:
                if isinstance(item, dict) and is_subresource_uri(item.get("@odata.id")):
                    powered_by_ids.append(tail_id(str(item["@odata.id"])))

        return cls(
            id=system_id,
            name=data.get("HostName") or data.get("Name"),
            model=data.get("Model"),
            manufacturer=data.get("Manufacturer"),
            bios_version=data.get("BiosVersion"),
            serial_number=data.get("SerialNumber"),
            sku=data.get("SKU"),
            total_memory_gib=total_mem,
            memory_health=mem_health,
            managed_by=tuple(managed_by_ids),
            chassis_id=chassis_id or system_id,
            cooled_by=tuple(cooled_by_ids),
            powered_by=tuple(powered_by_ids),
        )


@dataclass(frozen=True, slots=True)
class ManagerInfo:
    """Identity, health, and firmware info of an iDRAC Manager."""

    id: str
    name: str | None = None
    model: str | None = None
    manufacturer: str | None = None
    firmware_version: str | None = None
    health: str | None = None
    state: str | None = None

    @classmethod
    def from_redfish(cls, manager_id: str, data: dict[str, Any]) -> ManagerInfo:
        """Build a ManagerInfo from a Redfish Manager JSON payload."""
        return cls(
            id=manager_id,
            name=data.get("Name") or data.get("name") or manager_id,
            model=data.get("Model"),
            manufacturer=data.get("Manufacturer") or "Dell Inc.",
            firmware_version=data.get("FirmwareVersion"),
            health=extract_health(data),
            state=extract_state(data),
        )


@dataclass(frozen=True, slots=True)
class FanReading:
    """Single cooling fan state and RPM reading."""

    id: str
    name: str
    speed_rpm: int | float | None = None
    units: str = "RPM"
    health: str | None = None
    state: str | None = None
    manufacturer: str | None = None
    model: str | None = None
    part_number: str | None = None
    serial_number: str | None = None

    @classmethod
    def from_redfish(
        cls,
        data: dict[str, Any],
        *,
        idx: int = 0,
        explicit_id: str | None = None,
    ) -> FanReading:
        """Build a FanReading from either classic /Thermal or /ThermalSubsystem/Fans JSON."""
        fan_id = explicit_id or extract_item_key(data, idx)
        units = str(data.get("ReadingUnits") or "RPM")
        rpm: int | float | None = None

        speed_obj = data.get("SpeedPercent")
        if isinstance(speed_obj, dict):
            rpm = to_number(speed_obj.get("SpeedRPM"))
            if rpm is None and speed_obj.get("Reading") is not None:
                rpm = to_number(speed_obj.get("Reading"))
                units = "%"

        if rpm is None:
            raw = data.get("Reading")
            if raw is None:
                raw = data.get("ReadingRPM")
            rpm = to_number(raw)

        name = str(data.get("FanName") or data.get("Name") or fan_id)
        return cls(
            id=fan_id,
            name=name,
            speed_rpm=rpm,
            units=units,
            health=extract_health(data),
            state=extract_state(data),
            manufacturer=data.get("Manufacturer"),
            model=data.get("Model"),
            part_number=clean_str(data.get("PartNumber")),
            serial_number=clean_str(data.get("SerialNumber")),
        )


@dataclass(frozen=True, slots=True)
class TemperatureReading:
    """Single thermal sensor reading in Celsius."""

    id: str
    name: str
    reading_celsius: float | int | None = None
    upper_threshold_critical: float | int | None = None
    health: str | None = None

    @classmethod
    def from_redfish(
        cls,
        data: dict[str, Any],
        *,
        idx: int = 0,
        odata_hint: Any = None,
    ) -> TemperatureReading:
        """Build a TemperatureReading from a Redfish Thermal Temperature JSON object."""
        name = data.get("Name")
        odata_id = odata_hint or data.get("@odata.id")
        sensor_id = str(
            name
            or data.get("MemberId")
            or (tail_id(str(odata_id)) if is_subresource_uri(odata_id) else f"Temp_{idx}")
        )
        display_name = str(name or sensor_id)
        return cls(
            id=sensor_id,
            name=display_name,
            reading_celsius=to_number(data.get("ReadingCelsius")),
            upper_threshold_critical=to_number(data.get("UpperThresholdCritical")),
            health=extract_health(data),
        )


@dataclass(frozen=True, slots=True)
class ThermalTelemetry:
    """Combined cooling fan and temperature telemetry for an Embedded System's chassis."""

    fans: dict[str, FanReading] = field(default_factory=dict)
    temperatures: dict[str, TemperatureReading] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class PowerConsumption:
    """Chassis electrical power draw and cap policy."""

    consumed_watts: float | int | None = None
    capacity_watts: float | int | None = None
    limit_watts: float | int | None = None
    limit_policy: str | None = None

    @classmethod
    def from_redfish(cls, data: dict[str, Any]) -> PowerConsumption:
        """Build a PowerConsumption from a Redfish PowerControl JSON object."""
        power_limit = data.get("PowerLimit")
        limit_watts = None
        limit_policy = None
        if isinstance(power_limit, dict):
            limit_watts = to_number(power_limit.get("LimitInWatts"))
            limit_policy = power_limit.get("LimitException")

        return cls(
            consumed_watts=to_number(data.get("PowerConsumedWatts")),
            capacity_watts=to_number(data.get("PowerCapacityWatts")),
            limit_watts=limit_watts,
            limit_policy=str(limit_policy) if limit_policy is not None else None,
        )

    def to_dict(self) -> dict[str, Any]:
        """Return dictionary keyed by Redfish field names for entity compatibility."""
        result: dict[str, Any] = {
            "PowerCapacityWatts": self.capacity_watts,
            "PowerConsumedWatts": self.consumed_watts,
        }
        if self.limit_watts is not None or self.limit_policy is not None:
            result["PowerLimitWatts"] = self.limit_watts
            result["PowerLimitPolicy"] = self.limit_policy
        return result


@dataclass(frozen=True, slots=True)
class PSUReading:
    """Power Supply Unit telemetry and metadata."""

    id: str
    name: str | None = None
    line_input_voltage: float | None = None
    power_capacity_watts: float | int | None = None
    power_output_watts: float | int | None = None
    health: str | None = None
    state: str | None = None
    manufacturer: str | None = None
    model: str | None = None
    part_number: str | None = None
    serial_number: str | None = None
    firmware_version: str | None = None

    @classmethod
    def from_redfish(
        cls,
        data: dict[str, Any],
        *,
        psu_id: str | None = None,
        idx: int = 0,
        voltage_override: float | None = None,
        output_watts_override: float | int | None = None,
    ) -> PSUReading:
        """Build a PSUReading from a Redfish PowerSupply JSON object."""
        resolved_id = psu_id or extract_item_key(data, idx)
        raw_output = data.get("PowerOutputWatts")
        if raw_output is None:
            raw_output = data.get("LastPowerOutputWatts")

        return cls(
            id=resolved_id,
            name=data.get("Name"),
            line_input_voltage=(
                voltage_override
                if voltage_override is not None
                else to_float(data.get("LineInputVoltage"))
            ),
            power_capacity_watts=to_number(
                data.get("PowerCapacityWatts") or data.get("CapacityWatts")
            ),
            power_output_watts=(
                output_watts_override
                if output_watts_override is not None
                else to_number(raw_output)
            ),
            health=extract_health(data),
            state=extract_state(data),
            manufacturer=data.get("Manufacturer"),
            model=data.get("Model"),
            part_number=clean_str(data.get("PartNumber")),
            serial_number=clean_str(data.get("SerialNumber")),
            firmware_version=data.get("FirmwareVersion"),
        )

    def to_dict(self) -> dict[str, Any]:
        """Return dictionary representation of PSU attributes."""
        result: dict[str, Any] = {
            "Name": self.name,
            "LineInputVoltage": self.line_input_voltage,
            "PowerCapacityWatts": self.power_capacity_watts,
            "LastPowerOutputWatts": self.power_output_watts,
            "Model": self.model,
            "SerialNumber": self.serial_number,
        }
        if self.health is not None:
            result["Health"] = self.health
        return result


@dataclass(frozen=True, slots=True)
class PowerTelemetry:
    """Combined chassis power consumption and individual PSU readings for an Embedded System."""

    consumption: PowerConsumption = field(default_factory=PowerConsumption)
    psus: dict[str, PSUReading] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class BootInfo:
    """Current boot override configuration and allowable targets."""

    target: str | None = None
    enabled: str | None = None
    mode: str | None = None
    allowable_targets: list[str] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class SSESupportInfo:
    """Server-Sent Events / Redfish EventService capability status."""

    supports_sse: bool = False
    event_service_supported: bool = False
    subscription_supported: bool = False
    redfish_version: str = "unknown"
    sse_uri: str | None = None
    message: str = "SSE not supported"


@dataclass(frozen=True, slots=True)
class ProcessorReading:
    """Telemetry and identity for a populated CPU socket."""

    id: str
    name: str
    socket: str | None = None
    manufacturer: str | None = None
    model: str | None = None
    architecture: str | None = None
    instruction_set: str | None = None
    total_cores: int | None = None
    total_threads: int | None = None
    max_speed_mhz: int | float | None = None
    operating_speed_mhz: int | float | None = None
    temperature_celsius: float | int | None = None
    power_watts: float | int | None = None
    health: str | None = None
    state: str | None = None

    @classmethod
    def from_redfish(
        cls,
        data: dict[str, Any],
        *,
        idx: int = 0,
        temperature_celsius: float | int | None = None,
        power_watts: float | int | None = None,
    ) -> ProcessorReading | None:
        """Build a ProcessorReading from a Redfish Processor JSON payload, or None if Absent."""
        if not data or is_absent(data):
            return None
        odata_id = data.get("@odata.id")
        cpu_id = str(
            data.get("Id")
            or (tail_id(str(odata_id)) if is_subresource_uri(odata_id) else f"CPU.{idx + 1}")
        )
        socket = data.get("Socket")
        return cls(
            id=cpu_id,
            name=str(data.get("Name") or socket or cpu_id),
            socket=str(socket) if socket else None,
            manufacturer=data.get("Manufacturer"),
            model=data.get("Model"),
            architecture=data.get("ProcessorArchitecture"),
            instruction_set=data.get("InstructionSet"),
            total_cores=to_int(data.get("TotalCores")),
            total_threads=to_int(data.get("TotalThreads")),
            max_speed_mhz=to_number(data.get("MaxSpeedMHz")),
            operating_speed_mhz=to_number(data.get("OperatingSpeedMHz")),
            temperature_celsius=temperature_celsius,
            power_watts=power_watts,
            health=extract_health(data),
            state=extract_state(data),
        )


@dataclass(frozen=True, slots=True)
class MemoryReading:
    """Telemetry and identity for a populated RAM module (DIMM)."""

    id: str
    name: str
    device_locator: str | None = None
    manufacturer: str | None = None
    part_number: str | None = None
    serial_number: str | None = None
    capacity_mib: int | float | None = None
    operating_speed_mhz: int | float | None = None
    memory_device_type: str | None = None
    error_correction: str | None = None
    rank_count: int | None = None
    temperature_celsius: float | int | None = None
    power_watts: float | int | None = None
    health: str | None = None
    state: str | None = None

    @classmethod
    def from_redfish(
        cls,
        data: dict[str, Any],
        *,
        idx: int = 0,
        temperature_celsius: float | int | None = None,
        power_watts: float | int | None = None,
    ) -> MemoryReading | None:
        """Build a MemoryReading from a Redfish Memory JSON payload, or None if unpopulated."""
        if not data or is_absent(data):
            return None
        capacity_mib = to_number(data.get("CapacityMiB"))
        state = (extract_state(data) or "").lower()
        if (
            (capacity_mib is None or capacity_mib <= 0)
            and not data.get("PartNumber")
            and state != "enabled"
        ):
            return None

        odata_id = data.get("@odata.id")
        dimm_id = str(
            data.get("Id")
            or (tail_id(str(odata_id)) if is_subresource_uri(odata_id) else f"DIMM.{idx + 1}")
        )
        locator = data.get("DeviceLocator")
        return cls(
            id=dimm_id,
            name=str(data.get("Name") or locator or dimm_id),
            device_locator=str(locator) if locator else None,
            manufacturer=data.get("Manufacturer"),
            part_number=clean_str(data.get("PartNumber")),
            serial_number=clean_str(data.get("SerialNumber")),
            capacity_mib=capacity_mib,
            operating_speed_mhz=to_number(
                data.get("OperatingSpeedMhz") or data.get("OperatingSpeedMHz")
            ),
            memory_device_type=data.get("MemoryDeviceType") or data.get("MemoryType"),
            error_correction=data.get("ErrorCorrection"),
            rank_count=to_int(data.get("RankCount")),
            temperature_celsius=temperature_celsius,
            power_watts=power_watts,
            health=extract_health(data),
            state=extract_state(data),
        )


@dataclass(frozen=True, slots=True)
class DriveReading:
    """Telemetry and identity for a populated physical disk (HDD/SSD/NVMe)."""

    id: str
    name: str
    controller_id: str | None = None
    manufacturer: str | None = None
    model: str | None = None
    serial_number: str | None = None
    revision: str | None = None
    capacity_bytes: int | None = None
    media_type: str | None = None
    protocol: str | None = None
    rotation_speed_rpm: int | None = None
    negotiated_speed_gbs: float | int | None = None
    capable_speed_gbs: float | int | None = None
    predicted_media_life_left_percent: float | int | None = None
    failure_predicted: bool | None = None
    temperature_celsius: float | int | None = None
    power_watts: float | int | None = None
    health: str | None = None
    state: str | None = None

    @property
    def capacity_gb(self) -> float | None:
        """Return drive capacity in decimal GB rounded to 1 decimal place."""
        if self.capacity_bytes is None or self.capacity_bytes <= 0:
            return None
        return round(self.capacity_bytes / 1_000_000_000, 1)

    @classmethod
    def from_redfish(
        cls,
        data: dict[str, Any],
        *,
        controller_id: str,
        idx: int = 0,
        temperature_celsius: float | int | None = None,
        power_watts: float | int | None = None,
    ) -> DriveReading | None:
        """Build a DriveReading from a Redfish Storage Drive JSON payload, or None if Absent."""
        if not data or is_absent(data):
            return None
        drv_odata = data.get("@odata.id")
        drive_id = str(
            data.get("Id")
            or (
                tail_id(str(drv_odata))
                if is_subresource_uri(drv_odata)
                else f"{controller_id}_Drive_{idx}"
            )
        )
        fail_pred = data.get("FailurePredicted")
        return cls(
            id=drive_id,
            name=str(data.get("Name") or drive_id),
            controller_id=controller_id,
            manufacturer=data.get("Manufacturer"),
            model=data.get("Model"),
            serial_number=data.get("SerialNumber"),
            revision=data.get("Revision"),
            capacity_bytes=to_int(data.get("CapacityBytes")),
            media_type=data.get("MediaType"),
            protocol=data.get("Protocol"),
            rotation_speed_rpm=to_int(data.get("RotationSpeedRPM")),
            negotiated_speed_gbs=to_number(data.get("NegotiatedSpeedGbs")),
            capable_speed_gbs=to_number(data.get("CapableSpeedGbs")),
            predicted_media_life_left_percent=to_number(
                data.get("PredictedMediaLifeLeftPercent")
            ),
            failure_predicted=bool(fail_pred) if isinstance(fail_pred, bool) else None,
            temperature_celsius=temperature_celsius,
            power_watts=power_watts,
            health=extract_health(data),
            state=extract_state(data),
        )

    @classmethod
    def from_simple_storage(
        cls,
        data: dict[str, Any],
        *,
        controller_id: str,
        idx: int = 0,
    ) -> DriveReading | None:
        """Build a DriveReading from a Redfish 1.0 SimpleStorage Device entry."""
        if not data or is_absent(data):
            return None
        cap_bytes = to_int(data.get("CapacityBytes"))
        health = extract_health(data)
        if (cap_bytes is None or cap_bytes <= 0) and not data.get("Model") and health is None:
            return None

        dev_name = str(data.get("Name") or f"Disk {idx}")
        drive_id = slug_id(f"{controller_id}_{dev_name}")
        upper_blob = f"{dev_name} {data.get('Model') or ''}".upper()
        media_type = "SSD" if ("SSD" in upper_blob or "SOLID STATE" in upper_blob) else None
        return cls(
            id=drive_id,
            name=dev_name,
            controller_id=controller_id,
            manufacturer=data.get("Manufacturer"),
            model=data.get("Model"),
            capacity_bytes=cap_bytes,
            media_type=media_type,
            health=health,
            state=extract_state(data),
        )


@dataclass(frozen=True, slots=True)
class PCIeDeviceReading:
    """Telemetry and identity for a populated PCIe device."""

    id: str
    name: str
    description: str | None = None
    manufacturer: str | None = None
    model: str | None = None
    part_number: str | None = None
    serial_number: str | None = None
    firmware_version: str | None = None
    device_type: str | None = None
    pcie_type: str | None = None
    lanes_in_use: int | None = None
    max_lanes: int | None = None
    slot_type: str | None = None
    temperature_celsius: float | int | None = None
    power_watts: float | int | None = None
    health: str | None = None
    state: str | None = None

    @classmethod
    def from_redfish(
        cls,
        data: dict[str, Any],
        *,
        idx: int = 0,
        temperature_celsius: float | int | None = None,
        power_watts: float | int | None = None,
    ) -> PCIeDeviceReading | None:
        """Build a PCIeDeviceReading from a Redfish PCIeDevice JSON payload, or None if empty."""
        if not data or is_absent(data):
            return None
        if not data.get("Name") and not data.get("Model") and not data.get("Manufacturer"):
            return None

        odata_id = data.get("@odata.id")
        pcie_id = str(
            data.get("Id")
            or (tail_id(str(odata_id)) if is_subresource_uri(odata_id) else f"PCIe.{idx + 1}")
        )
        iface = data.get("PCIeInterface")
        pcie_type = None
        lanes_in_use = None
        max_lanes = None
        if isinstance(iface, dict):
            pcie_type = iface.get("PCIeType")
            lanes_in_use = to_int(iface.get("LanesInUse"))
            max_lanes = to_int(iface.get("MaxLanes"))

        slot_obj = data.get("Slot")
        slot_type = slot_obj.get("SlotType") if isinstance(slot_obj, dict) else None

        return cls(
            id=pcie_id,
            name=str(data.get("Name") or data.get("Model") or pcie_id),
            description=data.get("Description"),
            manufacturer=data.get("Manufacturer"),
            model=data.get("Model"),
            part_number=clean_str(data.get("PartNumber")),
            serial_number=clean_str(data.get("SerialNumber")),
            firmware_version=data.get("FirmwareVersion"),
            device_type=data.get("DeviceType"),
            pcie_type=str(pcie_type) if pcie_type else None,
            lanes_in_use=lanes_in_use,
            max_lanes=max_lanes,
            slot_type=str(slot_type) if slot_type else None,
            temperature_celsius=temperature_celsius,
            power_watts=power_watts,
            health=extract_health(data),
            state=extract_state(data),
        )
