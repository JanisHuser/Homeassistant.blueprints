# Smart floor heating

A Home Assistant integration for floor heating. It learns how each room heats up and cools down, and plans the valves hours ahead.

Normal thermostats and setpoint automations work badly with floor heating. The screed takes hours to respond, so they react too late, overshoot, and switch back and forth. This controller instead:

- **learns a model of each room** from its own data: how long the heat stays, how long the floor lags behind the valve, how much the sun and other sources (people, cooking) add.
- **plans 24 h ahead** every valve cycle, using the schedule and the weather forecast. Pre-heating before comfort time and stopping early before setback come out of the plan by themselves, because the model knows how slow the floor is.
- **uses the room sensor, not the valve's.** Valve heads on a manifold measure the warm manifold. Here they are only opened and closed.
- **ignores short airing.** The valve closes only after a window has been open longer than the window delay. Learning pauses while a window is open and for an hour after.
- **lowers the target when nobody is home**, after the away delay.
- **keeps the floor warm.** With a minimum floor temperature set, the floor never cools below it, also at night, while away, or on a sunny day when the room needs no heat.
- **is easy on batteries.** Each valve opens at most once per cycle (60 min by default), and only for whole stretches of at least 10 minutes.

## How it works

Every minute it reads the room sensors, outdoor temperature, sun and windows. Every 30 minutes the averages go into the learner. At the start of each valve cycle it plans the next 24 h and opens the valve for the planned share of the cycle.

The room is modelled as two heat stores, the screed and the room:

```
room[k+1] = room[k] + a·(outdoor − room) + b·floor_duty + e·(floor_room − room) + c·sun + d
```

`floor_duty` and `floor_room` are the valve opening and the room temperature, smoothed by the screed's time constant. `a`..`e` are learned with recursive least squares, which forgets slowly over about 10 days. The screed time constant is picked from 0.5–8 h by which candidate predicts best 6 h ahead. Until about two days of data are in, the model blends from a typical-room guess. After every update the estimates are kept physical: heat loss, heating and sun can't go negative.

The planner tries valve levels of 0, 25, 50, 75 and 100 % per cycle. It picks the plan with the lowest cost: being cold during comfort time costs the most, being cold during setback costs less, being more than 0.2 K too warm during comfort time or more than 0.3 K above eco outside it costs something, and energy costs a little ("Comfort vs. savings" sets the last two).

### Minimum floor temperature

The model already knows the screed temperature: `screed = floor_room + (b / e) · floor_duty`, i.e. the smoothed room temperature plus how much warmer the water keeps the screed. With `number.<room>_minimum_floor_temperature` above 0, the planner predicts that floor temperature for every step and treats being below the minimum as worse than a cold room in comfort time, at any time of day and for any target. It plans 0.3 K above the minimum so model error and the gaps between valve cycles don't take the real floor below it. A floor sensor, if set, corrects the estimate: the difference between measured and estimated floor now (at most ±5 K) is added to the whole prediction.

The room gets warmer than its target when the floor minimum needs it; that is the point. Valves still close while a window is open past the window delay, and when the thermostat is off.

In the test room, a 23 °C minimum keeps the floor at 23.5 °C or above over the last week, without a floor sensor; without the minimum it falls to 21.8 °C.

The model and planner are in [`model.py`](smart_floor_heating/model.py) and have no Home Assistant code. [`tests/test_model.py`](tests/test_model.py) runs them for three weeks against a simulated two-node room with sensor noise. On that room it learns the cool-down time constant within 5 % and stays within 0.25 K of comfort.

## Install

1. Copy [`smart_floor_heating`](smart_floor_heating) into your Home Assistant config as `custom_components/smart_floor_heating`, for example with the Samba share, SSH or the File editor add-on.
2. Restart Home Assistant.
3. Go to **Settings → Devices & services → Add integration → Smart floor heating**. Add one entry per room. First pick the room's Home Assistant areas; the next page comes filled in with the valves, temperature sensors and windows found there.

### Rooms that share their air

An open kitchen and living room are one room for the heating, even if they are two areas. Make them one entry with both areas. As two entries, the room whose circuit gives more heat (or whose valve doesn't close fully) keeps the shared air warm, the other room's plan sees no need to heat, and its valve stays shut: that half of the floor goes cold. As one entry there is one plan, and all valves open together.

To join two existing rooms, delete them and add one room with both areas (it learns again over the first days). A valve can belong to only one room; the setup refuses a valve another room already drives.

### Settings per room

| Setting | What to pick |
|---|---|
| Areas | The room's Home Assistant areas, several for rooms that share their air. Their valves (`climate`, `valve`), temperature sensors (a name with "floor" or "Boden" goes under floor sensors; a valve head's own sensor is left out) and window, door and opening sensors are suggested. Entities of an area added later in ⚙ Configure are added to the lists; removing an area removes nothing. |
| Valves | The thermostats, valve heads or valves of that room's heating circuit (`climate` or `valve` entities, e.g. the DIY Matter valve head). |
| Room temperature sensors and thermostats | Temperature sensors and room thermostats (`climate` entities, their current temperature) in the room itself. With several, their average is used. Don't add valve heads on the manifold: they measure the manifold, not the room. |
| Floor temperature sensors | Optional. A sensor in or on the floor, e.g. a thermostat's floor probe. Only used for the minimum floor temperature; without one the floor is estimated from the model. |
| Weather | Your weather entity, for the outdoor and sun forecast. |
| Outdoor temperature sensor | Optional, used instead of the weather's current temperature. |
| Schedule | Optional `schedule` helper: on = comfort, off = eco. Without one the room stays at comfort. Can be changed later with the room's "Comfort schedule" select. |
| Windows and doors | Binary sensors. |
| Window delay | How long a window must be open before the valve closes (default 30 min). |
| Presence | People, trackers, `input_boolean`s. Away when none of them is home. |
| Away delay | How long nobody must be home before the away temperature applies (default 60 min). |
| Comfort / eco / away temperature | Start values. Change them later with the room's number entities. |
| Comfort vs. savings | How much energy counts against comfort, and how hard it pushes the room down to eco outside comfort time. A screed holds heat for a long time, so "Comfort first" barely lets it cool at night; "Save energy" lets it cool most, at the risk of slightly cool evenings. |
| Valve cycle | 30, 60, 90 or 120 min. Longer saves battery, shorter reacts faster. |
| Valve setpoint to open / close | What the valve is set to. Default: the valve's own max and min. |

### Homematic IP valve heads (eTRV-C on the manifold)

- The controller sets the heating group to manual mode (`heat`). That also stops the Homematic heating profile, which would otherwise change the setpoint back.
- To open, it sets the group's **maximum** temperature. The eTRV-C measures the manifold, which is often 23–25 °C, so a maximum of 25 °C may not open it fully. Set the group's maximum to 30 °C in the Homematic IP app, or set "Valve setpoint to open" higher.

### Changing settings later

- **Comfort vs. savings, valve cycle, window delay, away delay**: the room's select and number entities (e.g. on a dashboard). They apply right away.
- **Temperature inputs, windows, presence entities**: the `smart-floor-heating-sensors-card` (below), or the actions `smart_floor_heating.set_room_sensors` / `set_room_windows` / `set_room_presence` (target: the room's climate entity). Live, no reload.
- **Areas, valves, weather, valve setpoints**: Settings → Devices & services → Smart floor heating → the room's ⚙ (Configure).

## Time control

Everything here is a `select`, `text` or `time` entity of the room, so it can sit on a dashboard and be changed without opening the settings. What applies, from strongest to weakest:

1. **Preset** on the thermostat: comfort, eco or away hold until you set it back to `schedule`.
2. **Long away**: a calendar event set to away that lasts at least "Long away after" hours (default 24 h, e.g. holidays), or nobody home for that long. Uses the long-away temperature (default 17 °C).
3. **Away**: nobody home (Presence = "Away when nobody is home"), or a calendar event / out-of-office time set to away.
4. **Eco** from a calendar event or out-of-office time set to eco.
5. **Comfort schedule**: on = comfort, off = eco. No schedule = comfort.

| Entity | Meaning |
|---|---|
| Comfort schedule | Which `schedule` helper gives the comfort times, or none. Edit its times under Settings → Helpers. |
| Presence | Away when nobody is home, or ignore presence. |
| Calendar and presence | *Either one*: a calendar event or nobody home each lower the target. *Only when both say away*: calendar events and out-of-office times count only while nobody is home (ahead of time they are assumed right, so the planner can still pre-heat for your return). |
| Out of office Monday … Sunday / from / back home at / means | A fixed weekly time away: a switch per weekday, leave and return time, eco or away. |
| Follow calendars | Whether this room uses the shared calendar rules. |
| Own temperatures | Off: the room uses the default temperatures of **Alle Räume**. On: its own comfort, eco, away, long away and long-away-after values. |
| Own out of office | Off: the room uses the out-of-office days and times of **Alle Räume**. On: its own. |
| Long away after / Long away temperature | When an away period counts as long, and the temperature for it. |

Default temperatures and the calendar rules are set once for the whole house, on the **Alle Räume** entry the integration creates by itself (comfort, eco, away, long away, long away after; out-of-office days, times and eco/away; plus per calendar):

| Entity | Meaning |
|---|---|
| *Calendar*: during events | One per calendar in Home Assistant: ignore it, eco or away during its events. |
| *Calendar*: event name 1–8 | A filter per field; fields are OR'd. Inside a field: `,` = OR, `&` = AND, `!` = NOT; words match whole, any case. E.g. `FD, S1` or `SD & !Homeoffice`. Emptying a field moves the ones after it up. All empty: every event of that calendar. |
| *Calendar*: event 1–8 means | Calendar setting, eco, away, or **at home**. At home beats every away/eco from calendars and out-of-office times at that time (e.g. `Homeoffice` → at home, even while an `SD` shift says away); the schedule then decides. Nobody home (presence) still counts. |
| *Calendar*: event 1–8 from / until | When that event name counts, e.g. FD 06:00–15:00 even if the calendar entry is all-day. Both 00:00: the event's own times. Until before from runs past midnight (night shift). For events over several days, the window applies on each day. Long away still looks at the whole event. |

Calendar events and out-of-office times are known ahead of time, so the planner lets the room cool before you leave and heats it so it is warm when you are back. A new calendar shows up after reloading the Alle Räume entry.

## Entities per room

| Entity | Meaning |
|---|---|
| `climate.<room>` | The room's thermostat. Current temperature from the room sensors. It has no settable target, on purpose: the target comes from the schedule, calendars and presence. Presets: `schedule` (follow schedule and presence), `comfort`, `eco`, `away`. Off closes the valves. |
| `sensor.<room>_target_temperature` | The target right now, with which one it is (comfort, eco, away, long away) and the calendar event, if any. |
| `number.<room>_comfort/eco/away/long_away_temperature` | The targets. |
| `number.<room>_minimum_floor_temperature` | The floor never cools below this, whatever the target. 0 = off (default). Tiles feel warm from about 22–24 °C, wood from about 21 °C. |
| `sensor.<room>_floor_temperature` | Floor temperature now: the floor sensor, or the model's estimate (attribute `source`). The plan's `forecast` has the predicted `floor` per hour. |
| `sensor.<room>_heat_retention` | Hours until the room loses 1 K if the heating stops now, with the forecast weather. The "how long the heat stays" number. |
| `sensor.<room>_cool_down_time_constant` | Hours for room and screed to lose 63 % of their heat above outdoor. Bigger = better insulated / more mass. |
| `sensor.<room>_floor_lag` | How long the screed takes to pass heat on (learned). |
| `sensor.<room>_valve_duty` | Share of the current cycle the valve is open. |
| `sensor.<room>_temperature_in_3_h` | Predicted room temperature. The `forecast` attribute has the hourly plan for 24 h (temperature, target and valve %). |
| `sensor.<room>_next_heating` | When the valve opens next. |
| `sensor.<room>_model_error_6_h_ahead` | How well the model predicts the room 6 h ahead, in K. Attributes: learning status, samples, and all learned values. Below about 0.2 K the model is good. |

## Plan chart

The integration brings its own dashboard card, loaded automatically:

```yaml
type: custom:smart-floor-heating-plan-card
entity: sensor.wohnzimmer_temperature_in_3_h          # the plan
actual_entity: sensor.wohnzimmer_temperatursensor_wohnzimmer_temperatur  # optional
target_entity: sensor.wohnzimmer_target_temperature    # optional
past_hours: 24                                         # optional, 0 = plan only
title: Temperature & plan                              # optional
```

Left of "now" it draws the measured room temperature and the target of the last `past_hours`; right of it the predicted temperature (dashed), the planned target and the planned valve opening for the next 24 h.

## Out-of-office day picker

Also loaded automatically: a dropdown with a checkbox per weekday for a room's out-of-office day switches.

```yaml
type: custom:smart-floor-heating-days-card
title: Out of office days   # optional
entities:                    # Monday … Sunday, in this order
  - switch.wohnzimmer_out_of_office_monday
  - switch.wohnzimmer_out_of_office_tuesday
  - switch.wohnzimmer_out_of_office_wednesday
  - switch.wohnzimmer_out_of_office_thursday
  - switch.wohnzimmer_out_of_office_friday
  - switch.wohnzimmer_out_of_office_saturday
  - switch.wohnzimmer_out_of_office_sunday
```

## Room entities card

Lists one of a room's entity lists with live readings; remove one, or add one from a dropdown.

```yaml
type: custom:smart-floor-heating-sensors-card
entity: climate.wohnzimmer
kind: sensors     # sensors (temperature inputs, with average) | windows (open/closed) | presence (home/away)
```

## The first days

The first two days run on a typical-room guess, blended towards what it learns. After about 96 usable half-hour steps (two days without open windows or sensor gaps) it runs on its own model. Fast-changing weather and a schedule with real setbacks help it learn faster than a steady room does.

If the learned model can't be right, the room raises a repair issue (**Settings → Repairs**) and plans with the typical-room guess until it is fixed, so it keeps heating. "Can't be right" means: the room would keep its heat for 150 h or more with the heating off, or full heating would warm it by 0.05 K/h or less. Wrong data causes this, for example a valve that ran the wrong way. **Fix** in the repair resets what that room learned; it then learns again over two days.

## Tests

```bash
python -m pytest homeassistant.custom_components/tests
```
