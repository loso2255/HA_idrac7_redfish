"""Abstract RedfishApi interface implemented by all Dell iDRAC generation adapters."""
from __future__ import annotations

from abc import ABC, abstractmethod
from types import TracebackType

from .models import (
    BootInfo,
    DiscoveredEndpoint,
    DriveReading,
    IdracVersion,
    ManagerInfo,
    MemoryReading,
    PCIeDeviceReading,
    PowerTelemetry,
    ProcessorReading,
    RedfishDiscoveryInfo,
    SSESupportInfo,
    SystemInfo,
    ThermalTelemetry,
)
from .transport import RedfishTransport


class RedfishApi(ABC):
    """Deep, generation-agnostic interface for Dell iDRAC Redfish operations.

    Callers pass `system_id` (or `manager_id`) across a compact surface of
    domain methods; generation adapters hide chassis resolution, collection
    expansion, legacy vs modern schemas, and precondition headers behind this seam.
    """

    def __init__(self, transport: RedfishTransport) -> None:
        self._transport = transport

    @property
    @abstractmethod
    def version(self) -> IdracVersion:
        """Return the iDRAC Generation handled by this adapter."""

    @property
    def transport(self) -> RedfishTransport:
        """Return the underlying thread-safe HTTP transport."""
        return self._transport

    def close(self) -> None:
        """Log out of the active Redfish Session and release sockets."""
        self._transport.close()

    def __enter__(self) -> RedfishApi:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.close()

    # ------------------------------------------------------------------
    # Discovery & Static Identity
    # ------------------------------------------------------------------

    @abstractmethod
    def get_redfish_info(self) -> RedfishDiscoveryInfo:
        """Discover ServiceTag, Redfish version, Embedded Systems, and iDRAC Controllers."""

    @abstractmethod
    def get_service_tag(self) -> str:
        """Retrieve the Dell ServiceTag of the server."""

    @abstractmethod
    def get_embedded_systems(self) -> list[DiscoveredEndpoint]:
        """List all Embedded System members exposed by Redfish."""

    @abstractmethod
    def get_embedded_managers(self) -> list[DiscoveredEndpoint]:
        """List all iDRAC Controller members exposed by Redfish."""

    @abstractmethod
    def get_system_info(self, system_id: str) -> SystemInfo:
        """Retrieve static hardware, BIOS, and memory summary details for an Embedded System."""

    @abstractmethod
    def get_manager_info(self, manager_id: str) -> ManagerInfo:
        """Retrieve model, health, and firmware details for an iDRAC Controller."""

    # ------------------------------------------------------------------
    # System State & Health
    # ------------------------------------------------------------------

    @abstractmethod
    def get_power_state(self, system_id: str) -> str | None:
        """Retrieve the current power state ('On', 'Off', etc.) of an Embedded System."""

    @abstractmethod
    def get_health_status(self, system_id: str) -> str | None:
        """Retrieve the rollup health status ('OK', 'Warning', 'Critical') of an Embedded System."""

    def get_system_status(self, system_id: str) -> tuple[str | None, str | None]:
        """Retrieve `(power_state, health_status)` together for an Embedded System."""
        return self.get_power_state(system_id), self.get_health_status(system_id)

    # ------------------------------------------------------------------
    # Chassis Telemetry (Thermal & Power)
    # ------------------------------------------------------------------

    @abstractmethod
    def get_thermal_telemetry(self, system_id: str) -> ThermalTelemetry:
        """Retrieve combined cooling fan and temperature readings for an Embedded System."""

    @abstractmethod
    def get_power_telemetry(self, system_id: str) -> PowerTelemetry:
        """Retrieve combined power consumption and PSU telemetry for an Embedded System."""

    # ------------------------------------------------------------------
    # Populated Sub-Devices (CPUs, RAM DIMMs, Physical Drives, PCIe Devices)
    # ------------------------------------------------------------------

    @abstractmethod
    def get_processors(self, system_id: str) -> dict[str, ProcessorReading]:
        """Retrieve populated CPU sockets and their telemetry, keyed by processor ID."""

    @abstractmethod
    def get_memory_modules(self, system_id: str) -> dict[str, MemoryReading]:
        """Retrieve populated RAM modules (DIMMs) and their telemetry, keyed by DIMM ID."""

    @abstractmethod
    def get_storage_drives(self, system_id: str) -> dict[str, DriveReading]:
        """Retrieve populated physical drives (HDD/SSD/NVMe), keyed by drive ID."""

    @abstractmethod
    def get_pcie_devices(self, system_id: str) -> dict[str, PCIeDeviceReading]:
        """Retrieve populated PCIe devices and their telemetry, keyed by PCIe device ID."""

    # ------------------------------------------------------------------
    # Commands: Power Actions, Boot Override & Manager Reset
    # ------------------------------------------------------------------

    @abstractmethod
    def get_available_power_actions(self, system_id: str) -> list[str]:
        """Auto-detect allowable ComputerSystem.Reset actions from Redfish (no fallback)."""

    @abstractmethod
    def trigger_power_action(self, system_id: str, action: str) -> None:
        """Execute a ComputerSystem.Reset POST action on an Embedded System."""

    @abstractmethod
    def get_available_manager_reset_actions(self, manager_id: str) -> list[str]:
        """Auto-detect allowable Manager.Reset actions from Redfish (no fallback)."""

    @abstractmethod
    def trigger_manager_reset(
        self, manager_id: str, reset_type: str = "GracefulRestart"
    ) -> None:
        """Execute a Manager.Reset POST action on an iDRAC Controller."""

    @abstractmethod
    def get_boot_info(self, system_id: str) -> BootInfo:
        """Retrieve current Boot Override settings and allowable boot targets."""

    @abstractmethod
    def set_next_boot_device(
        self,
        system_id: str,
        target: str,
        enabled: str = "Once",
        mode: str | None = None,
    ) -> None:
        """Configure the Next Boot Override target (e.g. 'Pxe', 'BiosSetup', 'Hdd', 'None')."""

    # ------------------------------------------------------------------
    # EventService / SSE Inspection
    # ------------------------------------------------------------------

    @abstractmethod
    def check_sse_support(self) -> SSESupportInfo:
        """Check whether the iDRAC EventService supports Server-Sent Events."""
