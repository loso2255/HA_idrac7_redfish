"""DataUpdateCoordinators, telemetry snapshots, and runtime state for iDRAC Redfish."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from redfish.rest.v1 import InvalidCredentialsError

from .connectors import (
    BootInfo,
    DriveReading,
    ManagerInfo,
    MemoryReading,
    PCIeDeviceReading,
    PowerTelemetry,
    ProcessorReading,
    RedfishApi,
    SSESupportInfo,
    SystemInfo,
    ThermalTelemetry,
)
from .const import (
    CONF_ENABLE_CPUS,
    CONF_ENABLE_DISKS,
    CONF_ENABLE_FANS,
    CONF_ENABLE_MEMORY,
    CONF_ENABLE_PCIE,
    CONF_ENABLE_PSUS,
    DOMAIN,
    FANS,
    PSU,
    SERVER_POWER_STATUS_POOL,
    TEMPERATURE,
    UPDATE_INTERVAL_NORMAL,
    WATTSENSOR,
)

_LOGGER = logging.getLogger(__name__)


# ------------------------------------------------------------------
# Options & Snapshots
# ------------------------------------------------------------------


@dataclass(slots=True)
class SubdeviceOptions:
    """User toggles controlling Populated Sub-Devices and standalone Chassis Units."""

    enable_cpus: bool = True
    enable_memory: bool = True
    enable_disks: bool = True
    enable_pcie: bool = True
    enable_fans: bool = True
    enable_psus: bool = True

    @classmethod
    def from_mapping(
        cls,
        sub_cfg: Mapping[str, Any] | None,
        fallback: SubdeviceOptions | None = None,
    ) -> SubdeviceOptions:
        cfg = sub_cfg or {}
        base = fallback or cls()
        return cls(
            enable_cpus=bool(cfg.get(CONF_ENABLE_CPUS, base.enable_cpus)),
            enable_memory=bool(cfg.get(CONF_ENABLE_MEMORY, base.enable_memory)),
            enable_disks=bool(cfg.get(CONF_ENABLE_DISKS, base.enable_disks)),
            enable_pcie=bool(cfg.get(CONF_ENABLE_PCIE, base.enable_pcie)),
            enable_fans=bool(cfg.get(CONF_ENABLE_FANS, base.enable_fans)),
            enable_psus=bool(cfg.get(CONF_ENABLE_PSUS, base.enable_psus)),
        )

    @classmethod
    def from_config_entry(cls, entry: ConfigEntry) -> SubdeviceOptions:
        sub_cfg = entry.options.get("subdevices") or entry.data.get("subdevices") or {}
        return cls.from_mapping(sub_cfg)

    def to_dict(self) -> dict[str, bool]:
        return {
            CONF_ENABLE_CPUS: self.enable_cpus,
            CONF_ENABLE_MEMORY: self.enable_memory,
            CONF_ENABLE_DISKS: self.enable_disks,
            CONF_ENABLE_PCIE: self.enable_pcie,
            CONF_ENABLE_FANS: self.enable_fans,
            CONF_ENABLE_PSUS: self.enable_psus,
        }

    @property
    def any_system_subdevice_enabled(self) -> bool:
        return (
            self.enable_cpus
            or self.enable_memory
            or self.enable_disks
            or self.enable_pcie
        )

    @property
    def any_enabled(self) -> bool:
        return self.any_system_subdevice_enabled or self.enable_fans or self.enable_psus


@dataclass(slots=True)
class ChassisTelemetrySnapshot:
    """Combined typed ThermalTelemetry and PowerTelemetry snapshot for a Chassis."""

    thermal: ThermalTelemetry = field(default_factory=ThermalTelemetry)
    power: PowerTelemetry = field(default_factory=PowerTelemetry)
    thermal_ok: bool = True
    power_ok: bool = True

    def get(self, key: str, default: Any = None) -> Any:
        """Provide dict-like access for compatibility helpers."""
        if key == FANS:
            return {fid: r.speed_rpm for fid, r in self.thermal.fans.items()}
        if key == TEMPERATURE:
            return {name: r.reading_celsius for name, r in self.thermal.temperatures.items()}
        if key == WATTSENSOR:
            return self.power.consumption.to_dict()
        if key == PSU:
            return {pid: r.to_dict() for pid, r in self.power.psus.items()}
        return default


@dataclass(slots=True)
class HardwareInventorySnapshot:
    """Latest telemetry snapshot for all populated sub-devices of an Embedded System."""

    processors: dict[str, ProcessorReading] = field(default_factory=dict)
    memory: dict[str, MemoryReading] = field(default_factory=dict)
    drives: dict[str, DriveReading] = field(default_factory=dict)
    pcie_devices: dict[str, PCIeDeviceReading] = field(default_factory=dict)
    processors_ok: bool = True
    memory_ok: bool = True
    drives_ok: bool = True
    pcie_ok: bool = True


@dataclass(slots=True)
class SystemStatusSnapshot:
    """Combined fast-polled (5s) power state and rollup health for one Embedded System."""

    system_id: str
    power_state: str | None = None
    health: str | None = None

    def get(self, key: str, default: Any = None) -> Any:
        """Provide dict-compatible lookup keyed by system_id."""
        if key == self.system_id:
            return {"state": self.power_state, "health": self.health}
        return default


@dataclass(slots=True)
class ManagerSnapshot:
    """Latest telemetry snapshot for an iDRAC Manager controller."""

    info: ManagerInfo
    sse: SSESupportInfo


# ------------------------------------------------------------------
# Runtime Containers
# ------------------------------------------------------------------


@dataclass(slots=True)
class SystemRuntimeData:
    """Pre-fetched metadata and shared coordinators for one enabled System.Embedded."""

    system_id: str
    service_tag: str
    polling_seconds: int
    system_info: SystemInfo
    device_info: DeviceInfo
    device_entry_id: str | None = None
    subdevice_options: SubdeviceOptions = field(default_factory=SubdeviceOptions)
    available_power_actions: list[str] = field(default_factory=list)
    hardware_coordinator: HardwareInventoryCoordinator | None = None
    boot_coordinator: SystemBootCoordinator | None = None
    chassis_coordinator: ChassisTelemetryCoordinator | None = None
    status_coordinator: SystemStatusCoordinator | None = None


@dataclass(slots=True)
class ChassisUnitRuntimeData:
    """Standalone Cooling Fan and PSU devices belonging to a physical Chassis."""

    chassis_id: str
    service_tag: str
    coordinator: ChassisTelemetryCoordinator
    fan_devices: dict[str, DeviceInfo] = field(default_factory=dict)
    fan_cooled_systems: dict[str, tuple[str, ...]] = field(default_factory=dict)
    psu_devices: dict[str, DeviceInfo] = field(default_factory=dict)
    psu_powered_systems: dict[str, tuple[str, ...]] = field(default_factory=dict)


@dataclass(slots=True)
class ManagerRuntimeData:
    """Pre-fetched metadata and shared coordinator for one enabled iDRAC.Embedded."""

    manager_id: str
    service_tag: str
    device_info: DeviceInfo
    coordinator: ManagerCoordinator
    device_entry_id: str | None = None
    available_reset_actions: list[str] = field(default_factory=list)


@dataclass(slots=True)
class IdracEntryRuntimeData:
    """Runtime container stored in hass.data[DOMAIN][config_entry.entry_id]."""

    api: RedfishApi
    service_tag: str
    polling_seconds: int
    subdevice_options: SubdeviceOptions
    systems: dict[str, SystemRuntimeData] = field(default_factory=dict)
    managers: dict[str, ManagerRuntimeData] = field(default_factory=dict)
    chassis_units: dict[str, ChassisUnitRuntimeData] = field(default_factory=dict)
    persisted_unique_ids: frozenset[str] = field(default_factory=frozenset)


# ------------------------------------------------------------------
# Coordinators
# ------------------------------------------------------------------


class HardwareInventoryCoordinator(DataUpdateCoordinator[HardwareInventorySnapshot]):
    """Coordinator polling populated CPUs, RAM DIMMs, Disks, and PCIe sub-devices."""

    def __init__(
        self,
        hass: HomeAssistant,
        api: RedfishApi,
        system_id: str,
        options: SubdeviceOptions,
        polling_seconds: int,
    ) -> None:
        interval = max(int(polling_seconds), UPDATE_INTERVAL_NORMAL)
        super().__init__(
            hass,
            logger=_LOGGER,
            name=f"{DOMAIN}_{system_id}_hardware",
            update_interval=timedelta(seconds=interval),
        )
        self.api = api
        self.system_id = system_id
        self.options = options

    async def _async_update_data(self) -> HardwareInventorySnapshot:
        prev = self.data or HardwareInventorySnapshot()
        processors = prev.processors
        memory = prev.memory
        drives = prev.drives
        pcie_devices = prev.pcie_devices
        processors_ok = True
        memory_ok = True
        drives_ok = True
        pcie_ok = True
        errors: list[Exception] = []
        enabled_count = 0

        try:
            if self.options.enable_cpus:
                enabled_count += 1
                try:
                    processors = await self.hass.async_add_executor_job(
                        self.api.get_processors, self.system_id
                    )
                except InvalidCredentialsError:
                    raise
                except Exception as err:
                    processors_ok = False
                    errors.append(err)
                    _LOGGER.warning("Failed updating CPUs for %s: %s", self.system_id, err)

            if self.options.enable_memory:
                enabled_count += 1
                try:
                    memory = await self.hass.async_add_executor_job(
                        self.api.get_memory_modules, self.system_id
                    )
                except InvalidCredentialsError:
                    raise
                except Exception as err:
                    memory_ok = False
                    errors.append(err)
                    _LOGGER.warning("Failed updating RAM DIMMs for %s: %s", self.system_id, err)

            if self.options.enable_disks:
                enabled_count += 1
                try:
                    drives = await self.hass.async_add_executor_job(
                        self.api.get_storage_drives, self.system_id
                    )
                except InvalidCredentialsError:
                    raise
                except Exception as err:
                    drives_ok = False
                    errors.append(err)
                    _LOGGER.warning("Failed updating Disks for %s: %s", self.system_id, err)

            if self.options.enable_pcie:
                enabled_count += 1
                try:
                    pcie_devices = await self.hass.async_add_executor_job(
                        self.api.get_pcie_devices, self.system_id
                    )
                except InvalidCredentialsError:
                    raise
                except Exception as err:
                    pcie_ok = False
                    errors.append(err)
                    _LOGGER.warning("Failed updating PCIe devices for %s: %s", self.system_id, err)

            if enabled_count > 0 and len(errors) == enabled_count:
                raise UpdateFailed(
                    f"All hardware sub-device updates failed for {self.system_id}: {errors[0]}"
                ) from errors[0]

            return HardwareInventorySnapshot(
                processors=processors,
                memory=memory,
                drives=drives,
                pcie_devices=pcie_devices,
                processors_ok=processors_ok,
                memory_ok=memory_ok,
                drives_ok=drives_ok,
                pcie_ok=pcie_ok,
            )
        except InvalidCredentialsError as err:
            raise ConfigEntryAuthFailed from err
        except UpdateFailed:
            raise
        except Exception as err:
            raise UpdateFailed(
                f"Error fetching hardware sub-devices for {self.system_id}: {err}"
            ) from err


class SystemStatusCoordinator(DataUpdateCoordinator[SystemStatusSnapshot]):
    """Fast 5-second coordinator polling PowerState & Health in 1 GET for an Embedded System."""

    def __init__(
        self,
        hass: HomeAssistant,
        api: RedfishApi,
        system_id: str,
    ) -> None:
        super().__init__(
            hass,
            logger=_LOGGER,
            name=f"{DOMAIN}_{system_id}_status",
            update_interval=timedelta(seconds=SERVER_POWER_STATUS_POOL),
        )
        self.api = api
        self.system_id = system_id

    async def _async_update_data(self) -> SystemStatusSnapshot:
        try:
            power_state, health = await self.hass.async_add_executor_job(
                self.api.get_system_status, self.system_id
            )
            return SystemStatusSnapshot(
                system_id=self.system_id,
                power_state=power_state,
                health=health,
            )
        except InvalidCredentialsError as err:
            raise ConfigEntryAuthFailed from err
        except (RuntimeError, TimeoutError) as err:
            raise UpdateFailed(
                f"Timeout updating system status for {self.system_id}: {err}"
            ) from err
        except Exception as err:
            raise UpdateFailed(
                f"Error updating system status for {self.system_id}: {err}"
            ) from err


class SystemBootCoordinator(DataUpdateCoordinator[BootInfo]):
    """Coordinator polling Next Boot Override settings for a System.Embedded."""

    def __init__(
        self,
        hass: HomeAssistant,
        api: RedfishApi,
        system_id: str,
        polling_seconds: int,
    ) -> None:
        interval = max(int(polling_seconds), 30)
        super().__init__(
            hass,
            logger=_LOGGER,
            name=f"{DOMAIN}_{system_id}_boot",
            update_interval=timedelta(seconds=interval),
        )
        self.api = api
        self.system_id = system_id

    async def _async_update_data(self) -> BootInfo:
        try:
            return await self.hass.async_add_executor_job(
                self.api.get_boot_info, self.system_id
            )
        except InvalidCredentialsError as err:
            raise ConfigEntryAuthFailed from err
        except Exception as err:
            raise UpdateFailed(
                f"Error fetching boot override info for {self.system_id}: {err}"
            ) from err


class ManagerCoordinator(DataUpdateCoordinator[ManagerSnapshot]):
    """Coordinator polling iDRAC Manager health, firmware, and EventService/SSE status."""

    def __init__(
        self,
        hass: HomeAssistant,
        api: RedfishApi,
        manager_id: str,
        polling_seconds: int,
    ) -> None:
        interval = max(int(polling_seconds), UPDATE_INTERVAL_NORMAL)
        super().__init__(
            hass,
            logger=_LOGGER,
            name=f"{DOMAIN}_{manager_id}_manager",
            update_interval=timedelta(seconds=interval),
        )
        self.api = api
        self.manager_id = manager_id
        self._cached_sse: SSESupportInfo | None = None

    async def _async_update_data(self) -> ManagerSnapshot:
        try:
            info = await self.hass.async_add_executor_job(
                self.api.get_manager_info, self.manager_id
            )
            if self._cached_sse is None:
                self._cached_sse = await self.hass.async_add_executor_job(
                    self.api.check_sse_support
                )
            return ManagerSnapshot(info=info, sse=self._cached_sse)
        except InvalidCredentialsError as err:
            raise ConfigEntryAuthFailed from err
        except Exception as err:
            raise UpdateFailed(f"Error fetching iDRAC Manager {self.manager_id}: {err}") from err


class ChassisTelemetryCoordinator(DataUpdateCoordinator[ChassisTelemetrySnapshot]):
    """Coordinator polling shared ThermalTelemetry & PowerTelemetry once per Chassis."""

    def __init__(
        self,
        hass: HomeAssistant,
        api: RedfishApi,
        system_id: str,
        chassis_id: str,
        polling_seconds: int,
    ) -> None:
        super().__init__(
            hass,
            logger=_LOGGER,
            name=f"{DOMAIN}_{chassis_id}_chassis_telemetry",
            update_interval=timedelta(seconds=max(int(polling_seconds), 5)),
        )
        self.api = api
        self.system_id = system_id
        self.chassis_id = chassis_id

    async def _async_update_data(self) -> ChassisTelemetrySnapshot:
        prev = self.data or ChassisTelemetrySnapshot()
        thermal = prev.thermal
        power = prev.power
        thermal_ok = True
        power_ok = True
        errors: list[Exception] = []

        try:
            try:
                thermal = await self.hass.async_add_executor_job(
                    self.api.get_thermal_telemetry, self.system_id
                )
            except InvalidCredentialsError:
                raise
            except (RuntimeError, TimeoutError) as err:
                thermal_ok = False
                errors.append(err)
                _LOGGER.error("Timeout updating ThermalTelemetry for %s", self.chassis_id)
            except Exception as err:
                thermal_ok = False
                errors.append(err)
                _LOGGER.warning("Error reading ThermalTelemetry for %s: %s", self.chassis_id, err)

            try:
                power = await self.hass.async_add_executor_job(
                    self.api.get_power_telemetry, self.system_id
                )
            except InvalidCredentialsError:
                raise
            except (RuntimeError, TimeoutError) as err:
                power_ok = False
                errors.append(err)
                _LOGGER.error("Timeout updating PowerTelemetry for %s", self.chassis_id)
            except Exception as err:
                power_ok = False
                errors.append(err)
                _LOGGER.warning("Error reading PowerTelemetry for %s: %s", self.chassis_id, err)

            if not thermal_ok and not power_ok:
                raise UpdateFailed(
                    f"All chassis telemetry updates failed for {self.chassis_id}: {errors[0]}"
                ) from errors[0]

            return ChassisTelemetrySnapshot(
                thermal=thermal,
                power=power,
                thermal_ok=thermal_ok,
                power_ok=power_ok,
            )
        except InvalidCredentialsError as err:
            raise ConfigEntryAuthFailed from err
        except UpdateFailed:
            raise
        except Exception as err:
            raise UpdateFailed(
                f"Error fetching chassis telemetry for {self.chassis_id}: {err}"
            ) from err


def parse_polling_seconds(raw_delay: Any, default: int = 30) -> int:
    """Safely parse user-configured polling delay into a positive integer."""
    try:
        val = int(raw_delay)
        return max(val, 5)
    except (TypeError, ValueError):
        return default
