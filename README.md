<p align="center">
  <img src="assets/icon@2x.png" alt="Redundant Device Tracker" width="160">
</p>

<h1 align="center">Redundant Device Tracker</h1>

<p align="center">
  A Home Assistant integration that combines several device trackers of the same thing into one.
</p>

<p align="center">
  <img alt="Home Assistant" src="https://img.shields.io/badge/Home%20Assistant-2026.10%2B-41BDF5?logo=homeassistant&logoColor=white">
  <img alt="HACS" src="https://img.shields.io/badge/HACS-custom-orange">
  <img alt="IoT class" src="https://img.shields.io/badge/IoT-calculated-success">
  <img alt="Licence" src="https://img.shields.io/badge/licence-MIT-blue">
</p>

---

## What it is for

A car can have a Bluetooth tag that reports its position late. The phone of the driver knows the position sooner, but only while the phone is in the car. This integration makes one tracker for the car from both.

## How it works

You give it a list of items. Each item is a device tracker with an optional condition.

1. An item is eligible when it has no condition, or when its condition is true. Its tracker must also have a state other than `unknown` or `unavailable`.
2. Among the eligible items, the tracker that reported last is followed. If two reported at the same time, the item that is higher in the list is followed.
3. A report is a new state, position or accuracy. A tracker that writes the same position again does not count as a new report. This is also true when it was unavailable in between, or when Home Assistant restarts.

If the followed tracker has no coordinates, for example a router tracker, its zone is used. A place name that is not one of your zones becomes `not_home`.

## Install

Redundant Device Tracker is a HACS custom repository.

1. In HACS, open the menu at the top right and choose **Custom repositories**.
2. Add `https://github.com/calielc/redundant-device-tracker` with the type **Integration**.
3. Search for **Redundant Device Tracker** in HACS, download it and restart Home Assistant.
4. Go to **Settings**, **Devices & services**, **Add integration** and choose **Redundant Device Tracker**.

To install by hand, copy the folder `custom_components/redundant_device_tracker` into the `custom_components` folder of your configuration and restart Home Assistant.

## Configuration

Enter a name, pick the first tracker and, if you want, set a picture. Then choose **Configure** on the entry to add, change or remove items, or to change the picture.

| Field | Meaning |
|---|---|
| Device tracker | The tracker of this item |
| Only when this entity | The entity of the condition. Leave it empty for an item that is always eligible |
| Attribute | An attribute of that entity. Leave it empty to use its state |
| Is equal to | The value that makes the condition true. Upper and lower case are the same |

Example for a car:

| Device tracker | Condition |
|---|---|
| `device_tracker.car_tag` | none |
| `device_tracker.anna_phone` | `binary_sensor.anna_phone_connected_to_car` is `on` |

## Entities

Each entry is one device with three entities.

| Entity | Shows |
|---|---|
| Device tracker | The position of the followed tracker |
| Last update | When the followed tracker last reported |
| Updated by | The entity ID of the followed tracker |

The map shows the picture you set: a path such as `/local/car.png` for a file in the `www` folder of your configuration, or a web address. Without one, the device tracker uses the picture of the first tracker in the list that has one.

The device tracker also has these attributes:

| Attribute | Shows |
|---|---|
| `active_source` | The entity ID of the followed tracker |
| `reason` | Why it is followed |
| `sources` | All the trackers and condition entities that are watched |

## Development

The tests need Home Assistant and cannot run on Windows. Use Linux, macOS or WSL.

```bash
python -m venv .venv
. .venv/bin/activate
pip install -r requirements_test.txt
ruff check .
ruff format --check .
pytest --cov
```

Each merge into `main` makes a release. The title of the pull request, `type: description`, chooses the version: `feat` is a minor version, `feat!` is a major version, and any other type is a patch.
