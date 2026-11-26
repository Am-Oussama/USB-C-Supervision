# USB-C Device Supervision and Electrical Measurement

A Raspberry Pi based IoT chain that **identifies USB devices automatically**, **measures their power consumption** with an INA219 sensor, **publishes everything over MQTT** and **displays it on a Node-RED dashboard**.

Final year project (PFA), Bachelor's degree in Computer Systems Engineering (Embedded Systems & IoT), 2025–2026.

## Why this project

A USB fault often has an electrical origin, but the information needed to diagnose it comes from two separate sources: the **identity** of the device (available under Linux) and its **voltage and current** (which need dedicated measurement hardware). This project brings both into a single view, with a simple and extensible chain.

## Project status

| Part | Status |
|---|---|
| USB detection and identification (Python, `lsusb`, `lsblk`) | Done and tested |
| MQTT publication (Mosquitto) | Done and tested |
| Node-RED dashboard | Done and tested |
| Node-RED flows export | Not included yet; the flows are described in the [Node-RED dashboard](#node-red-dashboard) section |
| INA219 software chain (initialisation, reading, MQTT, gauges) | Developed and tested functionally; sensor detected on the I²C bus at address `0x40` |
| **Electrical measurement on a real device** | **Not validated**: the final assembly of the USB-C connector with the INA219 in the power path was not completed |
| FUSB302 (USB Power Delivery controller) | Documentation study only, not integrated |

The USB tests were run with devices plugged into the Raspberry Pi's built-in USB ports. 6 of the 7 functional requirements are validated (see [Requirements](#requirements-and-validation)); the measurement requirement is partial.

## Features

- Detects the connection and disconnection of USB devices by comparing the bus state every 2 seconds, ignoring the Raspberry Pi's internal USB hardware.
- Extracts the device identity: vendor and product IDs, manufacturer, product name, serial number, USB version, class, driver and negotiated speed.
- For storage devices: size, file system, label and mount point.
- Reads voltage, current and power from an INA219 (I²C).
- Publishes events and measurements on two MQTT topics with different quality of service.
- Shows the current device and the electrical values on a web dashboard.
- Keeps running if the sensor cannot be initialised or a reading is out of range (the electrical values are then `null`), and if a Linux command fails.

## Architecture

Everything runs on a single Raspberry Pi 3 Model B+. Logically there are three layers that only communicate through MQTT:

```mermaid
flowchart LR
  subgraph RPi["Raspberry Pi 3 Model B+ (Raspberry Pi OS)"]
    A["Acquisition<br/>Python script<br/>lsusb, lsblk, INA219"] -->|"publish"| B["Processing and transmission<br/>Mosquitto MQTT broker"]
    B -->|"subscribe"| C["Supervision<br/>Node-RED dashboard"]
  end
  D["USB device"] -->|"enumeration"| A
  E["INA219 sensor (I²C)"] --> A
  C --> F["Web browser (/ui)"]
```

Because the layers are separate, a database or another consumer can be added without changing the acquisition script.

## Hardware

| Component | Role |
|---|---|
| Raspberry Pi 3 Model B+ | Central platform: Linux acquisition, Python script, MQTT broker, Node-RED |
| INA219 module (DFRobot Gravity I²C Digital Wattmeter, 10 mΩ shunt; rated 0–26 V and ±8 A by the manufacturer) | Measures bus voltage, current and power |
| USB Type-C female breakout, 24 pins | Gives access to VBUS, GND, CC1, CC2, D+ and D− |
| 5 V / 2.4 A charger | External source that powers the device under test through the INA219 shunt |
| Data-only USB cable | Carries D+/D− from the breakout to a Raspberry Pi USB port |
| Dupont jumper wires | I²C connection between the Raspberry Pi GPIO and the INA219 |
| Pull-up resistors Rp, 56 kΩ | On CC1 and CC2, to advertise a 5 V / 900 mA source |

### I²C wiring (INA219 to Raspberry Pi)

| INA219 pin | Raspberry Pi pin | Physical pin |
|---|---|---|
| VCC | 3.3 V | 1 |
| GND | GND | 6 |
| SDA | GPIO2 (SDA1) | 3 |
| SCL | GPIO3 (SCL1) | 5 |

Enable I²C once with `sudo raspi-config` (Interface Options, I2C), then check the sensor with `i2cdetect -y 1`: the INA219 answers at `0x40`.

### Measurement path

The current drawn by a device cannot be measured on a Raspberry Pi USB port, because the VBUS line of those ports is internal to the board and does not give access to a wire where a shunt can be inserted. The design therefore routes the device's power through the INA219 and keeps the data on a separate path:

```mermaid
flowchart LR
  PSU["5 V charger"] -->|"+5 V"| INA["INA219<br/>IN+ to IN− (shunt)"]
  INA -->|"VBUS"| CONN["USB-C female breakout<br/>(24 pins)"]
  CONN -->|"USB-C cable"| DUT["Device under test"]
  CONN -->|"D+ / D− / GND<br/>data-only USB cable"| PI["Raspberry Pi<br/>USB port"]
  INA <-->|"I²C (SDA, SCL)"| PI
```

- **Power:** the charger's 5 V goes to the INA219 `IN+`, and `IN−` goes to the VBUS line of the USB-C breakout. The shunt is in series between the source and the device. The four VBUS pins of the breakout are tied together.
- **Ground:** the charger, INA219, breakout and Raspberry Pi share a common ground. The GND terminal of the INA219 module is tied to it, because the module measures the bus voltage relative to its GND.
- **Data:** D+ and D− (both rows tied together) go to a Raspberry Pi USB port through a USB cable whose VBUS wire is **not connected**. The device is powered only by the charger, through the shunt, while the Raspberry Pi enumerates it through the data lines.
- **Configuration channels:** a 56 kΩ pull-up resistor from the source's 5 V (before the shunt) to each of CC1 and CC2 makes the breakout behave as a fixed 5 V source.

> **Status:** this path is the documented design. Its final assembly was not completed, so no electrical measurement on a real device has been recorded.

### Hardware photos

Photos of the hardware used in the project.

**INA219 module**

![INA219 module](docs/ina219-module.png)

1. 3-position screw terminal: IN−, GND, IN+
2. DIP switch for the I²C address (A0, A1); both at 0 gives `0x40`
3. 10 mΩ shunt resistor (marked R010)
4. INA219 chip
5. 4-pin I²C header: VCC, GND, SCL, SDA
6. 4-pin I²C connector

**Raspberry Pi 3 Model B+**

![Raspberry Pi 3 Model B+](docs/raspberry-pi-3b-plus.png)

1. USB ports
2. Ethernet
3. 3.5 mm audio jack
4. HDMI
5. 40-pin GPIO header
6. Processor (SoC)
7. Micro-USB power input

## Software stack

| Tool | Version | Usage |
|---|---|---|
| Raspberry Pi OS (Bookworm) | Debian 12 | Operating system |
| Python | 3.11 | Acquisition script |
| Eclipse Paho MQTT | 1.6.1 | MQTT client library |
| pi-ina219 | 1.4.1 | INA219 library |
| Mosquitto | 2.0.18 | Local MQTT broker |
| Node-RED | 3.1.9 | Flows and dashboard |
| node-red-dashboard | 3.6.5 | Dashboard nodes (gauges, template) |

The script uses the `paho-mqtt` 1.x API (`mqtt.Client()` without a callback API version), so the version is pinned to 1.6.1; paho-mqtt 2.x is not compatible.

## MQTT interface

| Topic | Content | QoS | Frequency |
|---|---|---|---|
| `factory/usb/events` | `connected` and `disconnected` events with the device description | 1 | On each state change |
| `factory/usb/electrical` | Voltage, current and power | 0 | Once per scan cycle (about every 2 seconds) |

Connection events use QoS 1 because a connection must not be lost; a measurement repeated at every scan cycle can be lost without consequence, so it uses QoS 0.

Example event (illustrative values, not a measurement):

```json
{
  "event": "connected",
  "timestamp": "2026-08-20T10:31:29+01:00",
  "device": {
    "device_number": "012", "vendor_id": "2717",
    "product_id": "ff40", "name": "Xiaomi Inc. Mi/Redmi series (MTP)",
    "internal": false, "usb_version": "2.00",
    "manufacturer": "Xiaomi", "product": "Redmi 15",
    "serial": "...", "class": "Imaging",
    "driver": "[none]", "speed": "480M"
  },
  "electrical": { "voltage_V": 5.012, "current_mA": 412.5, "power_mW": 2067.5 }
}
```

Example electrical message (illustrative values):

```json
{ "timestamp": "2026-08-20T10:31:31+01:00", "voltage_V": 5.012, "current_mA": 412.5, "power_mW": 2067.5 }
```

A storage device also carries a `storage` object with `device`, `size`, `filesystem`, `label`, `mountpoint` and `partition`. If the INA219 is absent or out of range, the three electrical fields are `null`.

## Node-RED dashboard

Two independent flows, one per topic:

- **USB flow:** subscribes to `factory/usb/events`, formats the message in a *Dashboard Formatter* function node and fills a "USB Monitor" card: device name, state (connected or disconnected), manufacturer, USB version, speed, class, driver, serial number and last event time.
- **Electrical flow:** subscribes to `factory/usb/electrical`, splits the values in an *Electrical Formatter* function node and feeds three gauges: voltage (V), current (mA) and power (mW).

The dashboard is available in a browser at `/ui` on the Node-RED server.

![Node-RED flow and USB Monitor dashboard](docs/dashboard.png)

## Getting started

### Prerequisites

A Raspberry Pi with Raspberry Pi OS, Node-RED with the `node-red-dashboard` palette installed, Mosquitto, and (for measurements) an INA219 module wired as described above.

### Installation (once)

```bash
sudo apt install mosquitto i2c-tools
sudo raspi-config                 # Interface Options > I2C > Enable
i2cdetect -y 1                    # the INA219 should answer at 0x40
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

### Run

```bash
sudo systemctl start mosquitto    # 1. broker first
node-red                          # 2. Node-RED (in its own terminal)
source venv/bin/activate          # 3. Python environment
python3 usb_monitor.py            # 4. supervision script
```

The script asks for the `sudo` password once at start (needed by `lsusb -v`). Stop it cleanly with `CTRL+C`. The broker must be started before the script, which connects to it at launch. Open the dashboard at `http://<raspberry-pi-address>:1880/ui`.

### Configuration

The adjustable parameters are constants at the top of the script:

| Constant | Value | Meaning |
|---|---|---|
| `MQTT_BROKER` | `"localhost"` | Broker address |
| `MQTT_PORT` | `1883` | Broker port |
| `MQTT_TOPIC` | `"factory/usb/events"` | Events topic |
| `MQTT_ELECTRICAL_TOPIC` | `"factory/usb/electrical"` | Measurements topic |
| `SCAN_INTERVAL` | `2` | Seconds between two scans |
| `SHUNT_OHMS` | `0.01` | Shunt resistance of the INA219 module (10 mΩ) |
| `INTERNAL_USB_DEVICES` | set of VID:PID | Raspberry Pi internal devices to ignore |

## Repository structure

```
.
├── README.md
├── usb_monitor.py        supervision script
├── requirements.txt      Python dependencies (pinned versions)
└── docs/                 images used in this README
```

## Requirements and validation

| Ref. | Requirement | Result | Note |
|---|---|---|---|
| BF1 | Detect USB connection and disconnection | Validated | Delay bounded by the 2 s scan interval (plus the scan duration) |
| BF2 | Identify the device | Validated | Vendor, product, VID:PID, serial, USB version, class, driver, speed |
| BF3 | Report storage information | Validated | Size, file system and mount point extracted for the USB flash drive |
| BF4 | Measure voltage, current and power | **Partial** | Software chain complete; physical measurement pending the final USB-C assembly |
| BF5 | Transmit data over MQTT | Validated | Events in QoS 1, measurements in QoS 0 |
| BF6 | Supervise on a dashboard | Validated | Dashboard updated in real time |
| BF7 | Start and stop the supervision | Validated | Start order: Mosquitto, Node-RED, virtual environment, script; clean stop with `CTRL+C` |

### Devices used for the identification tests

| Device | VID:PID | USB class | USB version | Speed | Driver | Storage |
|---|---|---|---|---|---|---|
| USB flash drive | `0781:5567` | Mass Storage | 2.00 | 480M | `usb-storage` | 16 GB, FAT32 |
| Android smartphone (MTP mode) | `2717:ff40` | Imaging (MTP) | 2.00 | 480M | `[none]` | none |
| USB keyboard | `046d:c31c` | HID | 1.10 | 12M | `usbhid` | none |

For each connection the device was detected and a `connected` event published; each disconnection published a `disconnected` event within about 2 seconds.

### Expected consumption (not measured)

The following values are orders of magnitude derived from the USB 2.0 specification. They are the reference for the final validation, **not measurements**.

| Category | Typical voltage | Typical current |
|---|---|---|
| Low-power USB 2.0 device (keyboard, mouse) | 4.75 to 5.25 V | up to 100 mA |
| USB flash drive (read/write) | 4.75 to 5.25 V | 100 to 200 mA |
| Smartphone (charging + MTP) | 4.75 to 5.25 V | 300 to 500 mA |

## Design notes

- **Internal hardware filtering:** `lsusb` also lists the Raspberry Pi's root hub, built-in hubs and Ethernet controller. These are ignored through a VID:PID set built during the first tests.
- **Stable device identity:** Linux assigns a new device number at each reconnection, so a device is identified by the triplet (VID, PID, serial number) rather than by its bus number.
- **Detailed descriptors:** `lsusb -v` needs elevated rights on Raspberry Pi OS; a `sudo -v` at script start avoids repeated password prompts.
- **Sensor errors:** with no device connected, the INA219 can raise a `DeviceRangeError`. The script catches it and returns `null` values instead of stopping.

## Known limitations

- **Polling detection:** the detection delay depends on the 2 second scan period.
- **Fixed internal hardware list:** it is specific to the Raspberry Pi 3 Model B+ and must be adapted for another model.
- **Driver and speed matching:** they come from `lsusb -t` and are matched to each device by its device number, which relies on recent `usbutils` versions that print this number in the same zero-padded format in `lsusb` and `lsusb -t`.
- **One storage device:** the prototype associates the first removable disk found with the device.
- **Measurement range:** the INA219 covers 0 to 26 V, which excludes the extended USB Power Delivery range (28 to 48 V).
- **No power negotiation:** with fixed Rp resistors the device stays at 5 V. Cable orientation, source/sink role and USB-PD negotiation can only be observed with a dedicated controller such as the FUSB302.
- **Final USB-C assembly not completed:** no electrical measurement on a real device has been recorded.

## Roadmap

- Finish the USB-C and INA219 assembly, then record real voltage, current and power measurements and compare them with the expected values above.
- Integrate the FUSB302 on the I²C bus to detect cable orientation, source/sink role and USB Power Delivery negotiation.
- Replace the polling loop with udev rules to reduce detection delay and CPU load.
- Replace or complete the INA219 with a sensor that covers the extended USB-PD voltages (up to 48 V).
- Store history in a time-series database such as InfluxDB connected to the MQTT broker, with time charts on the dashboard.
- Add authentication and encryption to the Mosquitto broker for production use.

## Author

Oussema Amri
