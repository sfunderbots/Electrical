# Page 2: Mode

Which mode the Pi asked for, and which of Kick / Damp is switched on. No Command Received box, no Wait for Message
box: each mode is a state, and the commands are the arrows. **The only machine that talks to Charge, Kick and
Damp**: the supervisor's `ready` and `abort_kicker` reach them through these boxes, in the same loop pass.

## Legend box

- [ ] **Inputs:** `ready`, `abort_kicker` (supervisor), `command` (one per loop pass from CAN Receive: MODE_IDLE, MODE_CHG,
  MODE_AUTOKICK + PW, MODE_DAMP + settings), `pwm_running` (kicker driver: a damp hold is on),
  `kick_wants_hold` (Kick), `damp_wants_hold` (Damp).
- [ ] **Outputs:** `chg_stop_mode_ctrl` (to the charge machine: 1 = stop and dump), `chg_hold_mode_ctrl` (to the
  charge machine: 1 = stop charging, keep the caps; the only hold), `kick_enable`,
  `kick_request_id` + PW (to Kick), `damp_enable`, `damp_request_id` + settings, `damp_kick_request_id` + PW
  (to Damp), `abort_kicker_mode_ctrl` (to Kick and Damp: 1 = cut a pulse in flight). The mode machine's state is
  the mode reported to the Pi.

## Boxes

The request counters change **only** in the three Pass boxes. Every AUTOKICK / DAMP goes through one, so the first
request and every renew are counted the same way, exactly once.

| Done | Box | `chg_stop_mode_ctrl` | `chg_hold_mode_ctrl` | `kick_enable` | `damp_enable` | `abort_kicker_mode_ctrl` | Counter |
|---|---|---|---|---|---|---|---|
| [ ] | Abort Kicker | 1 | 0 | 0 | 0 | 1 | — |
| [ ] | Not Ready | 1 | 0 | 0 | 0 | 0 | — |
| [ ] | Idle Mode | 1 | 0 | 0 | 0 | 0 | — |
| [ ] | Charge Mode | 0 | 0 | 0 | 0 | 0 | — |
| [ ] | Pass Kick Request | 0 | 0 | 1 | 0 | 0 | `kick_request_id` + 1, store PW |
| [ ] | Autokick Mode | 0 | 0 | 1 | 0 | 0 | — |
| [ ] | Autokick Hold | 0 | 1 | 1 | 0 | 0 | — |
| [ ] | Pass Damp Request | 0 | 1 | 0 | 1 | 0 | `damp_request_id` + 1, store settings |
| [ ] | Damp Mode | 0 | 0 | 0 | 1 | 0 | — |
| [ ] | Damp Hold | 0 | 1 | 0 | 1 | 0 | — |
| [ ] | Pass Kick to Damp | 0 | 1 | 0 | 1 | 0 | `damp_kick_request_id` + 1, store PW |

- Not Ready and Abort Kicker are how the supervisor's safety stop reaches Charge: both set `chg_stop_mode_ctrl = 1`
  (stop and dump). The run order (supervisor → mode → kick → damp → charge) makes it the same loop pass.
- Abort Kicker (battery gone, shell off, Locked) cuts a pulse in flight; Not Ready (heartbeat lost, waiting for the
  Pi) lets it finish.

- Only the mode machine writes a charge flag. Kick and Damp ask with `kick_wants_hold` / `damp_wants_hold`; the mode machine holds
  in its own Hold box, so its outputs follow its own state.
- Pass Damp Request and Pass Kick to Damp hold (1): a renew during a damp never drops the hold. A first DAMP holds
  the charger for one pass, which only stops it.
- Pass Kick Request does not hold (0): a renew in the kick's Charge Hold drops the kick's own request anyway.
- The mode machine runs before Kick and Damp, so it sees a hold request one loop pass late. The charger is still on during
  that pass, so no HV is lost; every fire GUARD waits for `CHARGE low`.

## ANY STATE boxes (priority order)

| Done | # | ANY STATE (except …) | Label | To |
|---|---|---|---|---|
| [ ] | 1 | except Abort Kicker | `abort_kicker == 1` | Abort Kicker |
| [ ] | 2 | except Abort Kicker, Not Ready | `ready == 0` | Not Ready |
| [ ] | 3 | except Abort Kicker, Not Ready, Idle Mode | `MODE_IDLE` | Idle Mode |
| [ ] | 4 | except Abort Kicker, Not Ready, Charge Mode | `MODE_CHG` | Charge Mode |
| [ ] | 5 | except Abort Kicker, Not Ready | `MODE_AUTOKICK && pwm_running` | Pass Kick to Damp |
| [ ] | 6 | except Abort Kicker, Not Ready | `MODE_AUTOKICK && !pwm_running` | Pass Kick Request |
| [ ] | 7 | except Abort Kicker, Not Ready | `MODE_DAMP` | Pass Damp Request |

`pwm_running` is only true while the damp machine holds the ball, so box 5 only fires during a damp.
Box 2 skips Abort Kicker: `ready` is still 0 there, and Abort Kicker leaves by its own arrow.

## Arrows

| Done | From | Label | To |
|---|---|---|---|
| [ ] | Abort Kicker | `abort_kicker == 0` | Not Ready |
| [ ] | Not Ready | `ready == 1` | Idle Mode |
| [ ] | Pass Kick Request | (none) | Autokick Mode |
| [ ] | Autokick Mode | `kick_wants_hold == 1` | Autokick Hold |
| [ ] | Autokick Hold | `kick_wants_hold == 0` | Autokick Mode |
| [ ] | Pass Damp Request | `damp_wants_hold == 1` | Damp Hold |
| [ ] | Pass Damp Request | `damp_wants_hold == 0` | Damp Mode |
| [ ] | Damp Mode | `damp_wants_hold == 1` | Damp Hold |
| [ ] | Damp Hold | `damp_wants_hold == 0` | Damp Mode |
| [ ] | Pass Kick to Damp | `damp_wants_hold == 1` | Damp Hold |
| [ ] | Pass Kick to Damp | `damp_wants_hold == 0` | Damp Mode |

## What this replaces on the old mode chart

- [ ] Command Received, message handling (#7), Wait for Message: gone (the arrows above).
- [ ] Set Idle Mode, Set Charge Mode, Set Autokick Mode, Set Damp Mode: Idle Mode, Charge Mode, Pass Kick Request,
  Pass Damp Request.
- [ ] Renew kick / Renew Damp routing: Pass Kick Request / Pass Damp Request (the kick / damp machine decides
  whether it is a renew).
- [ ] Arm Kick in a damp + "set mode back to MODE_DAMP": Pass Kick to Damp (the mode never leaves Damp Mode).
- [ ] The mode machine gets no "done" back: it stays in Autokick Mode / Damp Mode until a different mode arrives, also after
  the 2 s arm timeout (decision 2).
- [ ] The kick's and damp's own charge holds: Autokick Hold / Damp Hold (`chg_hold_mode_ctrl`, as on the old chart).
- [ ] The old ANY STATE battery / shell / Locked aborts (cut the pulse, dump): Abort Kicker.
