# Page 2: Mode (boss)

Which mode the Pi asked for, and which of Kick / Damp is switched on. No Command Received box, no Wait for Message
box: each mode is a state, and the commands are the arrows.

## Legend box

- [ ] **Inputs:** `ready` (supervisor), `command` (one per loop pass from CAN Receive: MODE_IDLE, MODE_CHG,
  MODE_AUTOKICK + PW, MODE_DAMP + settings), `pwm_running` (kicker driver: a damp hold is on).
- [ ] **Outputs:** `chg_stop_mode_ctrl` (to the charge machine: 1 = stop and dump), `kick_enable`,
  `kick_request_id` + PW (to Kick), `damp_enable`, `damp_request_id` + settings, `damp_kick_request_id` + PW
  (to Damp). The boss's state is the mode reported to the Pi.

## Boxes

The request counters change **only** in the three Pass boxes. Every AUTOKICK / DAMP goes through one, so the first
request and every renew are counted the same way, exactly once.

| Done | Box | `chg_stop_mode_ctrl` | `kick_enable` | `damp_enable` | Counter |
|---|---|---|---|---|---|
| [ ] | Not Ready | 1 | 0 | 0 | — |
| [ ] | Idle Mode | 1 | 0 | 0 | — |
| [ ] | Charge Mode | 0 | 0 | 0 | — |
| [ ] | Pass Kick Request | 0 | 1 | 0 | `kick_request_id` + 1, store PW |
| [ ] | Autokick Mode | 0 | 1 | 0 | — |
| [ ] | Pass Damp Request | 0 | 0 | 1 | `damp_request_id` + 1, store settings |
| [ ] | Damp Mode | 0 | 0 | 1 | — |
| [ ] | Pass Kick to Damp | 0 | 0 | 1 | `damp_kick_request_id` + 1, store PW |

## ANY STATE boxes (priority order)

| Done | # | ANY STATE (except …) | Label | To |
|---|---|---|---|---|
| [ ] | 1 | except Not Ready | `ready == 0` | Not Ready |
| [ ] | 2 | except Not Ready, Idle Mode | `MODE_IDLE` | Idle Mode |
| [ ] | 3 | except Not Ready, Charge Mode | `MODE_CHG` | Charge Mode |
| [ ] | 4 | except Not Ready | `MODE_AUTOKICK && pwm_running` | Pass Kick to Damp |
| [ ] | 5 | except Not Ready | `MODE_AUTOKICK && !pwm_running` | Pass Kick Request |
| [ ] | 6 | except Not Ready | `MODE_DAMP` | Pass Damp Request |

`pwm_running` is only true while the damp machine holds the ball, so box 4 only fires during a damp.

## Arrows

| Done | From | Label | To |
|---|---|---|---|
| [ ] | Not Ready | `ready == 1` | Idle Mode |
| [ ] | Pass Kick Request | (none) | Autokick Mode |
| [ ] | Pass Damp Request | (none) | Damp Mode |
| [ ] | Pass Kick to Damp | (none) | Damp Mode |

## What this replaces on the old mode chart

- [ ] Command Received, message handling (#7), Wait for Message: gone (the arrows above).
- [ ] Set Idle Mode, Set Charge Mode, Set Autokick Mode, Set Damp Mode: Idle Mode, Charge Mode, Pass Kick Request,
  Pass Damp Request.
- [ ] Renew kick / Renew Damp routing: Pass Kick Request / Pass Damp Request (the kick / damp machine decides
  whether it is a renew).
- [ ] Arm Kick in a damp + "set mode back to MODE_DAMP": Pass Kick to Damp (the mode never leaves Damp Mode).
- [ ] The boss gets no "done" back: it stays in Autokick Mode / Damp Mode until a different mode arrives, also after
  the 2 s arm timeout (decision 2).
