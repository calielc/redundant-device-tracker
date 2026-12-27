<p align="center">
  <img src="assets/icon@2x.png" alt="Redundant Device Tracker" width="160">
</p>

<h1 align="center">Redundant Device Tracker</h1>

<p align="center">
  A Home Assistant integration that combines several device trackers of the same thing into one, and tells if it moves or is stopped.
</p>

<p align="center">
  <img alt="Home Assistant" src="https://img.shields.io/badge/Home%20Assistant-2026.10%2B-41BDF5?logo=homeassistant&logoColor=white">
  <img alt="HACS" src="https://img.shields.io/badge/HACS-custom-orange">
  <img alt="IoT class" src="https://img.shields.io/badge/IoT-calculated-success">
  <img alt="Licence" src="https://img.shields.io/badge/licence-MIT-blue">
</p>

---

## What it is for

A car can have a Bluetooth tag that reports its position late. The phone of the driver knows the position sooner, but only while the phone is in the car. This integration makes one tracker for the car from both. It also tells if the car moves or is stopped, and for how long.

It is not only for cars. You choose the type: car, motorcycle, bicycle, boat, person, pet, bag or something else.

- [How the position is chosen](#how-the-position-is-chosen)
- [Moving or stopped](#moving-or-stopped)
- [Install](#install)
- [Configuration](#configuration)
- [Entities](#entities)
- [Automation examples](#automation-examples)
- [Known limits](#known-limits)
- [Development](#development)

## How the position is chosen

You give it a list of items. Each item is a device tracker with an optional condition.

1. An item is eligible when it has no condition, or when its condition is true. Its tracker must also have a state other than `unknown` or `unavailable`.
2. Among the eligible items, the tracker that reported last is followed. If two reported at the same time, the item that is higher in the list is followed.
3. A report is a new state, position or accuracy. A tracker that writes the same position again does not count as a new report. This is also true when it was unavailable in between, or when Home Assistant restarts.
4. A less accurate position does not replace a more accurate one that is within its range. For example, the position is known to 5 m, and a new one says "within 80 m of here". When the known position is inside those 80 m, it stays. **Last update** and **Updated by** stay too.
5. When the condition of the followed tracker ends, such as a phone that disconnects from the car, its last position stays until an eligible tracker reports a newer one. So a parked car does not jump back to an older position. This needs a tracker with coordinates.

If the followed tracker has no coordinates, for example a router tracker, its zone is used. A place name that is not one of your zones becomes `not_home`.

## Moving or stopped

The positions of the eligible trackers show if the thing moves. A phone with a condition only counts while its condition is true.

### From positions

Tags report late, scatter around the real place, and sometimes report a place that is far away. The positions are filtered for that. "Far" means farther from the place where it stopped than the range of the [type](#types).

| What the positions show | Result |
|---|---|
| Positions within the range | Stopped. This is only scatter |
| One far position, and then one back at the old place | Stopped. The far position was wrong |
| Two far positions in a row, more than half the range apart | Moving |
| Moving, and then the last true condition ends, such as a phone that disconnects from the car | Stopped after a fifth of the time without a sign of moving, 3 minutes for a car. Two later positions on its way undo this |
| Two positions at the same new place, with enough time between them | Stopped at the new place |
| Moving, and then no new position for a long time | Stopped where it was last seen |

### At home

At home it is never moving. When the last position is in your home zone, or can be with its accuracy, **Moving** is `off` and the confidence is 0%, also when a [moving rule](#moving-rules) is true.

- When it comes home, it is stopped since the first position there. One position is enough.
- When it leaves, **Moving** goes `on` after the first position outside the home zone if a moving rule is true, and after two far positions if not. With a rule, the time counts from when the rule became true, but not from before the last position at home.

### Positions that are not used

These positions are not used:

- A position of a tracker from before its condition became true. The phone was not in the car yet. This does not work for a condition on an attribute.
- The very same coordinates with a new time. Some tags repeat their last position while they drive.
- A position that is older than the newest one. If the tracker has the attribute `location_time`, that is the time of the position. Otherwise it is the time of the update.
- A position with an accuracy worse than 200 m, or worse than the range of the type when that is smaller.

The place where it stopped is the middle of the last 7 positions there, so that scatter does not move it.

### Now, and since when

**Moving** is about now: the best answer with what is known at this moment. The sensors with since when and for how long are corrected backwards when later positions show more:

- When it left, the time is estimated from the distance and the usual speed of the type. It is never before the last time it was seen at the old place.
- When it stopped, it is the last sign of moving. From positions, that is the first position at the new place. So the time in which nobody knew if it still moved counts as stopped.

After a short trip with few positions, it can go from stopped at the old place to stopped at the new place, without being `on` in between.

### Moving confidence

Between moving and stopped there is a gray area in which nobody knows. **Moving confidence** shows how sure it is that it moves, and **Moving** follows it. The edges depend on the [type](#types). For a car:

| Confidence | Moving | The time counts from |
|---|---|---|
| Above 60% | `on` | When the gray area before it began: when it left |
| Between 40% and 60% | Stays what it was | |
| 40% or lower | `off` | When the gray area before it began: the last sign of moving |

So the same doubt means stopped before a trip, and moving during one. You can move both edges, see [Thresholds](#thresholds).

| Confidence | What is known |
|---|---|
| 100% | A [moving rule](#moving-rules) is true now |
| 70%, 80%, 90% | Two, three, or four and more far positions in a row, the last one a short time ago |
| 60% and falling | No new sign of moving. It is 40% after the time of the type, and keeps falling |
| 50% | One far position came in. It left, or the position is wrong. Without a second one, this falls too |
| 20% | It is taken as stopped, only because there was no sign of moving for long |
| 10% | It just stopped |
| 0% | It is stopped, with at least 3 positions at the same place |

A far position counts as new for a third of the time of the type, 5 minutes for a car. These are levels for the evidence, not measured chances. On real trips of a car, edges of 40% and 60% found every trip without splitting one in two.

### Types

| Type | Range of one place | Stopped after | Confidence falls to 40% after | Usual speed | Gray area |
|---|---|---|---|---|---|
| Car, motorcycle, something else | 200 m | 2 min | 15 min | 30 km/h | 40–60% |
| Bicycle | 150 m | 3 min | 15 min | 15 km/h | 40–60% |
| Boat | 300 m | 10 min | 30 min | 10 km/h | 30–70% |
| Person | 100 m | 5 min | 15 min | 5 km/h | 50–60% |
| Pet | 150 m | 5 min | 15 min | 4 km/h | 40–70% |
| Bag | 250 m | 5 min | 15 min | 15 km/h | 30–60% |

The [gray area](#moving-confidence) differs because the types differ:

- A boat drifts at its anchor and is slow. It needs three far positions to count as moving, and more time to count as stopped.
- The phone of a person reports often, so it counts as stopped sooner.
- A pet wanders around its home. It needs three far positions to count as moving.
- A bag often has only a tag, with long gaps between positions. It takes longer to count as stopped, so that one trip does not become two.

The numbers of the car come from real trips with a Bluetooth tag. The others are estimates. The type also sets the icon of the device tracker, except for something else.

### Thresholds

The numbers in the table are where each type starts. To move them up or down for one device, choose **Configure**, **Change the thresholds**.

| Threshold | From | To | Higher | Lower |
|---|---|---|---|---|
| Range of one place | 50 m | 1000 m | Fewer false trips | Short trips are seen |
| Stopped after | 1 min | 30 min | Short stops do not count | A stop is known sooner |
| Confidence falls to 40% after | 5 min | 120 min | Long gaps between positions do not end a trip | A trip that went silent ends sooner |
| Usual speed | 1 km/h | 130 km/h | It left later | It left earlier |

The two edges of the gray area are in the same dialog, both on the scale from 0% (stopped) to 100% (moving). A bar shows the saved range:

```text
Stopped 0% ████████░░░░████████ 100% Moving
```

- **Stopped from 0% up to**: lower means that it takes longer without a sign of moving until it counts as stopped. Higher means sooner, but one trip can become two.
- **Moving from here up to 100%**: higher means that more far positions in a row are needed, so short trips are missed.

| Moving from | What is needed |
|---|---|
| Below 50% | One far position. Wrong positions then look like trips |
| 50% to 65% | Two |
| 70% to 75% | Three |
| 80% to 85% | Four |
| 90% or higher | A moving rule |

A device keeps the thresholds you changed until you change its type. Another type starts with its own numbers.

### Moving rules

Positions often come minutes late. An item can have a moving rule, to know it at once. For a car, use the phone that is connected to the car as the condition, and the activity of the phone as the moving rule:

| Condition | Moving when |
|---|---|
| `binary_sensor.anna_phone_connected_to_car` is `on` | `sensor.anna_phone_detected_activity` is `in_vehicle` |

- It moves from the moment both are true until the condition ends. A wait at a traffic light does not count as stopped.
- When it ends, it is stopped since the last sign of moving: the last moment the moving rule was true, or the first position at the place where it is, whichever is later.
- When the condition stays true but there is no sign of moving, the confidence falls. At 40% it is stopped too, after the time in the column "Confidence falls to 40% after". That also counts from the last sign.
- With rules on more items, it moves until the last one ends.
- Without a condition, the moving rule alone decides.
- If the phone has no activity sensor, use the entity of the condition for the moving rule too. It then moves for as long as the phone is connected.
- An entity that is `unknown` or `unavailable` does not end the movement, but it is no sign of moving either.
- While no rule says that it moves, the positions decide.

The activity is the sensor **Detected activity** of the Home Assistant app for Android. Turn it on in the app, under **Settings**, **Companion app**, **Manage sensors**.

## Install

Redundant Device Tracker is a HACS custom repository.

1. In HACS, open the menu at the top right and choose **Custom repositories**.
2. Add `https://github.com/calielc/redundant-device-tracker` with the type **Integration**.
3. Search for **Redundant Device Tracker** in HACS, download it and restart Home Assistant.
4. Go to **Settings**, **Devices & services**, **Add integration** and choose **Redundant Device Tracker**.

To install by hand, copy the folder `custom_components/redundant_device_tracker` into the `custom_components` folder of your configuration and restart Home Assistant.

## Configuration

To add a device:

| Field | Meaning |
|---|---|
| Name | The name of the device |
| Type | What it is. See [Types](#types) |
| First tracker | The device tracker of the first item. It has no condition |
| Picture | Optional. Upload an image |
| Or a path or web address | Optional. A path such as `/local/car.png`, for a file in the `www` folder of your configuration, or a web address |

Then choose **Configure** on the entry to:

- add an item
- change or remove an item
- change the type
- change the [thresholds](#thresholds)
- change the picture

An entry from a version without types is something else, until you change its type.

Each item has these fields:

| Field | Meaning |
|---|---|
| Device tracker | The tracker of this item |
| Only when this entity | The entity of the condition. Leave it empty for an item that is always eligible |
| Attribute | An attribute of that entity. Leave it empty to use its state |
| Is equal to | The value that makes the condition true |
| Moving when this entity | Optional. The entity of the moving rule |
| Is equal to | The state of that entity that means moving |

Upper and lower case are the same in both values.

Example for a car with a tag and two phones. Only Anna's phone has an activity sensor:

| Device tracker | Condition | Moving when |
|---|---|---|
| `device_tracker.car_tag` | none | none |
| `device_tracker.anna_phone` | `binary_sensor.anna_phone_connected_to_car` is `on` | `sensor.anna_phone_detected_activity` is `in_vehicle` |
| `device_tracker.ben_phone` | `binary_sensor.ben_phone_connected_to_car` is `on` | `binary_sensor.ben_phone_connected_to_car` is `on` |

## Entities

Each entry is one device with nine entities.

| Entity | Shows |
|---|---|
| Device tracker | The position of the followed tracker |
| Last update | When the followed tracker last reported |
| Updated by | The entity ID of the followed tracker |
| Moving | `on` while it moves, `off` while it is stopped, `unknown` before the first position |
| Moving since | When it started to move. `unknown` while it is stopped |
| Moving duration | For how many minutes it has been moving. `unknown` while it is stopped |
| Stopped since | When it stopped. `unknown` while it moves |
| Stopped duration | For how many minutes it has been stopped. `unknown` while it moves |
| Moving confidence | How sure it is that it moves, from 0% (surely stopped) to 100% (surely moving) |

All of them keep their values when Home Assistant restarts.

The map shows the picture you set. Without one, the device tracker uses the picture of the first tracker in the list that has one.

Attributes of the device tracker:

| Attribute | Shows |
|---|---|
| `active_source` | The entity ID of the followed tracker |
| `reason` | Why it is followed |
| `sources` | All the trackers and condition entities that are watched |

Attributes of **Moving**:

| Attribute | Shows |
|---|---|
| `since` | Since when it moves or is stopped. Unlike `last_changed`, it is corrected backwards and survives a restart |
| `reason` | What says that it moves: `rule` or `position`. Empty while it is stopped |

## Automation examples

Send a message when the car parks:

```yaml
triggers:
  - trigger: state
    entity_id: binary_sensor.my_car_moving
    from: "on"
    to: "off"
actions:
  - action: notify.mobile_app_anna_phone
    data:
      message: The car is parked. Start a parking session?
```

Send a message when the car has been stopped for a week:

```yaml
triggers:
  - trigger: numeric_state
    entity_id: sensor.my_car_stopped_duration
    above: 10080
actions:
  - action: notify.mobile_app_anna_phone
    data:
      message: The car has not moved for a week.
```

For a message that must come at once, give the items a moving rule. With positions alone, it can come many minutes late, or not at all after a short trip.

## Known limits

- A trip that stays within the range of one place is not seen from positions. For a car that is 200 m, unless you change the threshold.
- Two wrong far positions in a row look like a trip.
- The history in Home Assistant keeps the moment when a change became known. Only the sensors with since when and for how long, and the attribute `since`, are corrected.
- When a condition ends, the last position stays until an eligible tracker reports a newer one. That report can be of a position that was measured earlier, because some trackers report late.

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
