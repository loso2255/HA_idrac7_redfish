"""Declarative entity builders for standalone Chassis Units (Cooling Fans & PSUs)."""
from __future__ import annotations

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfElectricPotential, UnitOfPower

from ..connectors import FanReading, PSUReading
from ..coordinator import ChassisTelemetrySnapshot, IdracEntryRuntimeData
from .base import (
    GenericHealthBinarySensor,
    GenericMetricSensor,
    MetricSpec,
    build_metric_entities,
    health_is_problem,
)


def _psu_is_problem(psu: PSUReading) -> bool | None:
    if psu.health is not None and psu.health.upper() != "OK":
        return True
    if psu.state is not None and psu.state.strip().lower() not in (
        "enabled",
        "standbyoffline",
    ):
        return True
    return health_is_problem(psu.health)


PSU_METRICS: tuple[MetricSpec, ...] = (
    MetricSpec(
        suffix="voltage",
        description=SensorEntityDescription(
            key="psu_input_voltage",
            name="Input Voltage",
            icon="mdi:power-plug",
            device_class=SensorDeviceClass.VOLTAGE,
            state_class=SensorStateClass.MEASUREMENT,
            native_unit_of_measurement=UnitOfElectricPotential.VOLT,
        ),
        value_fn=lambda p: p.line_input_voltage,
    ),
    MetricSpec(
        suffix="capacity",
        description=SensorEntityDescription(
            key="psu_rated_capacity",
            name="Rated Capacity",
            icon="mdi:flash",
            device_class=SensorDeviceClass.POWER,
            native_unit_of_measurement=UnitOfPower.WATT,
            entity_category=EntityCategory.DIAGNOSTIC,
        ),
        value_fn=lambda p: p.power_capacity_watts,
    ),
)


def build_chassis_unit_binary_sensors(
    runtime: IdracEntryRuntimeData,
) -> list[GenericHealthBinarySensor]:
    """Create Health Status binary sensors for standalone Chassis Cooling Fans and PSUs."""
    tag = runtime.service_tag
    entities: list[GenericHealthBinarySensor] = []

    for ch_id, ch_unit in runtime.chassis_units.items():
        coord = ch_unit.coordinator

        for fan_id, dev_info in ch_unit.fan_devices.items():
            cooled = list(ch_unit.fan_cooled_systems.get(fan_id, ()))
            entities.append(
                GenericHealthBinarySensor(
                    coordinator=coord,
                    unique_id=f"{tag}_chassis_{ch_id}_fan_{fan_id}_health",
                    device_info=dev_info,
                    extractor=lambda snap, fid=fan_id: snap.thermal.fans.get(fid),
                    problem_fn=lambda item: health_is_problem(item.health),
                    attrs_fn=lambda item, cid=ch_id, csys=cooled: {
                        "health": item.health,
                        "state": item.state,
                        "chassis_id": cid,
                        "cooled_systems": csys,
                    },
                    category_ok_fn=lambda snap: snap.thermal_ok,
                )
            )

        for psu_id, dev_info in ch_unit.psu_devices.items():
            powered = list(ch_unit.psu_powered_systems.get(psu_id, ()))
            entities.append(
                GenericHealthBinarySensor(
                    coordinator=coord,
                    unique_id=f"{tag}_chassis_{ch_id}_psu_{psu_id}_health",
                    device_info=dev_info,
                    extractor=lambda snap, pid=psu_id: snap.power.psus.get(pid),
                    problem_fn=_psu_is_problem,
                    attrs_fn=lambda item, cid=ch_id, psys=powered: {
                        "health": item.health,
                        "state": item.state,
                        "chassis_id": cid,
                        "powered_systems": psys,
                    },
                    category_ok_fn=lambda snap: snap.power_ok,
                )
            )

    return entities


def build_chassis_unit_sensors(
    runtime: IdracEntryRuntimeData,
) -> list[GenericMetricSensor]:
    """Create telemetry sensors for standalone Chassis Cooling Fans and PSUs.

    - Cooling Fan: Speed (`RPM` or `%`)
    - PSU: Input Voltage (`V`) and Rated Capacity (`W`, diagnostic) — total output
      power draw (`PowerConsumedWatts`) stays on the Embedded System device.
    """
    tag = runtime.service_tag
    persisted = runtime.persisted_unique_ids
    entities: list[GenericMetricSensor] = []

    for ch_id, ch_unit in runtime.chassis_units.items():
        coord = ch_unit.coordinator
        snap: ChassisTelemetrySnapshot | None = coord.data

        for fan_id, dev_info in ch_unit.fan_devices.items():
            fan: FanReading | None = snap.thermal.fans.get(fan_id) if snap else None
            units = fan.units if fan and fan.units else "RPM"
            fan_specs = (
                MetricSpec(
                    suffix="speed",
                    description=SensorEntityDescription(
                        key="fan_speed",
                        name="Speed",
                        icon="mdi:fan",
                        state_class=SensorStateClass.MEASUREMENT,
                        native_unit_of_measurement=units,
                    ),
                    value_fn=lambda f: f.speed_rpm,
                ),
            )
            entities.extend(
                build_metric_entities(
                    coordinator=coord,
                    prefix=f"{tag}_chassis_{ch_id}_fan_{fan_id}",
                    device_info=dev_info,
                    initial_item=fan,
                    extractor=lambda s, fid=fan_id: s.thermal.fans.get(fid),
                    specs=fan_specs,
                    persisted_unique_ids=persisted,
                    category_ok_fn=lambda s: s.thermal_ok,
                )
            )

        for psu_id, dev_info in ch_unit.psu_devices.items():
            psu: PSUReading | None = snap.power.psus.get(psu_id) if snap else None
            entities.extend(
                build_metric_entities(
                    coordinator=coord,
                    prefix=f"{tag}_chassis_{ch_id}_psu_{psu_id}",
                    device_info=dev_info,
                    initial_item=psu,
                    extractor=lambda s, pid=psu_id: s.power.psus.get(pid),
                    specs=PSU_METRICS,
                    persisted_unique_ids=persisted,
                    category_ok_fn=lambda s: s.power_ok,
                )
            )

    return entities
