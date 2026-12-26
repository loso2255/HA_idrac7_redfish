"""Integration, ConfigFlow, Device topology, Coordinator, and Entity tests for ha_idrac_redfish."""
from __future__ import annotations

import asyncio
import inspect as _real_inspect
import json
from pathlib import Path
from typing import TYPE_CHECKING
import unittest
import unittest.mock

from homeassistant import config_entries, loader
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.ha_idrac_redfish import (
    binary_sensor as bin_mod,
    config_flow as cf_mod,
    const as const_mod,
    coordinator as coord_mod,
    devices as dev_mod,
    sensor as sensor_mod,
)
from custom_components.ha_idrac_redfish.connectors import (
    DriveReading,
    FanReading,
    MemoryReading,
    PCIeDeviceReading,
    PSUReading,
    PowerConsumption,
    PowerTelemetry,
    ProcessorReading,
    SystemInfo,
    TemperatureReading,
    ThermalTelemetry,
)
from custom_components.ha_idrac_redfish.entities import (
    GenericHealthBinarySensor,
    ServerPowerButton,
    build_chassis_unit_binary_sensors,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
COMPONENT_ROOT = REPO_ROOT / "custom_components" / "ha_idrac_redfish"


class TestConfigFlowRegistration(unittest.TestCase):
    def test_manifest_domain_matches_const_domain_and_strings(self) -> None:
        manifest = json.loads((COMPONENT_ROOT / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["domain"], const_mod.DOMAIN)
        for rel in ("strings.json", "translations/en.json", "translations/it.json"):
            raw = (COMPONENT_ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("component::HA_idrac7_redfish::", raw)
            parsed = json.loads(raw)
            self.assertNotIn("config_subentries", parsed)

    def test_homeassistant_loads_config_flow_handler_for_manifest_domain(self) -> None:
        domain = const_mod.DOMAIN

        async def _exercise_flow() -> dict:
            hass = HomeAssistant(str(REPO_ROOT))
            loader.async_setup(hass)
            hass.config_entries = config_entries.ConfigEntries(hass, {})

            integration = await loader.async_get_integration(hass, domain)
            integration.get_component()
            for platform_name in ("config_flow", "binary_sensor", "button", "select", "sensor"):
                await integration.async_get_platform(platform_name)

            return await hass.config_entries.flow.async_init(
                domain, context={"source": config_entries.SOURCE_USER}
            )

        result = asyncio.run(_exercise_flow())
        self.assertEqual(result.get("type"), "form")
        self.assertEqual(result.get("step_id"), "user")

    def test_options_flow_subdevices_single_reload_and_preserves_options(self) -> None:
        class FakeEntry:
            entry_id = "e1"
            data = {"authdata": {"host": "10.0.0.1"}, "info": {"ServiceTag": "TAG1", "Members": []}}
            options = {"subdevices": {"enable_cpus": True}}

        update_calls: list[dict] = []

        class FakeConfigEntries:
            def async_update_entry(self, entry, **kwargs):
                update_calls.append(kwargs)

        class FakeHass:
            config_entries = FakeConfigEntries()

        flow = cf_mod.OptionsFlowHandler(FakeEntry())  # type: ignore[arg-type]
        flow.hass = FakeHass()  # type: ignore[assignment]

        res = asyncio.run(
            flow.async_step_subdevices(
                {
                    "enable_cpus": True,
                    "enable_memory": False,
                    "enable_disks": True,
                    "enable_pcie": False,
                    "enable_fans": True,
                    "enable_psus": True,
                }
            )
        )
        self.assertEqual(res.get("type"), "create_entry")
        self.assertEqual(len(update_calls), 0, "subdevices options must not call async_update_entry")
        self.assertFalse(res["data"]["subdevices"]["enable_memory"])
        self.assertTrue(res["data"]["subdevices"]["enable_fans"])

        # Updating systems must preserve existing entry.options instead of wiping to {}
        res_sys = asyncio.run(flow.async_step_systems({}))
        self.assertEqual(res_sys["data"], {"subdevices": {"enable_cpus": True}})
        self.assertEqual(len(update_calls), 1)

    def test_device_builders_and_correlation(self) -> None:
        sys_info = SystemInfo(id="System.Embedded.1", name="r720", managed_by=("iDRAC.Embedded.1",))
        cpu = ProcessorReading(id="CPU.Socket.1", name="CPU 1")
        dimm = MemoryReading(id="DIMM.A1", name="DIMM.A1")
        drive = DriveReading(id="Disk.0", name="Disk 0")
        pcie = PCIeDeviceReading(id="Slot.1", name="NIC")

        for dev_info in (
            dev_mod.build_cpu_device_info("TAG1", "System.Embedded.1", cpu),
            dev_mod.build_memory_device_info("TAG1", "System.Embedded.1", dimm),
            dev_mod.build_drive_device_info("TAG1", "System.Embedded.1", drive),
            dev_mod.build_pcie_device_info("TAG1", "System.Embedded.1", pcie),
        ):
            self.assertNotIn("via_device", dev_info)

        sys_dev_2026 = dev_mod.build_system_device_info(
            "TAG1",
            "System.Embedded.1",
            sys_info,
            via_manager_device_id="dev_idrac_1",
            via_manager_identifier=(const_mod.DOMAIN, "TAG1_iDRAC.Embedded.1"),
            supports_via_device_id=True,
        )
        self.assertEqual(sys_dev_2026.get("via_device_id"), "dev_idrac_1")
        self.assertNotIn("via_device", sys_dev_2026)

        sys_dev_legacy = dev_mod.build_system_device_info(
            "TAG1",
            "System.Embedded.1",
            sys_info,
            via_manager_device_id="dev_idrac_1",
            via_manager_identifier=(const_mod.DOMAIN, "TAG1_iDRAC.Embedded.1"),
            supports_via_device_id=False,
        )
        self.assertEqual(
            sys_dev_legacy.get("via_device"),
            (const_mod.DOMAIN, "TAG1_iDRAC.Embedded.1"),
        )

        self.assertEqual(
            dev_mod.correlate_manager_for_system(sys_info, ["iDRAC.Embedded.1"]),
            "iDRAC.Embedded.1",
        )

    def test_python314_pep649_lazy_annotations_and_dataclass_device_info(self) -> None:
        if TYPE_CHECKING:
            from homeassistant.helpers.entity import Entity  # noqa: F401

        class FakeEntityPlatform314:
            def _async_schedule_add_entities_for_entry(
                self,
                new_entities: list[Entity],
                update_before_add: bool = False,
                *,
                via_device_id: str | None = None,
            ) -> None:
                pass

        pep649_cb = FakeEntityPlatform314()._async_schedule_add_entities_for_entry
        orig_sig = _real_inspect.signature

        def py314_signature(obj, *args, **kwargs):
            if kwargs.get("annotation_format", 1) == 1:
                kwargs.setdefault("eval_str", True)
            kwargs.pop("annotation_format", None)
            return orig_sig(obj, *args, **kwargs)

        with unittest.mock.patch.object(_real_inspect, "signature", side_effect=py314_signature):
            params = dev_mod.safe_signature_params(pep649_cb)
        self.assertIn("via_device_id", params)

        class DataclassDeviceInfoFake:
            def __init__(self, **kwargs):
                self._data = dict(kwargs)
                self.via_device_id = kwargs.get("via_device_id")

            def as_dict(self) -> dict:
                d = dict(self._data)
                if self.via_device_id is not None:
                    d["via_device_id"] = self.via_device_id
                return d

            def __setitem__(self, key, value):
                raise AssertionError(f"Deprecated DeviceInfo[{key!r}] mutation")

            def keys(self):
                raise AssertionError("Deprecated DeviceInfo.keys() called")

            def __iter__(self):
                raise AssertionError("Deprecated iter(device_info) called")

        orig_di = dev_mod.DeviceInfo
        try:
            dev_mod.DeviceInfo = DataclassDeviceInfoFake  # type: ignore[assignment]
            sys_info = SystemInfo(id="System.Embedded.1", name="r720")
            built = dev_mod.build_system_device_info(
                "G3NT522",
                "System.Embedded.1",
                sys_info,
                configuration_url="https://10.4.0.6",
                via_manager_device_id="mgr_dev_id_1",
                supports_via_device_id=True,
            )
            self.assertEqual(built.as_dict()["via_device_id"], "mgr_dev_id_1")

            reg_calls: list[tuple[str, dict]] = []

            class FakeEntryObj:
                id = "mgr_dev_id_1"

            class FakeDevReg202612:
                def async_get_or_create_from_info(self, *, config_entry_id: str, device_info=None):
                    reg_calls.append(("from_info", {"entry": config_entry_id, "info": device_info}))
                    return FakeEntryObj()

            class FakeConfigEntryObj:
                entry_id = "entry_314"

            with unittest.mock.patch.object(
                dev_mod.dr, "async_get", return_value=FakeDevReg202612()
            ):
                mgr_di = DataclassDeviceInfoFake(
                    identifiers={(const_mod.DOMAIN, "G3NT522_iDRAC.Embedded.1")}
                )
                dev_id = dev_mod.register_device_entry(object(), FakeConfigEntryObj(), mgr_di)  # type: ignore[arg-type]
                self.assertEqual(dev_id, "mgr_dev_id_1")
                self.assertEqual(len(reg_calls), 1)
        finally:
            dev_mod.DeviceInfo = orig_di

    def test_standalone_chassis_units_child_devices_partial_failures_and_status_coordinator(self) -> None:
        sys1_info = SystemInfo(
            id="System.Embedded.1",
            name="node1",
            chassis_id="Chassis.1",
            cooled_by=("Fan.Shared", "Fan.Dedicated1"),
            powered_by=("PSU.Shared",),
        )
        sys2_info = SystemInfo(
            id="System.Embedded.2",
            name="node2",
            chassis_id="Chassis.1",
            cooled_by=("Fan.Shared",),
            powered_by=("PSU.Shared",),
        )
        systems_info_map = {"System.Embedded.1": sys1_info, "System.Embedded.2": sys2_info}

        self.assertEqual(
            dev_mod.resolve_served_systems_for_fan("Fan.Dedicated1", "Chassis.1", systems_info_map),
            ("System.Embedded.1",),
        )
        self.assertEqual(
            dev_mod.resolve_served_systems_for_fan("Fan.Shared", "Chassis.1", systems_info_map),
            ("System.Embedded.1", "System.Embedded.2"),
        )

        fan_single_di = dev_mod.build_fan_device_info(
            "TAG1",
            "Chassis.1",
            "Fan.Dedicated1",
            FanReading(id="Fan.Dedicated1", name="Fan 1", speed_rpm=3600),
            prefix_label="node1",
            via_system_device_id="dev_sys_1",
            supports_via_device_id=True,
        )
        self.assertEqual(fan_single_di.get("via_device_id"), "dev_sys_1")

        fan_shared_di = dev_mod.build_fan_device_info(
            "TAG1",
            "Chassis.1",
            "Fan.Shared",
            FanReading(id="Fan.Shared", name="Shared Fan", speed_rpm=4500),
            prefix_label="Chassis.1",
            via_system_device_id=None,
            supports_via_device_id=True,
        )
        self.assertNotIn("via_device_id", fan_shared_di)

        class DummyCoord:
            def __init__(self, data):
                self.data = data
                self.last_update_success = True

            def async_add_listener(self, update_callback, context=None):
                return lambda: None

        chassis_snap_off = coord_mod.ChassisTelemetrySnapshot(
            thermal=ThermalTelemetry(
                fans={
                    "Fan.Dedicated1": FanReading(
                        id="Fan.Dedicated1", name="Fan 1", speed_rpm=None, health="OK"
                    )
                },
                temperatures={
                    "CPU1 Temp": TemperatureReading(
                        id="CPU1 Temp", name="CPU1 Temp", reading_celsius=None
                    ),
                    "System Board Inlet Temp": TemperatureReading(
                        id="Inlet", name="System Board Inlet Temp", reading_celsius=21
                    ),
                },
            ),
            power=PowerTelemetry(
                consumption=PowerConsumption(consumed_watts=None, capacity_watts=750),
                psus={
                    "PSU.1": PSUReading(
                        id="PSU.1",
                        name="PS1",
                        line_input_voltage=230.0,
                        power_capacity_watts=750,
                        power_output_watts=95,
                        health="OK",
                        state="StandbyOffline",
                    )
                },
            ),
        )
        hw_snap_off = coord_mod.HardwareInventorySnapshot(
            processors={
                "CPU.Socket.1": ProcessorReading(
                    id="CPU.Socket.1",
                    name="CPU 1",
                    temperature_celsius=None,
                    total_cores=8,
                )
            }
        )

        chassis_coord = DummyCoord(chassis_snap_off)
        hw_coord = DummyCoord(hw_snap_off)
        sys1 = coord_mod.SystemRuntimeData(
            system_id="System.Embedded.1",
            service_tag="TAG1",
            polling_seconds=30,
            system_info=sys1_info,
            device_info=DeviceInfo(),
            device_entry_id="dev_sys_1",
            chassis_coordinator=chassis_coord,  # type: ignore[arg-type]
            hardware_coordinator=hw_coord,  # type: ignore[arg-type]
        )

        persisted_uids = frozenset(
            {
                "TAG1_System.Embedded.1_PowerConsumedWatts",
                "TAG1_System.Embedded.1_cpu_CPU.Socket.1_temperature",
                "TAG1_chassis_Chassis.1_fan_Fan.Dedicated1_speed",
            }
        )
        runtime = coord_mod.IdracEntryRuntimeData(
            api=None,  # type: ignore[arg-type]
            service_tag="TAG1",
            polling_seconds=30,
            subdevice_options=coord_mod.SubdeviceOptions(),
            systems={"System.Embedded.1": sys1},
            persisted_unique_ids=persisted_uids,
        )
        runtime.chassis_units["Chassis.1"] = coord_mod.ChassisUnitRuntimeData(
            chassis_id="Chassis.1",
            service_tag="TAG1",
            coordinator=chassis_coord,  # type: ignore[arg-type]
            fan_devices={"Fan.Dedicated1": fan_single_di},
            fan_cooled_systems={"Fan.Dedicated1": ("System.Embedded.1",)},
            psu_devices={
                "PSU.1": dev_mod.build_psu_device_info(
                    "TAG1",
                    "Chassis.1",
                    "PSU.1",
                    chassis_snap_off.power.psus["PSU.1"],
                    prefix_label="node1",
                    via_system_device_id="dev_sys_1",
                    supports_via_device_id=True,
                )
            },
            psu_powered_systems={"PSU.1": ("System.Embedded.1",)},
        )

        all_sensor_entities: list[object] = []

        class FakeConfigEntry:
            entry_id = "entry_test"

        class FakeHass:
            data = {const_mod.DOMAIN: {"entry_test": runtime}}

        asyncio.run(
            sensor_mod.async_setup_entry(
                FakeHass(), FakeConfigEntry(), lambda ents: all_sensor_entities.extend(ents)  # type: ignore[arg-type]
            )
        )

        uids = {e.unique_id for e in all_sensor_entities}
        self.assertIn("TAG1_System.Embedded.1_PowerConsumedWatts", uids)
        self.assertIn("TAG1_System.Embedded.1_System Board Inlet Temp", uids)
        self.assertNotIn("TAG1_System.Embedded.1_CPU1 Temp", uids)
        self.assertIn("TAG1_System.Embedded.1_cpu_CPU.Socket.1_temperature", uids)
        self.assertIn("TAG1_chassis_Chassis.1_fan_Fan.Dedicated1_speed", uids)
        self.assertIn("TAG1_chassis_Chassis.1_psu_PSU.1_voltage", uids)
        self.assertIn("TAG1_chassis_Chassis.1_psu_PSU.1_capacity", uids)

        watt_ent = next(
            e for e in all_sensor_entities if e.unique_id == "TAG1_System.Embedded.1_PowerConsumedWatts"
        )
        self.assertFalse(watt_ent.available)
        self.assertIsNone(watt_ent.native_value)

        ch_bin = build_chassis_unit_binary_sensors(runtime)
        self.assertEqual(len(ch_bin), 2)
        psu_health = next(b for b in ch_bin if "_psu_" in b.unique_id)
        self.assertFalse(psu_health.is_on)
        self.assertEqual(psu_health.extra_state_attributes["powered_systems"], ["System.Embedded.1"])

        # ChildDeviceInfo (HA 2026.11+ UniFi-style nested tree) with short names
        class FakeChildDeviceInfo:
            def __init__(self, *, identifiers, name, parent_device_id):
                self.identifiers = identifiers
                self.name = name
                self.parent_device_id = parent_device_id

        orig_child_cls = dev_mod.ChildDeviceInfo
        try:
            dev_mod.ChildDeviceInfo = FakeChildDeviceInfo  # type: ignore[assignment]
            cpu_child = dev_mod.build_cpu_device_info(
                "TAG1",
                "System.Embedded.1",
                ProcessorReading(id="CPU.Socket.1", name="CPU 1", socket="CPU.Socket.1"),
                parent_device_id="dev_sys_1",
            )
            self.assertIsInstance(cpu_child, FakeChildDeviceInfo)
            self.assertEqual(cpu_child.name, "CPU.Socket.1")
            self.assertEqual(cpu_child.parent_device_id, "dev_sys_1")

            dev_mod.ChildDeviceInfo = None
            cpu_legacy = dev_mod.build_cpu_device_info(
                "TAG1",
                "System.Embedded.1",
                ProcessorReading(id="CPU.Socket.1", name="CPU 1", socket="CPU.Socket.1"),
                parent_device_id="dev_sys_1",
            )
            self.assertEqual(cpu_legacy.get("name"), "CPU.Socket.1")
            self.assertNotIn("parent_device_id", cpu_legacy)
        finally:
            dev_mod.ChildDeviceInfo = orig_child_cls

        # Partial vs total failure in ChassisTelemetryCoordinator
        class FailingThermalApi:
            def get_thermal_telemetry(self, system_id):
                raise TimeoutError("Thermal timeout")

            def get_power_telemetry(self, system_id):
                return chassis_snap_off.power

        class FailingAllChassisApi:
            def get_thermal_telemetry(self, system_id):
                raise TimeoutError("Thermal timeout")

            def get_power_telemetry(self, system_id):
                raise TimeoutError("Power timeout")

        class FakeHassSync:
            async def async_add_executor_job(self, func, *args):
                return func(*args)

        partial_coord = coord_mod.ChassisTelemetryCoordinator(
            FakeHassSync(), FailingThermalApi(), "System.Embedded.1", "Chassis.1", 30  # type: ignore[arg-type]
        )
        partial_coord.data = chassis_snap_off
        partial_snap = asyncio.run(partial_coord._async_update_data())
        self.assertFalse(partial_snap.thermal_ok)
        self.assertTrue(partial_snap.power_ok)

        partial_coord.data = partial_snap
        partial_coord.last_update_success = True
        fan_health = GenericHealthBinarySensor(
            coordinator=partial_coord,
            unique_id="u_fan",
            device_info=fan_single_di,
            extractor=lambda s: s.thermal.fans.get("Fan.Dedicated1"),
            problem_fn=lambda f: False,
            attrs_fn=lambda f: {},
            category_ok_fn=lambda s: s.thermal_ok,
        )
        psu_health_partial = GenericHealthBinarySensor(
            coordinator=partial_coord,
            unique_id="u_psu",
            device_info=fan_single_di,
            extractor=lambda s: s.power.psus.get("PSU.1"),
            problem_fn=lambda p: False,
            attrs_fn=lambda p: {},
            category_ok_fn=lambda s: s.power_ok,
        )
        self.assertFalse(fan_health.available)
        self.assertTrue(psu_health_partial.available)

        total_fail_coord = coord_mod.ChassisTelemetryCoordinator(
            FakeHassSync(), FailingAllChassisApi(), "System.Embedded.1", "Chassis.1", 30  # type: ignore[arg-type]
        )
        with self.assertRaises(UpdateFailed):
            asyncio.run(total_fail_coord._async_update_data())

        # Unified 5s SystemStatusCoordinator & ServerPowerButton refresh
        class FakeStatusApi:
            def __init__(self):
                self.status = ("On", "OK")
                self.calls = 0
                self.triggered = []

            def get_system_status(self, system_id):
                self.calls += 1
                return self.status

            def trigger_power_action(self, system_id, action):
                self.triggered.append((system_id, action))

        fake_status_api = FakeStatusApi()
        status_coord = coord_mod.SystemStatusCoordinator(
            FakeHassSync(), fake_status_api, "System.Embedded.1"  # type: ignore[arg-type]
        )
        self.assertEqual(status_coord.update_interval.total_seconds(), 5)
        status_coord.data = asyncio.run(status_coord._async_update_data())
        status_coord.last_update_success = True
        self.assertEqual(fake_status_api.calls, 1)

        refresh_calls = {"n": 0}

        async def fake_request_refresh():
            refresh_calls["n"] += 1
            status_coord.data = await status_coord._async_update_data()

        status_coord.async_request_refresh = fake_request_refresh  # type: ignore[method-assign]

        sys1.status_coordinator = status_coord
        sys1.hardware_coordinator = None

        bin_entities: list[object] = []
        asyncio.run(
            bin_mod.async_setup_entry(
                FakeHass(), FakeConfigEntry(), lambda ents: bin_entities.extend(ents)  # type: ignore[arg-type]
            )
        )
        power_ent = next(e for e in bin_entities if e.unique_id.endswith("_status"))
        health_ent = next(e for e in bin_entities if e.unique_id.endswith("_Health"))

        self.assertIs(power_ent.is_on, True)
        self.assertIs(health_ent.is_on, False)

        fake_status_api.status = ("Off", None)
        pwr_btn = ServerPowerButton(
            hass=FakeHassSync(),  # type: ignore[arg-type]
            api=fake_status_api,  # type: ignore[arg-type]
            service_tag="TAG1",
            system_id="System.Embedded.1",
            action="ForceOff",
            device_info=sys1.device_info,
            status_coordinator=status_coord,
        )
        asyncio.run(pwr_btn.async_press())
        self.assertEqual(fake_status_api.triggered, [("System.Embedded.1", "ForceOff")])
        self.assertEqual(refresh_calls["n"], 1)

        power_ent._sync_from_coordinator()
        health_ent._sync_from_coordinator()
        self.assertIs(power_ent.is_on, False)
        self.assertIs(health_ent.is_on, True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
