"""Declarative entity builders for Populated Sub-Devices (CPU, RAM, Disk, PCIe)."""
from __future__ import annotations

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    EntityCategory,
    PERCENTAGE,
    UnitOfDataRate,
    UnitOfFrequency,
    UnitOfInformation,
    UnitOfPower,
    UnitOfTemperature,
)

from ..coordinator import SystemRuntimeData
from ..devices import (
    build_cpu_device_info,
    build_drive_device_info,
    build_memory_device_info,
    build_pcie_device_info,
)
from .base import (
    GenericHealthBinarySensor,
    GenericMetricSensor,
    MetricSpec,
    build_metric_entities,
    health_is_problem,
)

CPU_METRICS: tuple[MetricSpec, ...] = (
    MetricSpec(
        suffix="temperature",
        description=SensorEntityDescription(
            key="cpu_temperature",
            name="Temperature",
            device_class=SensorDeviceClass.TEMPERATURE,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        ),
        value_fn=lambda c: c.temperature_celsius,
    ),
    MetricSpec(
        suffix="power",
        description=SensorEntityDescription(
            key="cpu_power",
            name="Power Draw",
            device_class=SensorDeviceClass.POWER,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement=UnitOfPower.WATT,
        ),
        value_fn=lambda c: c.power_watts,
    ),
    MetricSpec(
        suffix="cores",
        description=SensorEntityDescription(
            key="cpu_cores",
            name="Total Cores",
            icon="mdi:cpu-64-bit",
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        value_fn=lambda c: c.total_cores,
        attrs_fn=lambda c: {
            "total_threads": c.total_threads,
            "architecture": c.architecture,
            "instruction_set": c.instruction_set,
        },
    ),
    MetricSpec(
        suffix="max_speed",
        description=SensorEntityDescription(
            key="cpu_max_speed",
            name="Max Clock Speed",
            device_class=SensorDeviceClass.FREQUENCY,
            native_unit_of_measurement=UnitOfFrequency.MEGAHERTZ,
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        value_fn=lambda c: c.operating_speed_mhz or c.max_speed_mhz,
        attrs_fn=lambda c: {"max_speed_mhz": c.max_speed_mhz},
    ),
)

MEMORY_METRICS: tuple[MetricSpec, ...] = (
    MetricSpec(
        suffix="capacity",
        description=SensorEntityDescription(
            key="ram_capacity",
            name="Capacity",
            icon="mdi:memory",
            device_class=SensorDeviceClass.DATA_SIZE,
            native_unit_of_measurement=UnitOfInformation.MEBIBYTES,
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        value_fn=lambda m: m.capacity_mib,
        attrs_fn=lambda m: {
            "memory_type": m.memory_device_type,
            "error_correction": m.error_correction,
            "rank_count": m.rank_count,
        },
    ),
    MetricSpec(
        suffix="speed",
        description=SensorEntityDescription(
            key="ram_speed",
            name="Operating Speed",
            device_class=SensorDeviceClass.FREQUENCY,
            native_unit_of_measurement=UnitOfFrequency.MEGAHERTZ,
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        value_fn=lambda m: m.operating_speed_mhz,
    ),
    MetricSpec(
        suffix="temperature",
        description=SensorEntityDescription(
            key="ram_temperature",
            name="Temperature",
            device_class=SensorDeviceClass.TEMPERATURE,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        ),
        value_fn=lambda m: m.temperature_celsius,
    ),
    MetricSpec(
        suffix="power",
        description=SensorEntityDescription(
            key="ram_power",
            name="Power Draw",
            device_class=SensorDeviceClass.POWER,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement=UnitOfPower.WATT,
        ),
        value_fn=lambda m: m.power_watts,
    ),
)

DRIVE_METRICS: tuple[MetricSpec, ...] = (
    MetricSpec(
        suffix="capacity",
        description=SensorEntityDescription(
            key="disk_capacity",
            name="Capacity",
            icon="mdi:harddisk",
            device_class=SensorDeviceClass.DATA_SIZE,
            native_unit_of_measurement=UnitOfInformation.GIGABYTES,
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        value_fn=lambda d: d.capacity_gb,
        attrs_fn=lambda d: {
            "capacity_bytes": d.capacity_bytes,
            "protocol": d.protocol,
            "media_type": d.media_type,
            "rotation_speed_rpm": d.rotation_speed_rpm,
            "controller_id": d.controller_id,
        },
    ),
    MetricSpec(
        suffix="media_life",
        description=SensorEntityDescription(
            key="disk_media_life",
            name="Media Life Left",
            icon="mdi:heart-pulse",
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement=PERCENTAGE,
        ),
        value_fn=lambda d: d.predicted_media_life_left_percent,
    ),
    MetricSpec(
        suffix="temperature",
        description=SensorEntityDescription(
            key="disk_temperature",
            name="Temperature",
            device_class=SensorDeviceClass.TEMPERATURE,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        ),
        value_fn=lambda d: d.temperature_celsius,
    ),
    MetricSpec(
        suffix="power",
        description=SensorEntityDescription(
            key="disk_power",
            name="Power Draw",
            device_class=SensorDeviceClass.POWER,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement=UnitOfPower.WATT,
        ),
        value_fn=lambda d: d.power_watts,
    ),
    MetricSpec(
        suffix="link_speed",
        description=SensorEntityDescription(
            key="disk_link_speed",
            name="Negotiated Link Speed",
            device_class=SensorDeviceClass.DATA_RATE,
            native_unit_of_measurement=UnitOfDataRate.GIGABITS_PER_SECOND,
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        value_fn=lambda d: d.negotiated_speed_gbs,
        attrs_fn=lambda d: {"capable_speed_gbs": d.capable_speed_gbs},
    ),
)

PCIE_METRICS: tuple[MetricSpec, ...] = (
    MetricSpec(
        suffix="temperature",
        description=SensorEntityDescription(
            key="pcie_temperature",
            name="Temperature",
            device_class=SensorDeviceClass.TEMPERATURE,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        ),
        value_fn=lambda p: p.temperature_celsius,
    ),
    MetricSpec(
        suffix="power",
        description=SensorEntityDescription(
            key="pcie_power",
            name="Power Draw",
            device_class=SensorDeviceClass.POWER,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement=UnitOfPower.WATT,
        ),
        value_fn=lambda p: p.power_watts,
    ),
    MetricSpec(
        suffix="lanes",
        description=SensorEntityDescription(
            key="pcie_lanes",
            name="PCIe Lanes In Use",
            icon="mdi:expansion-card",
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        value_fn=lambda p: p.lanes_in_use,
        attrs_fn=lambda p: {
            "max_lanes": p.max_lanes,
            "pcie_generation": p.pcie_type,
            "slot_type": p.slot_type,
            "device_type": p.device_type,
        },
    ),
)


def build_subdevice_binary_sensors(
    sys_runtime: SystemRuntimeData,
) -> list[GenericHealthBinarySensor]:
    """Create Health Status binary sensors for all populated CPUs, DIMMs, Disks, and PCIe cards."""
    coord = sys_runtime.hardware_coordinator
    if coord is None or coord.data is None:
        return []

    tag = sys_runtime.service_tag
    sys_id = sys_runtime.system_id
    parent_id = sys_runtime.device_entry_id
    entities: list[GenericHealthBinarySensor] = []

    for cpu_id, cpu in coord.data.processors.items():
        entities.append(
            GenericHealthBinarySensor(
                coordinator=coord,
                unique_id=f"{tag}_{sys_id}_cpu_{cpu_id}_health",
                device_info=build_cpu_device_info(tag, sys_id, cpu, parent_device_id=parent_id),
                extractor=lambda snap, cid=cpu_id: snap.processors.get(cid),
                problem_fn=lambda item: health_is_problem(item.health),
                attrs_fn=lambda item: {
                    "health": item.health,
                    "state": item.state,
                    "socket": item.socket,
                    "architecture": item.architecture,
                    "instruction_set": item.instruction_set,
                },
                category_ok_fn=lambda snap: snap.processors_ok,
            )
        )

    for dimm_id, dimm in coord.data.memory.items():
        entities.append(
            GenericHealthBinarySensor(
                coordinator=coord,
                unique_id=f"{tag}_{sys_id}_ram_{dimm_id}_health",
                device_info=build_memory_device_info(tag, sys_id, dimm, parent_device_id=parent_id),
                extractor=lambda snap, mid=dimm_id: snap.memory.get(mid),
                problem_fn=lambda item: health_is_problem(item.health),
                attrs_fn=lambda item: {
                    "health": item.health,
                    "state": item.state,
                    "device_locator": item.device_locator,
                    "memory_type": item.memory_device_type,
                    "error_correction": item.error_correction,
                    "rank_count": item.rank_count,
                },
                category_ok_fn=lambda snap: snap.memory_ok,
            )
        )

    for drive_id, drive in coord.data.drives.items():
        entities.append(
            GenericHealthBinarySensor(
                coordinator=coord,
                unique_id=f"{tag}_{sys_id}_disk_{drive_id}_health",
                device_info=build_drive_device_info(tag, sys_id, drive, parent_device_id=parent_id),
                extractor=lambda snap, did=drive_id: snap.drives.get(did),
                problem_fn=lambda item: (
                    True if item.failure_predicted else health_is_problem(item.health)
                ),
                attrs_fn=lambda item: {
                    "health": item.health,
                    "state": item.state,
                    "controller_id": item.controller_id,
                    "protocol": item.protocol,
                    "media_type": item.media_type,
                    "failure_predicted": item.failure_predicted,
                },
                category_ok_fn=lambda snap: snap.drives_ok,
            )
        )

    for pcie_id, pcie in coord.data.pcie_devices.items():
        entities.append(
            GenericHealthBinarySensor(
                coordinator=coord,
                unique_id=f"{tag}_{sys_id}_pcie_{pcie_id}_health",
                device_info=build_pcie_device_info(tag, sys_id, pcie, parent_device_id=parent_id),
                extractor=lambda snap, pid=pcie_id: snap.pcie_devices.get(pid),
                problem_fn=lambda item: health_is_problem(item.health),
                attrs_fn=lambda item: {
                    "health": item.health,
                    "state": item.state,
                    "device_type": item.device_type,
                    "pcie_generation": item.pcie_type,
                    "slot_type": item.slot_type,
                },
                category_ok_fn=lambda snap: snap.pcie_ok,
            )
        )

    return entities


def build_subdevice_sensors(
    sys_runtime: SystemRuntimeData,
    persisted_unique_ids: frozenset[str] = frozenset(),
) -> list[GenericMetricSensor]:
    """Create telemetry and metric sensors for populated CPUs, DIMMs, Disks, and PCIe cards."""
    coord = sys_runtime.hardware_coordinator
    if coord is None or coord.data is None:
        return []

    tag = sys_runtime.service_tag
    sys_id = sys_runtime.system_id
    parent_id = sys_runtime.device_entry_id
    entities: list[GenericMetricSensor] = []

    for cpu_id, cpu in coord.data.processors.items():
        entities.extend(
            build_metric_entities(
                coordinator=coord,
                prefix=f"{tag}_{sys_id}_cpu_{cpu_id}",
                device_info=build_cpu_device_info(tag, sys_id, cpu, parent_device_id=parent_id),
                initial_item=cpu,
                extractor=lambda snap, cid=cpu_id: snap.processors.get(cid),
                specs=CPU_METRICS,
                persisted_unique_ids=persisted_unique_ids,
                category_ok_fn=lambda snap: snap.processors_ok,
            )
        )

    for dimm_id, dimm in coord.data.memory.items():
        entities.extend(
            build_metric_entities(
                coordinator=coord,
                prefix=f"{tag}_{sys_id}_ram_{dimm_id}",
                device_info=build_memory_device_info(tag, sys_id, dimm, parent_device_id=parent_id),
                initial_item=dimm,
                extractor=lambda snap, mid=dimm_id: snap.memory.get(mid),
                specs=MEMORY_METRICS,
                persisted_unique_ids=persisted_unique_ids,
                category_ok_fn=lambda snap: snap.memory_ok,
            )
        )

    for drive_id, drive in coord.data.drives.items():
        entities.extend(
            build_metric_entities(
                coordinator=coord,
                prefix=f"{tag}_{sys_id}_disk_{drive_id}",
                device_info=build_drive_device_info(tag, sys_id, drive, parent_device_id=parent_id),
                initial_item=drive,
                extractor=lambda snap, did=drive_id: snap.drives.get(did),
                specs=DRIVE_METRICS,
                persisted_unique_ids=persisted_unique_ids,
                category_ok_fn=lambda snap: snap.drives_ok,
            )
        )

    for pcie_id, pcie in coord.data.pcie_devices.items():
        entities.extend(
            build_metric_entities(
                coordinator=coord,
                prefix=f"{tag}_{sys_id}_pcie_{pcie_id}",
                device_info=build_pcie_device_info(tag, sys_id, pcie, parent_device_id=parent_id),
                initial_item=pcie,
                extractor=lambda snap, pid=pcie_id: snap.pcie_devices.get(pid),
                specs=PCIE_METRICS,
                persisted_unique_ids=persisted_unique_ids,
                category_ok_fn=lambda snap: snap.pcie_ok,
            )
        )

    return entities
