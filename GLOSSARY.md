# Dell iDRAC Redfish Integration

Home Assistant integration for monitoring and controlling Dell PowerEdge servers out-of-band through the iDRAC Redfish interface across multiple hardware generations.

## Language

### Hardware & Topology

**iDRAC Controller**:
The out-of-band baseboard management controller (`iDRAC.Embedded.x`) embedded in a Dell PowerEdge server, responsible for exposing telemetry and lifecycle actions even when the host OS is powered off.
_Avoid_: BMC manager, management node, hub

**iDRAC Generation**:
The hardware and Redfish dialect family of an iDRAC Controller — specifically iDRAC7 (12G), iDRAC8 (13G), or iDRAC9 (14G–16G) — determining which Redfish schemas and capabilities are supported.
_Avoid_: API version, firmware tier

**Embedded System**:
A managed physical server node (`System.Embedded.x`) supervised by an iDRAC Controller, owning its power state, overall health, boot configuration, and internal hardware inventory.
_Avoid_: Member, host machine, sub-server

**Populated Sub-Device**:
A physical hardware part installed inside a specific Embedded System — a CPU socket, Memory Module (DIMM), Physical Drive, or PCIe Device — excluding empty (`Absent`) slots or bays.
_Avoid_: Child component, slot entry

**Chassis Unit**:
A populated Power Supply Unit (PSU) or Cooling Fan installed in the server chassis (`Absent` bays excluded), correlated to the Embedded System(s) it powers or cools and capable of being shared across multiple Embedded Systems in multi-node chassis.
_Avoid_: Fan/PSU sensor, child sub-device

### Telemetry & Session

**Redfish Session**:
The single authenticated session slot held against an iDRAC Controller; at most one active session may exist per configured controller, and re-authentication occurs only after that session ceases to exist on the controller.
_Avoid_: Connection pool, login handle

**Thermal Telemetry**:
The combined cooling fan readings and temperature sensor readings belonging to an Embedded System's chassis.
_Avoid_: Fan/temp dict, thermal sensor list

**Power Telemetry**:
The combined chassis electrical power draw (including power cap policy) and individual Power Supply Unit readings for an Embedded System.
_Avoid_: Electricity data, watt/PSU info

**Boot Override**:
The one-shot or persistent target device (such as PXE, HDD, or BIOS Setup) selected for the Embedded System's next reboot.
_Avoid_: Boot flag, next first boot
