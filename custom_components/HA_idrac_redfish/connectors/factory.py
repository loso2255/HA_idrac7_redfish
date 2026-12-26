"""Factory and hardware auto-detection for Dell iDRAC Redfish connectors."""
from __future__ import annotations

import logging
import re

from redfish.rest.v1 import InvalidCredentialsError

from .base import RedfishApi
from .common import MANAGERS_PATH, ROOT_PATH
from .idrac7 import Idrac7Connector
from .idrac8 import Idrac8Connector
from .idrac9 import Idrac9Connector
from .models import IdracVersion
from .transport import DEFAULT_MAX_RETRY, DEFAULT_TIMEOUT, RedfishTransport

_LOGGER = logging.getLogger(__name__)

CONNECTOR_REGISTRY: dict[IdracVersion, type[RedfishApi]] = {
    IdracVersion.IDRAC7: Idrac7Connector,
    IdracVersion.IDRAC8: Idrac8Connector,
    IdracVersion.IDRAC9: Idrac9Connector,
}


def _parse_version_tuple(raw: str | None) -> tuple[int, int]:
    """Extract (major, minor) integers from firmware or Redfish version strings."""
    if not raw:
        return (0, 0)
    nums = re.findall(r"\d+", str(raw))
    if not nums:
        return (0, 0)
    major = int(nums[0])
    minor = int(nums[1]) if len(nums) > 1 else 0
    return (major, minor)


def detect_idrac_version(transport: RedfishTransport) -> IdracVersion:
    """Detect whether the remote BMC is iDRAC7 (12G), iDRAC8 (13G), or iDRAC9 (14G+).

    Inspection order:
    1. Manager Model / Name / Description strings ('12G', '13G', '14G'/'15G'/'16G', 'iDRAC7/8/9')
    2. Manager FirmwareVersion (3.x+ -> iDRAC9; 2.70+ -> iDRAC8 since iDRAC7 stopped at 2.65)
    3. Root RedfishVersion (1.6+ -> iDRAC9 unless 2.x firmware; 1.2+ -> iDRAC8; 1.0.x -> iDRAC7)
    """
    root_data = transport.get_json(ROOT_PATH)
    rf_version_tuple = _parse_version_tuple(root_data.get("RedfishVersion"))

    fw_tuple = (0, 0)
    try:
        managers_data = transport.get_json(MANAGERS_PATH)
        for member in managers_data.get("Members") or []:
            if not isinstance(member, dict) or not member.get("@odata.id"):
                continue
            mgr_data = transport.get_json(str(member["@odata.id"]))
            if not mgr_data:
                continue

            identity_blob = " ".join(
                str(mgr_data.get(k) or "") for k in ("Model", "Name", "Description")
            ).lower()

            if any(
                tok in identity_blob
                for tok in ("14g", "15g", "16g", "17g", "idrac9", "idrac 9", "idrac10")
            ):
                _LOGGER.debug("Auto-detected iDRAC9 from Manager metadata: %s", identity_blob)
                return IdracVersion.IDRAC9
            if any(tok in identity_blob for tok in ("13g", "idrac8", "idrac 8")):
                _LOGGER.debug("Auto-detected iDRAC8 from Manager metadata: %s", identity_blob)
                return IdracVersion.IDRAC8
            if any(tok in identity_blob for tok in ("12g", "idrac7", "idrac 7")):
                _LOGGER.debug("Auto-detected iDRAC7 from Manager metadata: %s", identity_blob)
                return IdracVersion.IDRAC7

            fw_tuple = _parse_version_tuple(mgr_data.get("FirmwareVersion"))
            if fw_tuple[0] >= 3:
                _LOGGER.debug(
                    "Auto-detected iDRAC9 from FirmwareVersion %s", mgr_data.get("FirmwareVersion")
                )
                return IdracVersion.IDRAC9
            if fw_tuple[0] == 2 and fw_tuple[1] >= 70:
                _LOGGER.debug(
                    "Auto-detected iDRAC8 from FirmwareVersion %s", mgr_data.get("FirmwareVersion")
                )
                return IdracVersion.IDRAC8
            break
    except InvalidCredentialsError:
        raise
    except Exception as err:
        _LOGGER.warning(
            "Manager metadata probe timed out or failed (%s); falling back to RedfishVersion=%s",
            err,
            root_data.get("RedfishVersion"),
        )

    if rf_version_tuple >= (1, 6):
        detected = IdracVersion.IDRAC8 if fw_tuple[0] == 2 else IdracVersion.IDRAC9
        _LOGGER.debug(
            "Auto-detected %s from RedfishVersion %s", detected.value, root_data.get("RedfishVersion")
        )
        return detected

    if rf_version_tuple >= (1, 2):
        _LOGGER.debug(
            "Auto-detected iDRAC8 from RedfishVersion %s", root_data.get("RedfishVersion")
        )
        return IdracVersion.IDRAC8

    _LOGGER.debug(
        "Defaulting to iDRAC7 connector (RedfishVersion=%s)", root_data.get("RedfishVersion")
    )
    return IdracVersion.IDRAC7


def _coerce_version(version: IdracVersion | str | None) -> IdracVersion:
    if isinstance(version, IdracVersion):
        return version
    if not version:
        return IdracVersion.AUTO
    normalized = str(version).strip().lower()
    for candidate in IdracVersion:
        if candidate.value == normalized:
            return candidate
    raise ValueError(
        f"Unsupported iDRAC version '{version}'. Expected one of: {[v.value for v in IdracVersion]}"
    )


def create_redfish_api(
    host: str,
    username: str,
    password: str,
    version: IdracVersion | str | None = IdracVersion.AUTO,
    *,
    timeout: int = DEFAULT_TIMEOUT,
    max_retry: int = DEFAULT_MAX_RETRY,
    transport: RedfishTransport | None = None,
) -> RedfishApi:
    """Instantiate the appropriate Dell iDRAC RedfishApi connector."""
    requested = _coerce_version(version)
    owns_transport = transport is None
    active_transport = transport or RedfishTransport(
        host=host,
        username=username,
        password=password,
        timeout=timeout,
        max_retry=max_retry,
    )

    try:
        resolved_version = (
            detect_idrac_version(active_transport)
            if requested == IdracVersion.AUTO
            else requested
        )
        connector_cls = CONNECTOR_REGISTRY[resolved_version]
        _LOGGER.info(
            "Initialized %s for iDRAC host %s (requested=%s)",
            connector_cls.__name__,
            active_transport.base_url,
            requested.value,
        )
        return connector_cls(active_transport)
    except Exception:
        if owns_transport:
            active_transport.close()
        raise
