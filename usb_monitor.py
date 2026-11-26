import subprocess
import re
import json
import time
from datetime import datetime

import paho.mqtt.client as mqtt
from ina219 import INA219
from ina219 import DeviceRangeError


# CONFIGURATION
MQTT_BROKER = "localhost"
MQTT_PORT = 1883
MQTT_TOPIC = "factory/usb/events"
MQTT_ELECTRICAL_TOPIC = "factory/usb/electrical"

SCAN_INTERVAL = 2  # seconds

# INA219 configuration.
# Shunt resistor value must match the one wired on the sensor board.
SHUNT_OHMS = 0.01  #confirmed through the INA chip

# Known internal USB components of this Raspberry Pi.
# Do not exclude devices by their position in the lsusb list.
INTERNAL_USB_DEVICES = {
    ("1d6b", "0002"),  # Linux Foundation USB root hub
    ("0424", "2514"),  # Internal USB hubs
    ("0424", "7800"),  # Internal LAN78xx Ethernet controller
}


# RUN LINUX COMMANDS
def run_command(command):
    """Execute a Linux command and return its standard output."""
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=False
        )

        if result.returncode != 0:
            error = result.stderr.strip()
            if error:
                print(f"Command warning: {error}")

        return result.stdout

    except OSError as exc:
        print(f"Could not execute {command[0]}: {exc}")
        return ""


# BASIC USB INFORMATION: lsusb
def get_usb_devices():
    output = run_command(["lsusb"])
    return output.splitlines()


def extract_device_ids(line):
    """
    Example:
    Bus 001 Device 006: ID 8644:8003 Intenso GmbG Micro Line
    """

    pattern = (
        r"Bus\s+\d+\s+Device\s+(\d+):\s+ID\s+"
        r"([0-9a-fA-F]{4}):([0-9a-fA-F]{4})\s+(.*)"
    )

    match = re.search(pattern, line)

    if not match:
        return None

    return {
        "device_number": match.group(1),
        "vendor_id": match.group(2).lower(),
        "product_id": match.group(3).lower(),
        "name": match.group(4).strip()
    }


# DETAILED USB INFORMATION: lsusb -v
def get_usb_details(vendor_id, product_id):
    """
    Read descriptors, including USB version, manufacturer,
    product, serial number and interface class.

    sudo is used because some descriptors may require
    elevated permissions on this system.
    """

    return run_command([
        "sudo",
        "lsusb",
        "-v",
        "-d",
        f"{vendor_id}:{product_id}"
    ])


def extract_details(output):
    details = {}

    # Parse one line at a time to avoid matching across lines.
    for line in output.splitlines():
        stripped = line.strip()

        if stripped.startswith("bcdUSB"):
            parts = stripped.split(None, 1)

            if len(parts) == 2 and "usb_version" not in details:
                details["usb_version"] = parts[1].strip()

        elif stripped.startswith("iManufacturer"):
            parts = stripped.split(None, 2)

            if len(parts) == 3 and parts[1] != "0":
                details.setdefault("manufacturer", parts[2].strip())

        elif stripped.startswith("iProduct"):
            parts = stripped.split(None, 2)

            if len(parts) == 3 and parts[1] != "0":
                details.setdefault("product", parts[2].strip())

        elif stripped.startswith("iSerial"):
            parts = stripped.split(None, 2)

            if len(parts) == 3 and parts[1] != "0":
                details.setdefault("serial", parts[2].strip())

        elif stripped.startswith("bInterfaceClass"):
            parts = stripped.split(None, 2)

            if len(parts) == 3:
                details.setdefault("class", parts[2].strip())

    return details


# USB TREE: lsusb -t
def get_usb_tree():
    output = run_command(["lsusb", "-t"])
    return output.splitlines()


def parse_usb_tree(lines):
    devices = {}

    pattern = re.compile(
        r"Dev\s+(\d+).*?"
        r"Class=([^,]+),\s+"
        r"Driver=([^,]+),\s+"
        r"(\S+)"
    )

    for line in lines:
        match = pattern.search(line)

        if not match:
            continue

        device_number = match.group(1)

        devices[device_number] = {
            "tree_class": match.group(2).strip(),
            "driver": match.group(3).strip(),
            "speed": match.group(4).strip()
        }

    return devices


# STORAGE INFORMATION: lsblk JSON
def get_storage_devices():
    output = run_command([
        "lsblk",
        "-J",
        "-o",
        "NAME,SIZE,TYPE,FSTYPE,LABEL,MOUNTPOINTS,RM"
    ])

    if not output:
        return []

    try:
        return json.loads(output).get("blockdevices", [])
    except json.JSONDecodeError:
        return []


def get_first_mountpoint(device):
    """Find a mountpoint on a disk or one of its partitions."""

    mountpoints = device.get("mountpoints") or []

    for mountpoint in mountpoints:
        if mountpoint:
            return mountpoint

    for child in device.get("children") or []:
        mountpoint = get_first_mountpoint(child)

        if mountpoint:
            return mountpoint

    return None


def get_storage_info():
    """
    Get information about removable storage disks.
    This prototype assumes one USB storage device at a time.
    """

    storage_map = {}

    for disk in get_storage_devices():

        if disk.get("type") != "disk":
            continue

        if not disk.get("rm"):
            continue

        disk_name = disk.get("name")

        if not disk_name:
            continue

        storage = {
            "device": f"/dev/{disk_name}",
            "size": disk.get("size"),
            "filesystem": disk.get("fstype"),
            "label": disk.get("label"),
            "mountpoint": get_first_mountpoint(disk)
        }

        # Include the first partition when available.
        for partition in disk.get("children") or []:

            if partition.get("type") != "part":
                continue

            storage["partition"] = f"/dev/{partition['name']}"

            storage["filesystem"] = (
                partition.get("fstype") or storage["filesystem"]
            )

            storage["label"] = (
                partition.get("label") or storage["label"]
            )

            break

        storage_map[storage["device"]] = storage

    return storage_map


# ELECTRICAL MEASUREMENT: INA219
def init_ina219():
    """
    Initialize the INA219 sensor over I2C.
    Returns None if the sensor cannot be reached, so the rest
    of the monitor can keep running without electrical data.
    """

    try:
        sensor = INA219(SHUNT_OHMS)
        sensor.configure()
        print("INA219 initialized.")
        return sensor

    except Exception as exc:
        print(f"INA219 initialization failed: {exc}")
        return None


def get_electrical_data(sensor):
    """
    Read bus voltage, current and power from the INA219.
    Returns None values if a reading is out of range or the
    sensor is unavailable.
    """

    if sensor is None:
        return {
            "voltage_V": None,
            "current_mA": None,
            "power_mW": None
        }

    try:
        return {
            "voltage_V": round(sensor.voltage(), 3),
            "current_mA": round(sensor.current(), 2),
            "power_mW": round(sensor.power(), 2)
        }

    except DeviceRangeError:
        print("INA219 reading out of range.")
        return {
            "voltage_V": None,
            "current_mA": None,
            "power_mW": None
        }


# COMPLETE USB SCAN
def scan_usb_devices():
    devices = []

    usb_lines = get_usb_devices()
    tree_lines = get_usb_tree()

    tree_devices = parse_usb_tree(tree_lines)
    storage_map = get_storage_info()

    for line in usb_lines:

        ids = extract_device_ids(line)

        if not ids:
            continue

        vendor_id = ids["vendor_id"]
        product_id = ids["product_id"]
        device_number = ids["device_number"]

        # Ignore the known internal hardware.
        if (vendor_id, product_id) in INTERNAL_USB_DEVICES:
            continue

        descriptor_output = get_usb_details(
            vendor_id,
            product_id
        )

        details = extract_details(descriptor_output)

        device = {
            "device_number": device_number,
            "vendor_id": vendor_id,
            "product_id": product_id,
            "name": ids["name"],
            "internal": False,
            **details
        }

        tree_info = tree_devices.get(device_number)

        if tree_info:
            device["driver"] = tree_info["driver"]
            device["speed"] = tree_info["speed"]

        # Add storage information for mass-storage devices.
        if device.get("class") == "Mass Storage" and storage_map:
            device["storage"] = next(iter(storage_map.values()))

        devices.append(device)

    return devices


# STABLE DEVICE IDENTITY
def get_device_identity(device):
    """
    USB device numbers may change after reconnecting.
    Prefer VID + PID + serial for identity.
    """

    if device.get("serial"):
        return (
            device["vendor_id"],
            device["product_id"],
            device["serial"]
        )

    return (
        device["vendor_id"],
        device["product_id"],
        device["name"]
    )


# MQTT
def connect_mqtt():
    client = mqtt.Client()

    client.connect(
        MQTT_BROKER,
        MQTT_PORT,
        keepalive=60
    )

    client.loop_start()

    print(f"MQTT connected to {MQTT_BROKER}:{MQTT_PORT}")
    print(f"Publishing topic: {MQTT_TOPIC}")
    print(f"Publishing electrical topic: {MQTT_ELECTRICAL_TOPIC}")

    return client


def publish_event(client, event_type, device, sensor):
    """
    Publish a USB connect/disconnect event.
    An electrical snapshot is attached so that the power draw
    at the moment of connection can be correlated with the
    device in the supervision interface.
    """

    event = {
        "event": event_type,
        "timestamp": datetime.now().astimezone().isoformat(
            timespec="seconds"
        ),
        "device": device,
        "electrical": get_electrical_data(sensor)
    }

    payload = json.dumps(event)

    print("\n========== USB EVENT ==========")
    print(json.dumps(event, indent=4))
    print("===============================")

    try:
        result = client.publish(
            MQTT_TOPIC,
            payload,
            qos=1
        )

        if result.rc == mqtt.MQTT_ERR_SUCCESS:
            print("MQTT: event queued for publishing.")
        else:
            print(f"MQTT publish error: {result.rc}")

    except Exception as exc:
        print(f"MQTT publishing failed: {exc}")


def publish_electrical(client, sensor):
    """
    Publish a standalone electrical measurement, independent of
    USB connect/disconnect events, for continuous monitoring.
    """

    reading = {
        "timestamp": datetime.now().astimezone().isoformat(
            timespec="seconds"
        ),
        **get_electrical_data(sensor)
    }

    payload = json.dumps(reading)

    try:
        result = client.publish(
            MQTT_ELECTRICAL_TOPIC,
            payload,
            qos=0
        )

        if result.rc != mqtt.MQTT_ERR_SUCCESS:
            print(f"MQTT electrical publish error: {result.rc}")

    except Exception as exc:
        print(f"MQTT electrical publishing failed: {exc}")


def monitor_usb_devices():

    client = None
    previous_devices = {}

    sensor = init_ina219()

    try:
        # Authenticate once before using sudo lsusb -v.
        subprocess.run(["sudo", "-v"], check=True)

        client = connect_mqtt()

        print("USB monitor started.")
        print("Press CTRL+C to stop.\n")

        while True:

            current_list = scan_usb_devices()

            current_devices = {
                get_device_identity(device): device
                for device in current_list
            }

            # Newly detected devices.
            for identity, device in current_devices.items():

                if identity not in previous_devices:
                    publish_event(client, "connected", device, sensor)

            # Devices that disappeared.
            for identity, device in previous_devices.items():

                if identity not in current_devices:
                    publish_event(client, "disconnected", device, sensor)

            # Continuous electrical telemetry, independent of
            # whether a USB event occurred on this cycle.
            publish_electrical(client, sensor)

            previous_devices = current_devices

            time.sleep(SCAN_INTERVAL)

    except KeyboardInterrupt:
        print("\nUSB monitor stopped.")

    except Exception as exc:
        print(f"USB monitor error: {exc}")

    finally:
        if client is not None:
            client.loop_stop()
            client.disconnect()



if __name__ == "__main__":
    monitor_usb_devices()