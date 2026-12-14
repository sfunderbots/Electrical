# Page 1: Supervisor

Is the board ready, and what happens to a command from the Pi. Replaces Wait for Bat, Start BKBM interrupt,
Heartbeat Lost, Shell Off, Locked and their ANY STATE boxes on the old mode chart. Every fault does the same thing
(the mode machine's Not Ready), so `ready` is one line (decided 2026-12-12). The sensors are on page 6.
Code: `rp2040firmware/supervisor.py` (built 2026-12-12).

## Legend box (text on the page)

- [x] **Inputs:**
  - `battery_ok`: battery monitor (page 6)
  - `heartbeat_ok`: CAN frames from the Pi within 5 s (page 6)
  - `shell_fault`: shell detection, only when the Pi has the check on (page 6)
  - `charger_disabled`: full stop (charge machine)
- [x] **Outputs to the mode machine** (the only machine the supervisor talks to):
  - `ready`: board safe: commands accepted, charging allowed (Ready line)
  - `command`: one Pi command per loop pass: MODE_IDLE, MODE_CHARGE, MODE_AUTOKICK + PW, MODE_DAMP + settings (CAN
    Receive)
- [x] **Outputs to the Pi** (CAN frames):
  - EVENT frames on `CAN_ID_EVENT` (0x2A9): one-off messages, each sent once when something happens (table
    below) (CAN Send)
  - STATUS frame on `CAN_ID_STATUS` (0x2A8): the board's snapshot, every 50 ms or on a change (CAN Send)

## Ready (every loop pass, before the mode machine)

```
battery_ok ────────────────────────┐
heartbeat_ok ──────────────────┤
shell_fault == 0 ────────────────┼──▶ ( AND ) ──▶ ready ──▶ [Mode]
charger_disabled == 0 ───┘
```

- [x] `ready = battery_ok && heartbeat_ok && !shell_fault && !charger_disabled`.

**What each one sends to the Pi in STATUS** (a label on a wire = also sent to the Pi as):

| Done | Signal | STATUS | Note |
|---|---|---|---|
| [x] | `battery_ok` | — | the Pi gets the battery from the SIMOVRS |
| [x] | `heartbeat_ok` | STATUS byte 1, bit 0x01: `FL_HEARTBEAT_OK` | the 5 s value |
| [x] | `shell_fault` | STATUS byte 1, bit 0x02: `FL_SHELL_FAULT` | exactly `shell_fault` |
| [x] | `charger_disabled` | STATUS byte 3: fault | not 0 = a fault (charging disabled, or a kicker / CAN fault), and which |
| [x] | `ready` | — | not sent: byte 0 (the mode state) shows Not Ready; for debugging, use the USB connection |

## Flowchart: CAN Receive (runs for every frame, up to 8 per loop pass)

Every frame from the Pi is exactly one kind (set by its CAN id): heartbeat, shell monitor on / off, or a command.
The diamonds ask which kind it is. Shapes: ( ) terminator, ◇ decision, ▭ process, ▱ data in / out, ▭‖ predefined
process (drawn separately below).

```
          ( Frame arrives )
                  │
     ◇ Valid ID, length? ◇ ───── No ──▶ ▭‖ Send Reject Event (Invalid frame) ‖ ──────────────────▶ ( Frame Processed )
                  │ Yes                                                                                  ▲
  ◇ Is it a SHELL_MONITOR frame? ◇ ── Yes ──▶ ▭ Set shell_monitor_on ▭ ───────────▶ ┐                    │
                  │ No                                                              │                    │
     ◇ Is it a HEARTBEAT frame? ◇ ── Yes ─────────────────────────────────────────▶ ┤                    │
                  │ No                                                              │                    │
       ◇ Is it a command frame? ◇ ── No (else) ──▶ ▭‖ Send Reject Event (Unhandled) ‖ ─────────────────▶ ┤
                  │ Yes                                                             │                    │
             ◇ ready == 1? ◇ ── No ──▶ ▭‖ Send Reject Event (Not Ready / Faulted) ‖ ▶ ┤                    │
                  │ Yes                                                             │                    │
       ▱ Hand command to Mode SM ▱ ───────────────────────────────────────────────▶ ┤                    │
                                                                                    ▼                    │
                                                                 ▭ Restart heartbeat timer ▭ ────────────┘
```

- [x] ( **Frame arrives** )
- [x] ◇ **Valid ID, length?** `protocol.decode`: known CAN id, right length. The kick PW and the damp settings are
  not checked here: Kick and Damp cap them (pages 3, 4).
  - [x] **No** → ▭‖ Send Reject Event (Invalid frame) → ( Frame Processed ). Nothing else changes; nothing is
    de-armed; the heartbeat timer is **not** restarted. An unknown CAN id (another board's frame) gets no event.
- [x] ◇ **Is it a SHELL_MONITOR frame?** Checked **before** `ready`, so the Pi can turn the shell monitor off
  while a shell fault holds `ready = 0` (otherwise it could never get out).
  - [x] **Yes** → ▭ Set `shell_monitor_on` to the value in the frame (1 = on, 0 = off) → Restart heartbeat timer.
    The event to the Pi is sent on page 6, only when the value changes, so a repeated frame sends nothing back.
- [x] ◇ **Is it a HEARTBEAT frame?**
  - [x] **Yes** → Restart heartbeat timer. That is all a heartbeat does.
- [x] ◇ **Is it a command frame?** (`CMD_MODE`, `CMD_AUTOKICK`, `CMD_DAMP`)
  - [x] **No (else)** → ▭‖ Send Reject Event (Unhandled), reason `UNHANDLED` (new) → ( Frame Processed ). The
    heartbeat timer is **not** restarted: a frame the board doesn't recognise is no proof the Pi is working. "Valid
    ID, length?" only lets known kinds through, so this should never happen: if it does, a frame kind was added
    without a branch here (a firmware bug), and the Pi is told instead of the frame being ignored.
- [x] ◇ **`ready == 1`?**
  - [x] **No** → ▭‖ Send Reject Event (Not Ready / Faulted), reason `FAULTED` when `charger_disabled == 1`, else
    `NOT_READY` → Restart heartbeat timer. Not saved for later.
  - [x] **Yes** → ▱ **Hand command to Mode SM** as `command` → Restart heartbeat timer.
- [x] ▭ **Restart heartbeat timer.** Every **recognised** frame ends here, rejected or not: it proves the Pi is
  working → ( Frame Processed ).

## Flowchart: Send a reject event (predefined process, used by CAN Receive)

So a Pi repeating a bad command doesn't get one reject back per frame.

- [x] ( **Start** ) → ◇ **Same reject < 1 s ago?** **Yes** → ( End )
  - Same reject = same CAN id and reason. 1 s = `REJECT_EVENT_GAP_MS` (new constant).
- [x] **No** → ▱ Send `EV_CMD_REJECTED` (CAN id, reason, command kind) → ▭ Remember the CAN id, reason and time →
  ( End )

## Flowchart: CAN Send (every loop pass, after every machine has run)

The board tells the Pi things two ways: **events** (one-off messages, each sent once when something happens) and
**STATUS** (a snapshot sent every 50 ms whatever the states are). This flowchart sends both. It is app.py's `_event` / `_report`.

```
        ( Start: every loop pass, after every machine has run )
                          │
                          ▼  ◀───────────────────────────────────────┐
          ◇ Event waiting? ◇ ── Yes ──▶ ▱ Send it on CAN_ID_EVENT ▱ ─┘
                          │ No
          ◇ 50 ms since last STATUS? ◇ ── Yes ───────────────────────────┐
                          │ No                                           │
          ◇ Byte 0, 1 or 3 changed? ◇ ── No ──▶ ( End )                  │
                          │ Yes                                          │
          ◇ 5 ms since last STATUS? ◇ ── No ──▶ ( End )                  │
                          │ Yes                                          │
                          ▼  ◀───────────────────────────────────────────┘
               ▭ Pack the 4 STATUS bytes ▭
                          │
               ▱ Send it on CAN_ID_STATUS ▱
                          │
          ▭ Remember the time and the 4 bytes ▭
                          │
                       ( End )
```

- [x] ( **Start** ): every loop pass, after every machine has run. It is app.py's `_event` / `_report`.
- [x] ◇ **Event waiting?** Events queued this pass, oldest first: supervisor, sensors, mode, kick, damp, charge.
  - [x] **Yes** → ▱ Send one EVENT frame on `CAN_ID_EVENT` (0x2A9): `[code, a, b, c]` (a, b, c are 16-bit). Also
    written to the USB console. → back to ◇ Event waiting?
  - [x] **No** → on to STATUS.
- [x] ◇ **50 ms since last STATUS?** (`STATUS_PERIOD_MS`) **Yes** → send. This is the regular snapshot.
- [x] ◇ **Byte 0, 1 or 3 changed?** (mode state, flags, fault) **No** → ( End ).
  - HV (byte 2) is left out: it changes every reading. It still goes out in every 50 ms STATUS.
  - `FL_BALL_IN_BEAM` counts, so the Pi sees the ball within 5 ms. The 5 ms gap caps a flickering beam
    at 200 STATUS a second (about 7% of the bus).
- [x] ◇ **5 ms since last STATUS?** (`STATUS_MIN_GAP_MS`) **No** → ( End ). The change is still there next pass, so
  it goes out within 5 ms.
- [x] ▭ **Pack the 4 STATUS bytes** (table below) → ▱ **Send it on `CAN_ID_STATUS`** (0x2A8) → ▭ **Remember the time
  and the 4 bytes** (for the change check) → ( End ).

USB telemetry (bench only, not CAN): one line every `USB_TELEMETRY_PERIOD_MS` (100 ms, 0 = off). Not part of this
flowchart.

The four tables below are not drawn (decided 2026-12-12): they live in `comms/protocol.py`. Ticked = in the code.

**Events: every one, and what sends it.** Most are written in a box's "On entry" column: the event is queued the
pass the machine enters that box, once. The rest come from a flowchart step.

| Code | Event | Fields (a, b, c) | Sent by |
|---|---|---|---|
| [x] 1 | `EV_BOOT` | reset cause, firmware version (major × 100 + minor) | once at power-up (**on no page yet**) |
| [x] 2 | `EV_KICK_FIRED` | PW µs, HV before (0.1 V), HV after (0.1 V) | on entry: Kick's Kick with PW Assigned; Damp's Kick with PW Assigned |
| [x] 3 | `EV_DAMP_DONE` | hold time ms, HV at start, HV at end (0.1 V) | on entry: Damp's Damp Done, Stop PWM (page 4) |
| [x] 4 | `EV_ARM_EXPIRED` | PW µs, was armed (b: 1 = armed, no ball; 0 = asked, never armed) | on entry: Kick's Timeout (b = 1); Damp's Arm Expired (b = `kick_armed`). In `comms/protocol.py` (2026-12-14) |
| [x] 5 | `EV_FAULT` | fault code, HV (0.1 V) | on entry: the charge machine's three fault states (page 5). Also at power-up if the kicker self-test or CAN start fails, and from Run kicker actions when an action fails (page 7) |
| [x] 6 | `EV_CMD_REJECTED` | CAN id, reason, command kind | CAN Receive: a bad frame, or a command while `ready == 0`; at most once per 1 s for the same CAN id and reason |
| [x] 7 | `EV_HEARTBEAT_LOST` | — | on entry: Heartbeat Lost (page 6) |
| [x] 8 | `EV_DAMP_ABORTED` | reason | nothing sends it today (in the protocol only) |
| [x] 9 | `EV_SHELL_READING` | reading (0 on, 1 off, 2 disconnected, 3 not read yet), mV, `shell_monitor_on` | page 6: on entry to every Shell state and Heartbeat OK, and when `shell_monitor_on` changes |
| [x] 10 | `EV_SAFE_CHG_DONE` | HV (0.1 V) | on entry: the charge machine's Safe Charge Test Done (page 5). The end of a bench test, not a fault |

**STATUS frame:**

| Byte | Field | Comes from |
|---|---|---|
| [x] 0 | state | the mode machine's state, so the Pi sees its command took effect: 0 Not Ready, 1 Idle, 2 Charge, 3 Autokick, 4 Damp (code 2026-12-14). Decision 3 (or the running kick / damp state) still open |
| [x] 1 | flags | the bits below |
| [x] 2 | HV | cap voltage in 1 V steps, rounded down: `min(HV, 255)`. For the Pi and logs only; the board decides everything on its own 0.1 V reading |
| [x] 3 | fault | the fault code below: the latest fault from any source, so a dropped `EV_FAULT` can't hide it. Not 0 = the Pi should substitute the robot |

Removed 2026-12-12 (Pi-side change):
- the charge state: faults already reach the Pi as `EV_FAULT` and the fault byte; the USB telemetry still prints it
  for the bench;
- the battery voltage: the Pi gets it from the SIMOVRS;
- HV as 2 bytes in 0.1 V: now one byte in 1 V steps (byte 2);
- seq (here and in EVENT frames): STATUS is re-sent every 50 ms and events are never re-sent, so the Pi could do
  nothing with a missed one.

**STATUS flags (byte 1)**, grouped down the chain: link and shell, then the caps, then the kick.

| Bit | Flag | Set when |
|---|---|---|
| [x] 0x01 | `FL_HEARTBEAT_OK` | `heartbeat_ok == 1`: a good frame from the Pi within 5 s |
| [x] 0x02 | `FL_SHELL_FAULT` | `shell_fault == 1`: the shell is not on and the shell monitor is on. `EV_SHELL_READING` still reports every reading |
| [x] 0x04 | `FL_CHARGING` | the CHARGE pin is high |
| [x] 0x08 | `FL_DISCHARGING` | the bank is discharging |
| [x] 0x10 | `FL_HV_ABOVE_KICK_MIN` | `HV >= KICK_MIN_HV` (100 V) |
| [x] 0x20 | `FL_HV_ABOVE_DAMP_MIN` | `HV >= DAMP_MIN_HV` (180 V) |
| [x] 0x40 | `FL_ARMED` | Kick or Damp has `armed = 1` |
| [x] 0x80 | `FL_BALL_IN_BEAM` | the ball is in the beam |

The two HV flags are named for the voltage, not "ready": they say how high the caps are, not that a machine will
accept a command. They use the board's exact thresholds, so the Pi needs no copy of 100 V and 180 V.

**STATUS fault codes (byte 3)**, grouped by source. Also sent as `EV_FAULT` (a = the code). A fault stays in byte 3
until the board reboots.

| Code | Fault | Sent by |
|---|---|---|
| [x] 0 | none | — |
| [x] 1 | charger UVLO / thermal: no DONE rising edge after a toggle | charge machine (then Disabled) |
| [x] 2 | charging too slow: DONE still high 4500 ms after the toggle | charge machine (then Disabled) |
| [x] 3 | overvoltage: `HV >= 225 V` for 3 readings in a row | charge machine (then Disabled) |
| [x] 4 | unused: was the safe charge test, now `EV_SAFE_CHG_DONE` (page 5, 2026-12-13). The other codes keep their numbers | — |
| [x] 5 | kicker self-test failed | power-up |
| [x] 6 | kicker pin not low after an abort / stop (readback) | kicker driver |
| [x] 7 | kicker refused a fire or PWM start (e.g. failed its boot self-test) | kicker driver |
| [x] 8 | CAN start failed | power-up |

Pi-side change 2026-12-12: every bit of byte 1 moved, and the fault codes were renumbered without gaps (old: 1, 5, 6,
8, 10, 11, 13, 14). Old code 12 (CHARGE / dump readback) is dropped: nothing sends it.
