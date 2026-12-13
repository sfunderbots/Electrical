# Page 6: Sensors

The inputs the supervisor reads. Each keeps its last answer until a threshold says otherwise, so each is a small
state machine. All of this already works in `rp2040firmware/hardware/sensors.py` and app.py: draw this page last.

**Run order each pass:** Battery, Heartbeat, Shell (every 10 ms) → the supervisor's Ready line.

## State machine: Battery

| Done | Box | `battery_ok` | On entry |
|---|---|---|---|
| [ ] | Battery Low (start) | 0 | — |
| [ ] | Battery OK | 1 | — |

| Done | From | Label | To |
|---|---|---|---|
| [ ] | Battery Low | `14.7 V < battery <= 17.0 V` for 3 readings in a row | Battery OK |
| [ ] | Battery OK | `battery <= 14.3 V \|\| battery > 17.0 V` for 3 readings in a row | Battery Low |

- 14.7 / 14.3 V is the hysteresis (`BATT_ON_MIN_V`, `BATT_OFF_MIN_V`), so charging sagging the pack does not make it
  chatter. 17.0 V = `BATT_MAX_V`. 3 = `BATT_DEBOUNCE_SAMPLES`.

## State machine: Heartbeat

| Done | Box | `heartbeat_ok` | On entry |
|---|---|---|---|
| [ ] | Waiting for Pi (start) | 0 | — |
| [ ] | Heartbeat OK | 1 | event `EV_SHELL_READING`, so a (re)started Pi learns whether the shell monitor is on |
| [ ] | Heartbeat Lost | 0 | event `EV_HEARTBEAT_LOST` |

| Done | From | Label | To |
|---|---|---|---|
| [ ] | Waiting for Pi | `time since last good frame < 5 s` | Heartbeat OK |
| [ ] | Heartbeat OK | `time since last good frame >= 5 s` | Heartbeat Lost |
| [ ] | Heartbeat Lost | `time since last good frame < 5 s` | Heartbeat OK |

- 5 s = `HEARTBEAT_TIMEOUT_MS`. Any recognised frame restarts the timer (the supervisor's CAN Receive; not invalid or unhandled ones).
- Waiting for Pi and Heartbeat Lost differ only in the event: no `EV_HEARTBEAT_LOST` at boot.
- STATUS `FL_HEARTBEAT_OK` = `heartbeat_ok` (page 1). `HEARTBEAT_LATE_MS` (the old 1 s early warning) is removed.

## Flowchart: Shell filter (every `SHELL_SAMPLE_MS`, 10 ms, before the Shell machine)

- [ ] Read the reed voltage → running average (`SHELL_FILTER_MS`, 500 ms), so a kick shaking the reed is ignored.
- [ ] Average `>= 0.3 V` (`SHELL_ZERO_MAX_V`) → restart the "at zero" timer.
- [ ] Count reed flips (reported only, never acted on).

## State machine: Shell (every 10 ms, after the filter)

| Done | Box | `shell_fault` | On entry |
|---|---|---|---|
| [ ] | Not Read Yet (start) | `shell_monitor_on` | — |
| [ ] | Shell On | 0 | event `EV_SHELL_READING` (reading, mV, `shell_monitor_on`) |
| [ ] | Shell Off | `shell_monitor_on` | event `EV_SHELL_READING` |
| [ ] | Reed Disconnected | `shell_monitor_on` | event `EV_SHELL_READING` |

`shell_monitor_on` = the Pi has the shell monitor on (set by CAN Receive from `CMD_SHELL_MONITOR`). So
`shell_fault = 1` when the shell is not on **and** the monitor is on. The Pi's "off" lasts until the board
reboots; a lost heartbeat does not undo it.

| Done | # | ANY STATE (except …) | Label | To |
|---|---|---|---|---|
| [ ] | 1 | except Reed Disconnected | `average > 2.5 V` (`SHELL_DISCONNECTED_MIN_V`) | Reed Disconnected |
| [ ] | 2 | except Shell Off | `1.2 V < average <= 2.5 V` (`SHELL_ON_MAX_V`) | Shell Off |
| [ ] | 3 | except Shell On | `at zero for >= 3 s` (`SHELL_ON_WAIT_MS`) | Shell On |

## Flowchart: Shell monitor report (every 10 ms, after the Shell machine)

- [ ] ◇ **`shell_monitor_on` changed since the last check?** (the Pi turned the monitor on or off)
  - [ ] **Yes** → ▱ Send `EV_SHELL_READING` (reading, mV, `shell_monitor_on`) → ▭ remember the value
  - [ ] **No** → nothing. A repeated `CMD_SHELL_MONITOR` with the same value sends nothing back.

- Between 0.3 V and 1.2 V nothing fires: the machine keeps its last answer.

## Flowchart: Break-beam (beam interrupt, plus once per loop pass)

- [ ] Start the beam interrupt at boot. Never stopped: it can only assign a kick while `armed == 1`, and stopping it
  would freeze `beam_on` (LED and `FL_BALL_IN_BEAM` wrong while not ready). Replaces the old chart's Start BKBM
  interrupt (decided 2026-12-12).
- [ ] Beam changed → `beam_on` → LED on / off. The supervisor reports it in STATUS (`FL_BALL_IN_BEAM`). No event
  (decision 4).
- [ ] The same interrupt runs the Assign Kick flowcharts on the Kick and Damp pages.
- [ ] Once per loop pass as well: a ball already in the beam when a kick is armed makes no interrupt.
