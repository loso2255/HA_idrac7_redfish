"""Generic coordinator-backed entity bases and declarative MetricSpec definitions."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.components.sensor import SensorEntity, SensorEntityDescription
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity, DataUpdateCoordinator


def health_is_problem(health: str | None) -> bool | None:
    """Return True if Redfish health is not 'OK', False if 'OK', or None if unknown."""
    if health is None:
        return None
    return health.upper() != "OK"


@dataclass(frozen=True, slots=True)
class MetricSpec:
    """Declarative specification mapping a typed model field to a Home Assistant Sensor."""

    suffix: str
    description: SensorEntityDescription
    value_fn: Callable[[Any], Any]
    attrs_fn: Callable[[Any], dict[str, Any]] | None = None


class GenericHealthBinarySensor(
    CoordinatorEntity[DataUpdateCoordinator[Any]], BinarySensorEntity
):
    """Health problem BinarySensor attached to a Populated Sub-Device or Chassis Unit."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: DataUpdateCoordinator[Any],
        unique_id: str,
        device_info: DeviceInfo,
        extractor: Callable[[Any], Any | None],
        problem_fn: Callable[[Any], bool | None],
        attrs_fn: Callable[[Any], dict[str, Any]],
        category_ok_fn: Callable[[Any], bool] | None = None,
    ) -> None:
        super().__init__(coordinator)
        self._attr_device_info = device_info
        self._attr_unique_id = unique_id
        self._extractor = extractor
        self._problem_fn = problem_fn
        self._attrs_fn = attrs_fn
        self._category_ok_fn = category_ok_fn
        self.entity_description = BinarySensorEntityDescription(
            key="health_status",
            name="Health Status",
            device_class=BinarySensorDeviceClass.PROBLEM,
        )

    @property
    def available(self) -> bool:
        data = self.coordinator.data
        if not super().available or data is None:
            return False
        if self._category_ok_fn is not None and not self._category_ok_fn(data):
            return False
        return self._extractor(data) is not None

    @property
    def is_on(self) -> bool | None:
        if self.coordinator.data is None:
            return None
        item = self._extractor(self.coordinator.data)
        if item is None:
            return None
        return self._problem_fn(item)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        if self.coordinator.data is None:
            return {}
        item = self._extractor(self.coordinator.data)
        if item is None:
            return {}
        return {k: v for k, v in self._attrs_fn(item).items() if v is not None}


class GenericMetricSensor(
    CoordinatorEntity[DataUpdateCoordinator[Any]], SensorEntity
):
    """Numeric or diagnostic Sensor attached to a Populated Sub-Device or Chassis Unit."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: DataUpdateCoordinator[Any],
        unique_id: str,
        device_info: DeviceInfo,
        description: SensorEntityDescription,
        extractor: Callable[[Any], Any | None],
        value_fn: Callable[[Any], Any],
        attrs_fn: Callable[[Any], dict[str, Any]] | None = None,
        category_ok_fn: Callable[[Any], bool] | None = None,
    ) -> None:
        super().__init__(coordinator)
        self._attr_device_info = device_info
        self._attr_unique_id = unique_id
        self.entity_description = description
        self._extractor = extractor
        self._value_fn = value_fn
        self._attrs_fn = attrs_fn
        self._category_ok_fn = category_ok_fn

    @property
    def available(self) -> bool:
        data = self.coordinator.data
        if not super().available or data is None:
            return False
        if self._category_ok_fn is not None and not self._category_ok_fn(data):
            return False
        item = self._extractor(data)
        return item is not None and self._value_fn(item) is not None

    @property
    def native_value(self) -> Any:
        if self.coordinator.data is None:
            return None
        item = self._extractor(self.coordinator.data)
        if item is None:
            return None
        return self._value_fn(item)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        if self._attrs_fn is None or self.coordinator.data is None:
            return {}
        item = self._extractor(self.coordinator.data)
        if item is None:
            return {}
        return {k: v for k, v in self._attrs_fn(item).items() if v is not None}


def build_metric_entities(
    *,
    coordinator: DataUpdateCoordinator[Any],
    prefix: str,
    device_info: Any,
    initial_item: Any | None,
    extractor: Callable[[Any], Any | None],
    specs: Sequence[MetricSpec],
    persisted_unique_ids: frozenset[str],
    category_ok_fn: Callable[[Any], bool] | None = None,
) -> list[GenericMetricSensor]:
    """Instantiate GenericMetricSensor entities for every MetricSpec with a value or persisted ID."""
    entities: list[GenericMetricSensor] = []
    for spec in specs:
        uid = f"{prefix}_{spec.suffix}"
        current_val = spec.value_fn(initial_item) if initial_item is not None else None
        if current_val is not None or uid in persisted_unique_ids:
            entities.append(
                GenericMetricSensor(
                    coordinator=coordinator,
                    unique_id=uid,
                    device_info=device_info,
                    description=spec.description,
                    extractor=extractor,
                    value_fn=spec.value_fn,
                    attrs_fn=spec.attrs_fn,
                    category_ok_fn=category_ok_fn,
                )
            )
    return entities
