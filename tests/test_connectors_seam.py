"""Tests for the RedfishApi seam, peer generation adapters, typed parsers, and single-session transport."""
from __future__ import annotations

import ast
import concurrent.futures
from pathlib import Path
import threading
import time
import types
from typing import Any
import unittest
from unittest.mock import patch

from redfish.rest.v1 import InvalidCredentialsError, RetriesExhaustedError

from custom_components.HA_idrac_redfish import connectors
from custom_components.HA_idrac_redfish.connectors import (
    BaseRedfishConnector,
    DriveReading,
    FanReading,
    Idrac7Connector,
    Idrac8Connector,
    Idrac9Connector,
    IdracVersion,
    MemoryReading,
    PCIeDeviceReading,
    PSUReading,
    ProcessorReading,
    RedfishApi,
    RedfishCommandError,
    RedfishTransport,
    SystemInfo,
    create_redfish_api,
    is_cpu_die_temperature_name,
    parsing,
)

COMPONENT_ROOT = (
    Path(__file__).resolve().parent.parent / "custom_components" / "HA_idrac_redfish"
)


class FakeRestResponse:
    """Minimal Redfish RestResponse stand-in."""

    def __init__(
        self,
        status: int,
        payload: dict[str, Any] | None = None,
        text: str = "",
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status = status
        self._payload = payload
        self.text = text
        self._headers = {k.lower(): v for k, v in (headers or {}).items()}

    @property
    def dict(self) -> dict[str, Any]:
        if self._payload is None:
            raise ValueError("Empty or invalid JSON")
        return self._payload

    def getheader(self, name: str) -> str | None:
        return self._headers.get(name.lower())


class InMemoryRedfishTransport:
    """In-memory adapter for RedfishTransport used to test connectors through RedfishApi."""

    def __init__(
        self,
        routes: dict[str, dict[str, Any]],
        *,
        etag: str | None = None,
        require_etag_on_patch: bool = False,
    ) -> None:
        self.base_url = "https://idrac.test"
        self.routes = routes
        self.etag = etag
        self.require_etag_on_patch = require_etag_on_patch
        self.calls: list[tuple[str, str, dict[str, Any] | None, dict[str, str] | None]] = []
        self.closed = False

    def close(self) -> None:
        self.closed = True

    def request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> FakeRestResponse:
        self.calls.append((method.upper(), path, body, headers))
        if method.upper() == "GET":
            if path in self.routes:
                hdrs = {"ETag": self.etag} if self.etag else None
                return FakeRestResponse(200, self.routes[path], headers=hdrs)
            return FakeRestResponse(404)
        if method.upper() == "POST":
            return FakeRestResponse(204)
        if method.upper() == "PATCH":
            if self.require_etag_on_patch:
                if not headers or headers.get("If-Match") != self.etag:
                    return FakeRestResponse(412, {"error": "PreconditionFailed"}, "Missing ETag")
            return FakeRestResponse(200, {})
        return FakeRestResponse(405)

    def get_json(self, path: str) -> dict[str, Any]:
        resp = self.request("GET", path)
        return resp.dict if resp.status == 200 else {}

    def get_json_with_etag(self, path: str) -> tuple[dict[str, Any], str | None]:
        resp = self.request("GET", path)
        if resp.status != 200:
            return {}, None
        data = resp.dict
        return data, resp.getheader("etag") or data.get("@odata.etag")

    def post_action(self, path: str, body: dict[str, Any]) -> FakeRestResponse:
        resp = self.request("POST", path, body=body)
        if resp.status >= 400:
            raise RedfishCommandError(f"POST {path} failed", status=resp.status, body=resp.text)
        return resp

    def patch_resource(
        self, path: str, body: dict[str, Any], *, etag: str | None = None
    ) -> FakeRestResponse:
        headers = {"If-Match": etag} if etag else None
        resp = self.request("PATCH", path, body=body, headers=headers)
        if resp.status >= 400:
            raise RedfishCommandError(f"PATCH {path} failed", status=resp.status, body=resp.text)
        return resp


class TestTypedModelsAndParsing(unittest.TestCase):
    def test_from_redfish_typed_parsers_and_non_finite_numbers(self) -> None:
        self.assertIsNone(parsing.to_number(float("nan")))
        self.assertIsNone(parsing.to_number(float("inf")))
        self.assertIsNone(parsing.to_number("NaN"))
        self.assertEqual(parsing.to_number("42.0"), 42)
        self.assertEqual(parsing.to_number("42.5"), 42.5)

        fan = FanReading.from_redfish(
            {"Id": "Fan.1", "Name": "Fan 1A", "SpeedPercent": {"SpeedRPM": 4800, "Reading": 50}, "Status": {"Health": "OK"}}
        )
        self.assertEqual(fan.id, "Fan.1")
        self.assertEqual(fan.speed_rpm, 4800)
        self.assertEqual(fan.units, "RPM")

        psu = PSUReading.from_redfish(
            {"MemberId": "PSU.1", "Name": "PS1", "LineInputVoltage": "230.5", "CapacityWatts": 750, "Status": {"State": "Enabled", "Health": "OK"}}
        )
        self.assertEqual(psu.id, "PSU.1")
        self.assertEqual(psu.line_input_voltage, 230.5)
        self.assertEqual(psu.power_capacity_watts, 750)

        self.assertIsNone(ProcessorReading.from_redfish({"Id": "CPU.2", "Status": {"State": "Absent"}}))
        self.assertIsNone(MemoryReading.from_redfish({"Id": "DIMM.A2", "CapacityMiB": 0, "Status": {"State": "Absent"}}))
        self.assertIsNone(DriveReading.from_redfish({"Id": "Disk.1", "Status": {"State": "Absent"}}, controller_id="RAID.1"))
        self.assertIsNone(PCIeDeviceReading.from_redfish({"Id": "Slot.1", "Status": {"State": "Absent"}}))

        sys_info = SystemInfo.from_redfish(
            "System.Embedded.1",
            {
                "HostName": "srv1",
                "Links": {
                    "ManagedBy": [{"@odata.id": "/redfish/v1/Managers/iDRAC.Embedded.1"}],
                    "Chassis": [{"@odata.id": "/redfish/v1/Chassis/Chassis.1"}],
                },
            },
        )
        self.assertEqual(sys_info.managed_by, ("iDRAC.Embedded.1",))
        self.assertEqual(sys_info.chassis_id, "Chassis.1")


class TestPeerAdapterStructureAndExtensibility(unittest.TestCase):
    def test_peer_adapters_do_not_import_each_other(self) -> None:
        peer_modules = {"idrac7", "idrac8", "idrac9"}
        for name in peer_modules:
            source = (COMPONENT_ROOT / "connectors" / f"{name}.py").read_text(encoding="utf-8")
            tree = ast.parse(source)
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module:
                    imported = node.module.split(".")[-1]
                    self.assertNotIn(
                        imported,
                        peer_modules - {name},
                        f"{name}.py must be a peer adapter, but imports from {node.module}",
                    )

    def test_future_generation_adapter_inherits_modern_redfish_baseline(self) -> None:
        class FutureIdrac10Connector(BaseRedfishConnector):
            @property
            def version(self) -> IdracVersion:
                return IdracVersion.IDRAC9

        transport = InMemoryRedfishTransport(
            {
                "/redfish/v1/Systems/System.Embedded.1": {
                    "Links": {"Chassis": [{"@odata.id": "/redfish/v1/Chassis/Chassis.Embedded.1"}]}
                },
                "/redfish/v1/Chassis/Chassis.Embedded.1/Thermal": {
                    "Fans": [{"MemberId": "Fan.1", "Name": "Fan 1", "Reading": 4800}],
                    "Temperatures": [{"Name": "CPU1 Temp", "ReadingCelsius": 49}],
                },
            }
        )
        adapter = FutureIdrac10Connector(transport)  # type: ignore[arg-type]
        thermal = adapter.get_thermal_telemetry("System.Embedded.1")
        self.assertEqual(thermal.fans["Fan.1"].speed_rpm, 4800)
        self.assertEqual(thermal.temperatures["CPU1 Temp"].reading_celsius, 49)


class TestPeerGenerationAdaptersThroughRedfishApi(unittest.TestCase):
    def test_auto_detection_picks_correct_peer_adapter(self) -> None:
        scenarios = [
            ("12G Monolithic", "2.65.65.65", "1.0.2", Idrac7Connector),
            ("13G Monolithic", "2.50.50.50", "1.0.2", Idrac8Connector),
            ("iDRAC", "2.86.86.86", "1.6.0", Idrac8Connector),
            ("16G Monolithic", "7.10.50.00", "1.18.0", Idrac9Connector),
        ]
        for model, fw, rf_ver, expected_cls in scenarios:
            with self.subTest(model=model, fw=fw):
                transport = InMemoryRedfishTransport(
                    {
                        "/redfish/v1/": {"RedfishVersion": rf_ver},
                        "/redfish/v1/Managers": {
                            "Members": [{"@odata.id": "/redfish/v1/Managers/iDRAC.Embedded.1"}]
                        },
                        "/redfish/v1/Managers/iDRAC.Embedded.1": {
                            "Model": model,
                            "FirmwareVersion": fw,
                        },
                    }
                )
                api = create_redfish_api(
                    "idrac.test", "root", "calvin", "auto", transport=transport  # type: ignore[arg-type]
                )
                self.assertIsInstance(api, expected_cls)

    def test_auto_detect_survives_manager_detail_timeout_on_idrac7(self) -> None:
        class SlowManagerTransport(InMemoryRedfishTransport):
            def get_json(self, path: str) -> dict[str, Any]:
                if path == "/redfish/v1/Managers/iDRAC.Embedded.1":
                    raise RetriesExhaustedError()
                return super().get_json(path)

        transport = SlowManagerTransport(
            {
                "/redfish/v1/": {
                    "RedfishVersion": "1.0.2",
                    "Oem": {"Dell": {"ServiceTag": "TAG720"}},
                },
                "/redfish/v1/Systems": {
                    "Members": [{"@odata.id": "/redfish/v1/Systems/System.Embedded.1"}]
                },
                "/redfish/v1/Managers": {
                    "Members": [{"@odata.id": "/redfish/v1/Managers/iDRAC.Embedded.1"}]
                },
            }
        )
        api = create_redfish_api(
            "idrac.test", "root", "<REDACTED>", "auto", transport=transport  # type: ignore[arg-type]
        )
        self.assertIsInstance(api, Idrac7Connector)
        info = api.get_redfish_info()
        self.assertEqual(info.service_tag, "TAG720")
        self.assertGreaterEqual(connectors.transport.DEFAULT_TIMEOUT, 25)
        self.assertGreaterEqual(connectors.transport.DEFAULT_MAX_RETRY, 3)

    def test_idrac7_legacy_stubs_powercontrol_and_simplestorage(self) -> None:
        transport = InMemoryRedfishTransport(
            {
                "/redfish/v1/Systems/System.Embedded.1": {
                    "HostName": "r720",
                    "PowerState": "On",
                    "Status": {"Health": "OK"},
                    "Links": {
                        "Chassis": [{"@odata.id": "/redfish/v1/Chassis/System.Embedded.1"}],
                        "ManagedBy": [{"@odata.id": "/redfish/v1/Managers/iDRAC.Embedded.1"}],
                        "PoweredBy": [
                            {"@odata.id": "/redfish/v1/Chassis/System.Embedded.1/Power/PowerSupplies/0x8||PSU.Slot.1"}
                        ],
                    },
                },
                "/redfish/v1/Chassis/System.Embedded.1/Thermal": {
                    "Fans": [
                        {"@odata.id": "/redfish/v1/Chassis/System.Embedded.1/Sensors/Fans/0x17||Fan.Embedded.1"}
                    ],
                    "Temperatures": [
                        {"@odata.id": "/redfish/v1/Chassis/System.Embedded.1/Sensors/Temperatures/iDRAC.Embedded.1#CPU1Temp"}
                    ],
                },
                "/redfish/v1/Chassis/System.Embedded.1/Sensors/Fans/0x17||Fan.Embedded.1": {
                    "FanName": "System Board Fan1",
                    "Reading": 3600,
                    "Status": {"Health": "OK"},
                },
                "/redfish/v1/Chassis/System.Embedded.1/Sensors/Temperatures/iDRAC.Embedded.1#CPU1Temp": {
                    "Name": "CPU1 Temp",
                    "ReadingCelsius": 53,
                    "Status": {"Health": "OK"},
                },
                "/redfish/v1/Chassis/System.Embedded.1/Power/PowerControl": {
                    "PowerConsumedWatts": 170,
                    "PowerCapacityWatts": 750,
                },
                "/redfish/v1/Chassis/System.Embedded.1/Power/PowerSupplies/0x8||PSU.Slot.1": {
                    "Name": "PS1 Status",
                    "LineInputVoltage": 230,
                    "PowerCapacityWatts": 750,
                    "LastPowerOutputWatts": 88,
                    "Status": {"Health": "OK"},
                },
                "/redfish/v1/Systems/System.Embedded.1/SimpleStorage": {
                    "Members": [
                        {"@odata.id": "/redfish/v1/Systems/System.Embedded.1/SimpleStorage/Controllers/RAID.Integrated.1-1"}
                    ]
                },
                "/redfish/v1/Systems/System.Embedded.1/SimpleStorage/Controllers/RAID.Integrated.1-1": {
                    "Id": "RAID.Integrated.1-1",
                    "Devices": [
                        {
                            "Name": "Physical Disk 0:1:0",
                            "Manufacturer": "DELL",
                            "Model": "ST600MM0006",
                            "CapacityBytes": 600_000_000_000,
                            "Status": {"State": "Enabled", "Health": "OK"},
                        }
                    ],
                },
            }
        )
        api: RedfishApi = create_redfish_api(
            "idrac.test", "root", "calvin", "idrac7", transport=transport  # type: ignore[arg-type]
        )

        sys_info = api.get_system_info("System.Embedded.1")
        self.assertEqual(sys_info.managed_by, ("iDRAC.Embedded.1",))
        self.assertEqual(sys_info.chassis_id, "System.Embedded.1")
        self.assertEqual(sys_info.powered_by, ("0x8||PSU.Slot.1",))

        before_calls = len(transport.calls)
        self.assertEqual(api.get_system_status("System.Embedded.1"), ("On", "OK"))
        self.assertEqual(len(transport.calls) - before_calls, 1)

        thermal = api.get_thermal_telemetry("System.Embedded.1")
        self.assertEqual(thermal.fans["0x17||Fan.Embedded.1"].speed_rpm, 3600)
        self.assertEqual(thermal.temperatures["CPU1 Temp"].reading_celsius, 53)

        power = api.get_power_telemetry("System.Embedded.1")
        self.assertEqual(power.consumption.consumed_watts, 170)
        self.assertEqual(power.psus["0x8||PSU.Slot.1"].line_input_voltage, 230.0)

        drives = api.get_storage_drives("System.Embedded.1")
        self.assertEqual(len(drives), 1)

    def test_cpu_die_temp_filter_and_absent_vs_unplugged_chassis_units(self) -> None:
        self.assertTrue(is_cpu_die_temperature_name("CPU1 Temp"))
        self.assertTrue(is_cpu_die_temperature_name("CPU2 Temp"))
        self.assertTrue(is_cpu_die_temperature_name("CPU 1 Temperature"))
        self.assertFalse(is_cpu_die_temperature_name("System Board Inlet Temp"))
        self.assertFalse(is_cpu_die_temperature_name("System Board Exhaust Temp"))
        self.assertFalse(is_cpu_die_temperature_name("CPU1 VRD Temp"))

        transport = InMemoryRedfishTransport(
            {
                "/redfish/v1/Systems/System.Embedded.1": {
                    "Links": {"Chassis": [{"@odata.id": "/redfish/v1/Chassis/Chassis.Embedded.1"}]}
                },
                "/redfish/v1/Chassis/Chassis.Embedded.1/Thermal": {
                    "Fans": [
                        {
                            "MemberId": "Fan.1",
                            "Name": "Fan 1",
                            "Reading": 4200,
                            "Status": {"State": "Enabled", "Health": "OK"},
                        },
                        {
                            "MemberId": "Fan.2",
                            "Name": "Empty Fan Bay 2",
                            "Status": {"State": "Absent", "Health": None},
                        },
                    ],
                    "Temperatures": [
                        {"Name": "CPU1 VRD Temp", "ReadingCelsius": 44},
                        {"Name": "CPU1 Temp", "ReadingCelsius": 58},
                    ],
                },
                "/redfish/v1/Chassis/Chassis.Embedded.1/Power": {
                    "PowerControl": [{"PowerConsumedWatts": 185}],
                    "PowerSupplies": [
                        {
                            "MemberId": "PSU.Slot.1",
                            "Name": "PS1",
                            "LineInputVoltage": 230,
                            "PowerCapacityWatts": 750,
                            "Status": {"State": "Enabled", "Health": "OK"},
                        },
                        {
                            "MemberId": "PSU.Slot.2",
                            "Name": "PS2 Unplugged AC",
                            "LineInputVoltage": 0,
                            "PowerCapacityWatts": 750,
                            "Status": {"State": "UnavailableOffline", "Health": "Critical"},
                        },
                        {
                            "MemberId": "PSU.Slot.3",
                            "Name": "Empty PSU Bay 3",
                            "Status": {"State": "Absent"},
                        },
                    ],
                },
                "/redfish/v1/Systems/System.Embedded.1/Processors": {
                    "Members": [
                        {
                            "Id": "CPU.Socket.1",
                            "Socket": "CPU.Socket.1",
                            "Status": {"State": "Enabled", "Health": "OK"},
                        }
                    ]
                },
            }
        )
        api = create_redfish_api(
            "idrac.test", "root", "<REDACTED>", "idrac8", transport=transport  # type: ignore[arg-type]
        )
        thermal = api.get_thermal_telemetry("System.Embedded.1")
        self.assertEqual(list(thermal.fans.keys()), ["Fan.1"])

        power = api.get_power_telemetry("System.Embedded.1")
        self.assertEqual(set(power.psus.keys()), {"PSU.Slot.1", "PSU.Slot.2"})
        self.assertEqual(power.psus["PSU.Slot.2"].state, "UnavailableOffline")

        cpus = api.get_processors("System.Embedded.1")
        self.assertEqual(cpus["CPU.Socket.1"].temperature_celsius, 58)

    def test_idrac8_single_get_thermal_and_power_with_legacy_fallback(self) -> None:
        transport = InMemoryRedfishTransport(
            {
                "/redfish/v1/Systems/System.Embedded.1": {
                    "Links": {"Chassis": [{"@odata.id": "/redfish/v1/Chassis/System.Embedded.1"}]}
                },
                "/redfish/v1/Chassis/System.Embedded.1/Thermal": {
                    "Fans": [
                        {
                            "@odata.id": "/redfish/v1/Chassis/System.Embedded.1/Thermal#/Fans/0",
                            "MemberId": "Fan.Embedded.1",
                            "FanName": "Fan1",
                            "Reading": 4100,
                        }
                    ],
                    "Temperatures": [{"Name": "Inlet Temp", "ReadingCelsius": 22}],
                },
                "/redfish/v1/Chassis/System.Embedded.1/Power": {
                    "PowerControl": [{"PowerConsumedWatts": 205, "PowerCapacityWatts": 750}],
                    "PowerSupplies": [
                        {
                            "@odata.id": "/redfish/v1/Chassis/System.Embedded.1/Power#/PowerSupplies/0",
                            "MemberId": "PSU.Slot.1",
                            "Name": "PS1",
                            "LineInputVoltage": 229,
                        }
                    ],
                },
            }
        )
        api: RedfishApi = create_redfish_api(
            "idrac.test", "root", "calvin", "idrac8", transport=transport  # type: ignore[arg-type]
        )

        thermal = api.get_thermal_telemetry("System.Embedded.1")
        power = api.get_power_telemetry("System.Embedded.1")
        self.assertEqual(thermal.fans["Fan.Embedded.1"].speed_rpm, 4100)
        self.assertEqual(thermal.temperatures["Inlet Temp"].reading_celsius, 22)
        self.assertEqual(power.consumption.consumed_watts, 205)
        self.assertEqual(power.psus["PSU.Slot.1"].line_input_voltage, 229.0)

        thermal_gets = [c for c in transport.calls if c[1].endswith("/Thermal")]
        power_gets = [c for c in transport.calls if c[1].endswith("/Power")]
        self.assertEqual(len(thermal_gets), 1)
        self.assertEqual(len(power_gets), 1)

    def test_idrac9_expand_etag_subsystems_and_action_info(self) -> None:
        transport = InMemoryRedfishTransport(
            {
                "/redfish/v1/Systems/System.Embedded.1": {
                    "@odata.etag": 'W/"gen-9"',
                    "Actions": {
                        "#ComputerSystem.Reset": {
                            "target": "/redfish/v1/Systems/System.Embedded.1/Actions/ComputerSystem.Reset",
                            "@Redfish.ActionInfo": "/redfish/v1/Systems/System.Embedded.1/ResetActionInfo",
                        }
                    },
                    "Links": {"Chassis": [{"@odata.id": "/redfish/v1/Chassis/System.Embedded.1"}]},
                },
                "/redfish/v1/Systems/System.Embedded.1/ResetActionInfo": {
                    "Parameters": [
                        {"Name": "ResetType", "AllowableValues": ["On", "GracefulRestart", "PowerCycle"]}
                    ]
                },
                "/redfish/v1/Chassis/System.Embedded.1/ThermalSubsystem/Fans?$expand=*($levels=1)": {
                    "Members": [
                        {"Id": "Fan.1", "Name": "Fan 1A", "SpeedPercent": {"SpeedRPM": 5400, "Reading": 45}}
                    ]
                },
                "/redfish/v1/Chassis/System.Embedded.1/ThermalSubsystem/ThermalMetrics": {
                    "TemperatureReadingsCelsius": [{"DeviceName": "CPU1 Temp", "Reading": 57}]
                },
                "/redfish/v1/Chassis/System.Embedded.1/EnvironmentMetrics": {
                    "PowerWatts": {"Reading": 310},
                    "PowerLimitWatts": {"SetPoint": 800, "ControlMode": "Automatic"},
                },
                "/redfish/v1/Chassis/System.Embedded.1/PowerSubsystem": {"CapacityWatts": 1400},
                "/redfish/v1/Chassis/System.Embedded.1/PowerSubsystem/PowerSupplies?$expand=*($levels=1)": {
                    "Members": [
                        {"Id": "PSU.1", "Name": "PS1", "LineInputVoltage": 234, "CapacityWatts": 1400}
                    ]
                },
            },
            etag='W/"gen-9"',
            require_etag_on_patch=True,
        )
        api: RedfishApi = create_redfish_api(
            "idrac.test", "root", "calvin", "idrac9", transport=transport  # type: ignore[arg-type]
        )

        thermal = api.get_thermal_telemetry("System.Embedded.1")
        self.assertEqual(thermal.fans["Fan.1"].speed_rpm, 5400)
        self.assertEqual(thermal.temperatures["CPU1 Temp"].reading_celsius, 57)

        power = api.get_power_telemetry("System.Embedded.1")
        self.assertEqual(power.consumption.consumed_watts, 310)
        self.assertEqual(power.psus["PSU.1"].line_input_voltage, 234.0)

        self.assertEqual(
            api.get_available_power_actions("System.Embedded.1"),
            ["On", "GracefulRestart", "PowerCycle"],
        )
        api.set_next_boot_device("System.Embedded.1", "Pxe", "Once", mode="UEFI")


class TestRedfishTransportSingleSessionInvariant(unittest.TestCase):
    def test_transient_network_errors_and_403_never_open_second_session_or_retry_post(self) -> None:
        login_count = {"n": 0}
        post_count = {"n": 0}
        mode = {"state": "ok"}

        class SessionFake:
            def __init__(self) -> None:
                self.closed = False

            def close(self) -> None:
                self.closed = True

        class ClientFake:
            def __init__(self) -> None:
                self._session = SessionFake()
                self.logout_called = 0

            def login(self, username=None, password=None) -> None:
                login_count["n"] += 1

            def logout(self) -> None:
                self.logout_called += 1
                self._session.close()

            def get(self, path, headers=None) -> FakeRestResponse:
                if mode["state"] == "timeout":
                    raise RetriesExhaustedError()
                if mode["state"] == "403":
                    return FakeRestResponse(403, {"error": "Forbidden"})
                if mode["state"] == "401":
                    return FakeRestResponse(401, {"error": "SessionExpired"})
                return FakeRestResponse(200, {"PowerState": "On"})

            def post(self, path, body=None, headers=None) -> FakeRestResponse:
                post_count["n"] += 1
                if mode["state"] == "post_glitch":
                    raise ConnectionError("Socket dropped after command sent")
                return FakeRestResponse(204)

        clients: list[ClientFake] = []

        def make_client(**kwargs) -> ClientFake:
            c = ClientFake()
            clients.append(c)
            return c

        with patch.object(connectors.transport.redfish, "redfish_client", side_effect=make_client):
            transport = RedfishTransport("192.168.1.50", "root", "calvin")

            self.assertEqual(transport.get_json("/redfish/v1/Systems/1")["PowerState"], "On")
            self.assertEqual(login_count["n"], 1)
            self.assertTrue(transport.has_active_session)

            mode["state"] = "timeout"
            with self.assertRaises(RetriesExhaustedError):
                transport.get_json("/redfish/v1/Systems/1")
            self.assertTrue(transport.has_active_session)
            mode["state"] = "ok"
            self.assertEqual(transport.get_json("/redfish/v1/Systems/1")["PowerState"], "On")
            self.assertEqual(login_count["n"], 1)

            mode["state"] = "403"
            self.assertEqual(transport.get_json("/redfish/v1/AccountService"), {})
            self.assertTrue(transport.has_active_session)
            self.assertEqual(login_count["n"], 1)

            mode["state"] = "post_glitch"
            with self.assertRaises(ConnectionError):
                transport.post_action(
                    "/redfish/v1/Systems/1/Actions/ComputerSystem.Reset",
                    {"ResetType": "ForceOff"},
                )
            self.assertEqual(post_count["n"], 1)
            self.assertEqual(login_count["n"], 1)

            def make_recovering_client(**kwargs) -> ClientFake:
                c = ClientFake()
                clients.append(c)
                mode["state"] = "ok"
                return c

            mode["state"] = "401"
            with patch.object(
                connectors.transport.redfish, "redfish_client", side_effect=make_recovering_client
            ):
                with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                    futs = [pool.submit(transport.get_json, "/redfish/v1/Systems/1") for _ in range(12)]
                    for fut in futs:
                        self.assertEqual(fut.result()["PowerState"], "On")

            self.assertEqual(login_count["n"], 2)
            self.assertTrue(clients[0]._session.closed)

            transport.close()
            self.assertEqual(clients[1].logout_called, 1)
            self.assertFalse(transport.has_active_session)

            def make_always_401_client(**kwargs) -> ClientFake:
                c = ClientFake()

                def failing_logout() -> None:
                    c.logout_called += 1
                    raise RuntimeError("logout ignored")

                c.logout = failing_logout  # type: ignore[method-assign]
                clients.append(c)
                return c

            mode["state"] = "ok"
            with patch.object(
                connectors.transport.redfish, "redfish_client", side_effect=make_always_401_client
            ):
                transport2 = RedfishTransport("192.168.1.50", "root", "calvin")
                self.assertEqual(transport2.get_json("/redfish/v1/Systems/1")["PowerState"], "On")
                mode["state"] = "401"
                with self.assertRaises(InvalidCredentialsError):
                    transport2.get_json("/redfish/v1/Systems/1")
            self.assertEqual(clients[-1].logout_called, 1)
            self.assertFalse(transport2.has_active_session)

    def test_http_client_timeout_propagation_and_lock_timeout_prevents_thread_pileup(self) -> None:
        coord_src = (COMPONENT_ROOT / "coordinator.py").read_text(encoding="utf-8")
        self.assertNotIn("asyncio.timeout", coord_src)
        self.assertNotIn("async_timeout", coord_src)

        recorded_kwargs: list[dict[str, Any]] = []
        hold_gate = threading.Event()
        entered_gate = threading.Event()

        class HttpClientWithTimeouts:
            def __init__(self) -> None:
                self._session = types.SimpleNamespace(close=lambda: None)

            def login(self, username=None, password=None) -> None:
                pass

            def logout(self) -> None:
                pass

            def get(self, path, headers=None, timeout=None, max_retry=None):
                recorded_kwargs.append(
                    {"method": "GET", "path": path, "timeout": timeout, "max_retry": max_retry}
                )
                if path == "/redfish/v1/slow":
                    entered_gate.set()
                    hold_gate.wait(timeout=2.0)
                    return FakeRestResponse(200, {"ok": True})
                if path == "/redfish/v1/timed_out_max_retry_0":
                    return None
                return FakeRestResponse(200, {"PowerState": "On", "Status": {"Health": "OK"}})

            def post(self, path, body=None, headers=None, timeout=None, max_retry=None):
                recorded_kwargs.append(
                    {"method": "POST", "path": path, "timeout": timeout, "max_retry": max_retry}
                )
                return FakeRestResponse(204)

        with patch.object(
            connectors.transport.redfish,
            "redfish_client",
            side_effect=lambda **kw: HttpClientWithTimeouts(),
        ):
            transport = RedfishTransport("10.4.0.6", "root", "<REDACTED>")
            api = Idrac7Connector(transport)

            self.assertEqual(api.get_system_status("System.Embedded.1"), ("On", "OK"))
            self.assertEqual(recorded_kwargs[-1]["timeout"], connectors.transport.FAST_STATUS_TIMEOUT)
            self.assertEqual(recorded_kwargs[-1]["max_retry"], 0)

            transport.post_action(
                "/redfish/v1/Systems/1/Actions/ComputerSystem.Reset", {"ResetType": "On"}
            )
            self.assertEqual(recorded_kwargs[-1]["max_retry"], 0)

            with self.assertRaises(RetriesExhaustedError):
                transport.get_json("/redfish/v1/timed_out_max_retry_0", max_retry=0)

            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                slow_fut = pool.submit(transport.get_json, "/redfish/v1/slow")
                self.assertTrue(entered_gate.wait(timeout=1.0))

                t0 = time.monotonic()
                with self.assertRaises(TimeoutError):
                    transport.get_json("/redfish/v1/Systems/System.Embedded.1", lock_timeout=0.05)
                elapsed = time.monotonic() - t0
                self.assertLess(elapsed, 0.5)

                hold_gate.set()
                self.assertEqual(slow_fut.result(), {"ok": True})


if __name__ == "__main__":
    unittest.main(verbosity=2)
