<p align="center">
  <img src="custom_components/ha_idrac_redfish/brand/logo.png" alt="ha_idrac_redfish logo" width="180" />
</p>

# ha_idrac_redfish

Home Assistant custom integration for monitoring and controlling **Dell PowerEdge** servers via the **iDRAC Redfish API**.

Supports **iDRAC7 (12G)**, **iDRAC8 (13G)**, and **iDRAC9 (14G–16G)** with automatic generation detection (or manual override).

---

## What It Monitors & Controls

- **iDRAC Controller**: health status, reset buttons, and EventService/SSE status.
- **Server / Embedded System**: power & health status (5s polling), total power draw (`W`), board/chassis temperatures (`°C`), total memory (`GiB`), power action buttons, and **Next Boot Override** selector.
- **Hardware Sub-Devices** *(only populated slots are created)*:
  - **CPUs**: health, temperature, power draw, cores, max clock speed
  - **RAM (DIMMs)**: health, capacity, speed, temperature, power draw
  - **Drives (HDD/SSD/NVMe)**: health (with failure prediction), capacity, media life left, temperature, power draw, link speed
  - **PCIe Devices**: health, temperature, power draw, lanes in use
- **Chassis Units** *(absent bays excluded)*:
  - **Cooling Fans**: health, speed (`RPM` or `%`)
  - **PSUs**: health, input voltage (`V`), rated capacity (`W`)

### Reliability
- Single thread-safe Redfish session per iDRAC controller (re-authenticates only on `401`).
- Partial failure isolation: if one sensor group fails, only those entities become `unavailable`.
- Entities are preserved as `unavailable` when Home Assistant restarts while the server is powered off.
- Translations available in **English** and **Italian**.

---

## Installation

### Via HACS (Custom Repository)
1. Open **HACS** in Home Assistant.
2. Go to **Integrations → ⋮ → Custom repositories**.
3. Add `https://github.com/loso2255/HA_idrac7_redfish` with category **Integration**.
4. Search for **ha_idrac_redfish**, download it, and restart Home Assistant.

### Manual
Copy `custom_components/ha_idrac_redfish` into your Home Assistant `/config/custom_components/` folder:

```bash
git clone https://github.com/loso2255/HA_idrac7_redfish.git
cp -r HA_idrac7_redfish/custom_components/ha_idrac_redfish /config/custom_components/
```

Restart Home Assistant, then go to **Settings → Devices & Services → Add Integration** and search for **ha_idrac_redfish**.

> **Note:** The folder inside `custom_components/` must be named exactly `ha_idrac_redfish`.

---

## Configuration

During setup, you can pick which Embedded Systems to monitor. From the integration's **Options** menu you can:
- Update host, credentials, iDRAC generation, and polling interval.
- Enable or disable specific Embedded Systems.
- Toggle hardware categories independently (**CPUs**, **RAM**, **Disks**, **PCIe**, **Cooling fans**, **PSUs**).

---

## Important Notes

- **First-time setup must be done with the server powered ON**: iDRAC Redfish does not expose all sensors and hardware inventory while the host is off. After the initial setup, HA restarts while powered off will keep existing entities as `unavailable`.
- Live hardware testing has been done on **iDRAC7** and **iDRAC9**. **iDRAC8** is implemented and unit-tested, but I don't have an iDRAC8 server to test on real hardware.
- Compatible with **Home Assistant 2026.11+** (with fallback for older versions) and **Python 3.14**.
- Please report bugs or firmware quirks via GitHub Issues.

---

## Running Tests

```powershell
.\venv\Scripts\python.exe -m unittest discover -s tests -v
```

---

## Note from the dev

Have fun! I hope this becomes more useful over time and that I won't have to make breaking changes.