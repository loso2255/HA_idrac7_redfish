"""Pure Redfish JSON parsing and normalization utilities (no I/O, no Home Assistant deps)."""
from __future__ import annotations

import math
import re
from typing import Any

_CPU_DIE_TEMP_RE = re.compile(
    r"^\s*(?:cpu|proc(?:essor)?)\s*0*(\d+)\s*(?:temp(?:erature)?)?\s*$",
    re.IGNORECASE,
)


def tail_id(odata_id: str) -> str:
    """Extract the trailing segment of an @odata.id URI."""
    return odata_id.rstrip("/").split("/")[-1]


def is_subresource_uri(odata_id: Any) -> bool:
    """Return True when @odata.id is a standalone URI rather than a JSON Pointer fragment (#/...)."""
    if not odata_id:
        return False
    uri = str(odata_id)
    return not uri.startswith("#") and "#/" not in uri


def to_number(value: Any) -> int | float | None:
    """Safely convert a Redfish sensor reading into a finite int/float or None."""
    if value is None or value == "None" or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return int(value) if value.is_integer() else value
    try:
        num = float(str(value))
        if not math.isfinite(num):
            return None
        return int(num) if num.is_integer() else num
    except (TypeError, ValueError):
        return None


def to_float(value: Any) -> float | None:
    """Safely convert a value to a finite float or None."""
    num = to_number(value)
    return float(num) if num is not None else None


def to_int(value: Any) -> int | None:
    """Safely convert a value to int or None."""
    num = to_number(value)
    return int(num) if num is not None else None


def clean_str(value: Any) -> str | None:
    """Return stripped non-empty string or None."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def extract_health(data: dict[str, Any]) -> str | None:
    """Extract Status.Health or Status.HealthRollup from a Redfish resource dictionary."""
    status = data.get("Status")
    if isinstance(status, dict):
        health = status.get("Health") or status.get("HealthRollup")
        return str(health) if health is not None else None
    return None


def extract_state(data: dict[str, Any]) -> str | None:
    """Extract Status.State from a Redfish resource dictionary."""
    status = data.get("Status")
    if isinstance(status, dict):
        state = status.get("State")
        return str(state) if state is not None else None
    return None


def is_absent(data: dict[str, Any]) -> bool:
    """Return True if a Redfish hardware slot/socket is unpopulated (State == Absent)."""
    state = extract_state(data)
    return state is not None and state.strip().lower() == "absent"


def slug_id(text: str) -> str:
    """Normalize a free-form device name into a stable identifier."""
    cleaned = re.sub(r"[^A-Za-z0-9._:-]+", "_", text.strip())
    return cleaned.strip("_") or "unknown"


def extract_item_key(item: dict[str, Any], fallback_idx: int) -> str:
    """Extract a stable identifier from a Redfish resource dictionary."""
    odata_id = item.get("@odata.id")
    if is_subresource_uri(odata_id):
        return tail_id(str(odata_id))
    return str(
        item.get("Id")
        or item.get("MemberId")
        or item.get("FanName")
        or item.get("Name")
        or fallback_idx
    )


def is_cpu_die_temperature_name(sensor_name: str | None) -> bool:
    """Return True only for CPU die temperature names (e.g. 'CPU1 Temp', 'CPU2 Temp').

    Chassis/board sensors such as 'System Board Inlet Temp', 'Exhaust Temp',
    or 'CPU1 VRD Temp' return False so they remain on the Embedded System device.
    """
    if not sensor_name:
        return False
    return bool(_CPU_DIE_TEMP_RE.match(sensor_name))


def match_cpu_die_index(sensor_name: str | None) -> int | None:
    """Return the 1-based CPU socket index if `sensor_name` is a CPU die temperature sensor."""
    if not sensor_name:
        return None
    m = _CPU_DIE_TEMP_RE.match(sensor_name)
    return int(m.group(1)) if m else None
