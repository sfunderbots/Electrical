# Page 2: Mode

Which mode the Pi asked for. **The referee**: only one of Kick / Damp runs at a time, and it is the only machine that
talks to Charge, Kick and Damp. No Command Received box, no Wait for Message box: each mode is a state, and the
commands are the arrows. Five states (decided 2026-12-12).

## Legend box

- [ ] **Inputs:** `ready` (supervisor), `command` (supervisor, one per loop pass, only while `ready == 1`: MODE_IDLE,
  MODE_CHARGE, MODE_AUTOKICK + PW, MODE_DAMP + settings), `pwm_running` (kicker driver: a damp holds the ball),
  `kick_wants_chg_hold` (Kick), `damp_wants_chg_hold` (Damp).
- [ ] **Outputs:** `chg_stop_mode_ctrl` (to the charge machine: 1 = stop and dump), `chg_hold_mode_ctrl` (to the
  charge machine: 1 = stop charging, keep the caps; the only hold), `kick_enable`, `kick_command` (to Kick),
  `damp_enable`, `damp_command` (to Damp). The mode machine's state is the mode reported to the Pi.

## Boxes

| Done | Box | `chg_stop_mode_ctrl` | `chg_hold_mode_ctrl` | `kick_enable` | `damp_enable` | On entry |
|---|---|---|---|---|---|---|
| [ ] | Not Ready | 1 | 0 | 0 | 0 | — |
| [ ] | Idle Mode | 1 | 0 | 0 | 0 | — |
| [ ] | Charge Mode | 0 | 0 | 0 | 0 | — |
| [ ] | Autokick Mode | 0 | = `kick_wants_chg_hold` | 1 | 0 | pass the AUTOKICK + PW to Kick (`kick_command`, this pass only) |
| [ ] | Damp Mode | 0 | = `damp_wants_chg_hold` | 0 | 1 | pass the command to Damp (`damp_command`: DAMP + settings, or AUTOKICK + PW; this pass only) |

- `kick_command` / `damp_command` are empty in every other pass.
- `chg_hold_mode_ctrl` copies the running machine's hold request, so only the mode machine writes a charge flag.
  The mode machine runs before Kick and Damp, so it sees the request one loop pass late. The charger is still on
  during that pass, so no HV is lost; every fire GUARD waits for `CHARGE low`.
- Not Ready is how the supervisor's stop reaches Charge, Kick and Damp: `chg_stop_mode_ctrl = 1` (stop and dump),
  both enables 0. The run order (supervisor → mode → kick → damp → charge) makes it the same loop pass.

## ANY STATE boxes (priority order)

| Done | # | ANY STATE (except …) | Label | To |
|---|---|---|---|---|
| [ ] | 1 | except Not Ready | `ready == 0` | Not Ready |
| [ ] | 2 | except Not Ready, Idle Mode | `MODE_IDLE` | Idle Mode |
| [ ] | 3 | except Not Ready, Charge Mode | `MODE_CHARGE` | Charge Mode |
| [ ] | 4 | except Not Ready | `MODE_AUTOKICK && !pwm_running` | Autokick Mode |
| [ ] | 5 | except Not Ready | `MODE_DAMP` | Damp Mode |

Boxes 4 and 5 include their own state: a repeat AUTOKICK in Autokick Mode enters Autokick Mode again, so every
request is passed down exactly once. Kick or Damp decides whether it is a renew.

The mode machine doesn't check a command against `ready`: the supervisor's CAN Receive (page 1) already rejects
commands while `ready == 0`. Box 1 is still needed, to stop what is already running when `ready` drops.

## Arrows

| Done | From | Label | To |
|---|---|---|---|
| [ ] | Not Ready | `ready == 1` | Idle Mode |
| [ ] | Damp Mode | `MODE_AUTOKICK && pwm_running` | Damp Mode (the kick during a damp) |

- `pwm_running` is only true while the damp holds the ball, so an AUTOKICK then stays in Damp Mode and goes to Damp.
  Before the PWM starts, or during a low-bank recharge, box 4 switches to Autokick Mode: Damp de-arms and Kick takes
  the request.
- The mode machine gets no "done" back: it stays in Autokick Mode / Damp Mode until a different command arrives, also
  after the 2 s arm timeout (decision 2).

## What this replaces on the old mode chart

- [ ] Wait for Bat, Start BKBM interrupt, Heartbeat Lost, Shell Off, Locked and their ANY STATE boxes: Not Ready,
  plus the supervisor's Ready line.
- [ ] Command Received, Wait for Message: gone (the arrows above).
- [ ] Message handling (#7): moved to the supervisor's CAN Receive (page 1).
- [ ] Set Idle Mode, Set Charge Mode, Set Autokick Mode, Set Damp Mode: Idle Mode, Charge Mode, Autokick Mode, Damp
  Mode.
- [ ] Renew Kick / Renew Damp routing: the arrows back into Autokick Mode / Damp Mode.
- [ ] Arm Kick in a damp + "set mode back to MODE_DAMP": the Damp Mode → Damp Mode arrow (the mode never leaves Damp
  Mode).
- [ ] The kick's and damp's own charge holds: `chg_hold_mode_ctrl` copies `kick_wants_chg_hold` / `damp_wants_chg_hold`.
