# Page 6: Sensors

The inputs the supervisor reads. Each keeps its last answer until a threshold says otherwise, so each is a small
state machine. All of this already works in `rp2040firmware/hardware/sensors.py` and app.py: draw this page last.

**Run order each pass:** Battery, Heartbeat, Shell filter → Shell (every 10 ms) → Shell monitor report → the
supervisor's Ready line (`ready = battery_ok && heartbeat_ok && !shell_fault && !charger_disabled`).

**How to read this page (same rules as pages 2–5):** every state lists its output, held for as long as the machine is
in that state; arrows are checked in the numbered order, the ANY STATE boxes first. The events marked ⚠ are sent
once on entry today: see **Open** at the bottom.

## State machine: Battery

```
( start ) ──▶ Battery Low ── 14.4 V < battery <= 17.0 V for 3 readings in a row ──▶ Battery OK
              battery_ok = 0                                                        battery_ok = 1
                   ▲                                                                     │
                   └──────── battery <= 14.0 V || battery > 17.0 V for 3 readings ──────┘
```

| Done | State | `battery_ok` | Lasts |
|---|---|---|---|
| [ ] | Battery Low (start) | 0 | until 3 good readings |
| [ ] | Battery OK | 1 | until 3 bad readings |

| Done | From | Label | To |
|---|---|---|---|
| [ ] | Battery Low | `14.4 V < battery <= 17.0 V` for 3 readings in a row | Battery OK |
| [ ] | Battery OK | `battery <= 14.0 V \|\| battery > 17.0 V` for 3 readings in a row | Battery Low |

- 14.4 / 14.0 V (3.6 / 3.5 V per cell, lowered from 14.7 / 14.3 V on 2026-12-13) is the hysteresis
  (`BATT_ON_MIN_V`, `BATT_OFF_MIN_V`), so charging sagging the pack does not make it
  chatter. 17.0 V = `BATT_MAX_V`. 3 = `BATT_DEBOUNCE_SAMPLES`.

## State machine: Heartbeat

```
( start ) ──▶ Waiting for Pi ── time since last good frame < 5 s ──▶ Heartbeat OK
              heartbeat_ok = 0                                       heartbeat_ok = 1, ⚠ EV_SHELL_READING
                                                                       │        ▲
                                          time since last good frame >= 5 s     time since last good frame < 5 s
                                                                       ▼        │
                                                                     Heartbeat Lost
                                                                     heartbeat_ok = 0, ⚠ EV_HEARTBEAT_LOST
```

| Done | State | `heartbeat_ok` | event | Lasts |
|---|---|---|---|---|
| [ ] | Waiting for Pi (start) | 0 | none | until the first good frame |
| [ ] | Heartbeat OK | 1 | ⚠ `EV_SHELL_READING`, so a (re)started Pi learns whether the shell monitor is on | until 5 s with no frame |
| [ ] | Heartbeat Lost | 0 | ⚠ `EV_HEARTBEAT_LOST` | until a good frame |

| Done | From | Label | To |
|---|---|---|---|
| [ ] | Waiting for Pi | `time since last good frame < 5 s` | Heartbeat OK |
| [ ] | Heartbeat OK | `time since last good frame >= 5 s` | Heartbeat Lost |
| [ ] | Heartbeat Lost | `time since last good frame < 5 s` | Heartbeat OK |

- 5 s = `HEARTBEAT_TIMEOUT_MS`. Any recognised frame restarts the timer (the supervisor's CAN Receive; not invalid
  or unhandled ones).
- Waiting for Pi and Heartbeat Lost differ only in the event: no `EV_HEARTBEAT_LOST` at boot.
- STATUS `FL_HEARTBEAT_OK` = `heartbeat_ok` (page 1).

## Flowchart: Shell filter (every `SHELL_SAMPLE_MS`, 10 ms, before the Shell machine)

```
( Start ) ──▶ ▱ read the reed voltage ▱ ──▶ ▭ running average over 500 ms ▭ ──▶ ◇ average >= 0.3 V? ◇
                                                                                  │ Yes            │ No
                                                                                  ▼                │
                                                                    ▭ restart the "at zero" timer ▭ │
                                                                                  │                │
                                                                                  ▼                ▼
                                                                       ▭ count reed flips (reported only) ▭ ──▶ ( End )
```

- [ ] Read the reed voltage → running average (`SHELL_FILTER_MS`, 500 ms), so a kick shaking the reed is ignored.
- [ ] Average `>= 0.3 V` (`SHELL_ZERO_MAX_V`) → restart the "at zero" timer.
- [ ] Count reed flips (reported only, never acted on).

## State machine: Shell (every 10 ms, after the filter)

```
ANY STATE 1 (except Reed Disconnected) ── average > 2.5 V ─────────▶ Reed Disconnected
ANY STATE 2 (except Shell Off) ────────── 1.2 V < average <= 2.5 V ─▶ Shell Off
ANY STATE 3 (except Shell On) ─────────── at zero for >= 3 s ──────▶ Shell On

( start ) ──▶ Not Read Yet        (left only by an ANY STATE arrow)
```

| Done | State | `shell_fault` | event | Lasts |
|---|---|---|---|---|
| [ ] | Not Read Yet (start) | `shell_monitor_on` | none | until the first answer |
| [ ] | Shell On | 0 | ⚠ `EV_SHELL_READING` (reading, mV, `shell_monitor_on`) | until another ANY STATE arrow |
| [ ] | Shell Off | `shell_monitor_on` | ⚠ `EV_SHELL_READING` | until another ANY STATE arrow |
| [ ] | Reed Disconnected | `shell_monitor_on` | ⚠ `EV_SHELL_READING` | until another ANY STATE arrow |

`shell_monitor_on` = the Pi has the shell monitor on (set by CAN Receive from `CMD_SHELL_MONITOR`). So
`shell_fault = 1` when the shell is not on **and** the monitor is on. The Pi's "off" lasts until the board
reboots; a lost heartbeat does not undo it.

| Done | # | ANY STATE (except …) | Label | To |
|---|---|---|---|---|
| [ ] | 1 | except Reed Disconnected | `average > 2.5 V` (`SHELL_DISCONNECTED_MIN_V`) | Reed Disconnected |
| [ ] | 2 | except Shell Off | `1.2 V < average <= 2.5 V` (`SHELL_ON_MAX_V`) | Shell Off |
| [ ] | 3 | except Shell On | `at zero for >= 3 s` (`SHELL_ON_WAIT_MS`) | Shell On |

- Between 0.3 V and 1.2 V nothing fires: the machine keeps its last answer.

## Flowchart: Shell monitor report (every 10 ms, after the Shell machine)

```
( Start ) ──▶ ◇ shell_monitor_on changed since the last check? ◇ ── Yes ──▶ ▱ send EV_SHELL_READING ▱ ──▶ ▭ remember the value ▭ ──▶ ( End )
                                   │ No
                                   ▼
                                ( End )   (a repeated CMD_SHELL_MONITOR with the same value sends nothing)
```

- [ ] ◇ **`shell_monitor_on` changed since the last check?** (the Pi turned the monitor on or off)
  - [ ] **Yes** → ▱ Send `EV_SHELL_READING` (reading, mV, `shell_monitor_on`) → ▭ remember the value
  - [ ] **No** → nothing.

## Flowchart: Break-beam (beam interrupt, plus once per loop pass)

```
( Boot ) ──▶ ▭ start the beam interrupt (never stopped) ▭

( Beam interrupt, or once per pass ) ──▶ ▭ beam_on = beam reading ▭ ──▶ ▭ LED = beam_on ▭
                                              ──▶ ⧉ Assign Kick (page 3) ⧉ ──▶ ⧉ Assign Kick (page 4) ⧉ ──▶ ( End )
```

- [ ] Start the beam interrupt at boot. Never stopped: it can only assign a kick while `armed == 1`, and stopping it
  would freeze `beam_on` (LED and `FL_BALL_IN_BEAM` wrong while not ready). Replaces the old chart's Start BKBM
  interrupt (decided 2026-12-12).
- [ ] Beam changed → `beam_on` → LED on / off. The supervisor reports it in STATUS (`FL_BALL_IN_BEAM`). No event
  (decision 4).
- [ ] The same interrupt runs the Assign Kick flowcharts on the Kick and Damp pages.
- [ ] Once per loop pass as well: a ball already in the beam when a kick is armed makes no interrupt.
- [ ] Both Assign Kicks are the same (`beam_on && armed`). Damp waits out the plunger bounce (100 ms) before it
  arms (page 4, Wait's arrow (2)).

## Flowchart: HV reading (every pass, first)

```
( Start ) ──▶ ▱ read the HV ADC ▱ ──▶ ▭ HV = reading × divider, then the bench trims ▭ ──▶ ▭ remember the time ▭ ──▶ ( End )
```

- [ ] Read the HV ADC every pass → volts: divider (13 k + 990 k) / 13 k (`HV_DIVIDER`), then `HV_GAIN_TRIM` and
  `HV_OFFSET_TRIM_V` from the multimeter calibration.
- [ ] Remember the time: the watchdog is only fed while the HV reading is under 50 ms old (page 7).
- [ ] `HV` goes to Mode, Kick, Damp, Charge (overvoltage only) and STATUS (byte 2).

## Flowchart: DONE latch (DONE pin interrupt, plus once per pass before the charge machine)

```
( DONE rising edge ) ──▶ ▭ done_latched = 1 ▭ ──▶ ( End )

( once per pass ) ──▶ ◇ CHARGE pin low? ◇ ── Yes ──▶ ▭ done_latched = 0 ▭ ──▶ ( End )
                              │ No
                              ▼
                           ( End )
```

- [ ] DONE rising → `done_latched = 1`. On a nearly full bank DONE can pulse for less than one loop pass, so only
  an interrupt catches it.
- [ ] Each pass, before the charge machine: CHARGE low (`charge_on == 0`, page 7) → `done_latched = 0`, so a new
  cycle (CHARGE rising) starts with a clean latch. This is "done == 1, latched" on the charge chart (page 5).

## Open (decide before drawing)

**Open 1: the ⚠ events are sent once on entry, but their states last many passes.** With outputs held for the whole
state, each event would repeat every pass. Recommendation: take the events out of the states and send them from a
small report flowchart after each machine, the same way as the Shell monitor report above:

```
( Start ) ──▶ ◇ state changed since the last pass? ◇ ── Yes ──▶ ▱ send its event ▱ ──▶ ( End )
                             │ No
                             ▼
                          ( End )
```

Heartbeat: into Heartbeat OK → `EV_SHELL_READING`, into Heartbeat Lost → `EV_HEARTBEAT_LOST`. Shell: into any of
Shell On / Shell Off / Reed Disconnected → `EV_SHELL_READING`. app.py already does this for `EV_SHELL_READING`
(it compares with the previous pass). Since 2026-12-14 `EV_HEARTBEAT_LOST` is sent the same way (app.py
`_forward_events`: `heartbeat_ok` went 1 → 0), not by the old mode machine, so this Open is only about the drawing.
