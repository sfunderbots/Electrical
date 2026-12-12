# Page 4: Damp machine

Every step of a damp, the kick during a damp, its charge hold and its renews. Runs only while the mode machine is in Pass
Damp Request, Damp Mode or Pass Kick to Damp (`damp_enable == 1`).

## Legend box

- [ ] **Inputs:** `damp_enable`, `damp_request_id` + settings (freq, duty, timeout, Initial Kick PW),
  `damp_kick_request_id` + PW (mode machine), `abort_kicker_mode_ctrl` (mode machine), `HV`, `done`, `CHARGE low`,
  `kicker_idle`, `last pulse time` (kicker driver), `kick_assigned` (Assign Kick flowchart).
- [ ] **Outputs:** `damp_wants_hold` (to the mode machine: 1 = please hold the charger, keep the caps), `armed` (the
  damp's own, for a kick during the damp), `damp_taken_id`, `damp_kick_taken_id`, kicker actions, events.
- [ ] **New damp request** = `damp_request_id != damp_taken_id`. **New kick request** =
  `damp_kick_request_id != damp_kick_taken_id`. Each stays new until a box takes it.

## Boxes

| Done | Box | `damp_wants_hold` | `armed` | PWM | On entry |
|---|---|---|---|---|---|
| [ ] | Ready | 0 | 0 | off | `kick_assigned = 0` |
| [ ] | Take Damp Request | 0 | 0 | off | `kick_assigned = 0`; `damp_taken_id = damp_request_id`; take the settings |
| [ ] | Wait for Spacing and HV | 0 | 0 | off | — |
| [ ] | Charge Hold | 1 | 0 | off | — |
| [ ] | Initial Kick | 1 | 0 | off | fire the Initial Kick PW (800 µs); start the 4 ms wait |
| [ ] | Start Damping PWM | 1 | 0 | start | start the PWM (freq, duty corrected for HV); restart the damp timer and the HV-adjustment timer; store the start HV |
| [ ] | Wait | 1 | kept | on | — |
| [ ] | HV Adjustment | 1 | kept | on | compute the new duty from HV and hold time; restart the HV-adjustment timer |
| [ ] | Set Duty | 1 | kept | on | send the new duty to the PWM |
| [ ] | Renew Damp | 1 | kept | renew | `damp_taken_id = damp_request_id`; restart the damp timer; renew the PWM (settings kept, no new Initial Kick) |
| [ ] | Arm Kick in Damp | 1 | 1 | on | `damp_kick_taken_id = damp_kick_request_id`; take the PW; `kick_assigned = 0` |
| [ ] | Kick with PW Assigned | 1 | 0 | stops in the same PIO step as the kick | fire PW replacing the PWM; `kick_assigned = 0`; events `EV_KICK_FIRED`, `EV_DAMP_DONE` |
| [ ] | Stop PWM | 1 | 1 | stop | event `EV_DAMP_DONE`; start the 50 ms wait (the kick stays assigned) |
| [ ] | Recharge for Kick | 0 | 1 | off | — |
| [ ] | Kick Charge Hold | 1 | 1 | off | — |
| [ ] | Kick after Recharge | 1 | 0 | off | fire PW; `kick_assigned = 0`; event `EV_KICK_FIRED` |
| [ ] | Damp Done | 0 | 0 | stop | `kick_assigned = 0`; event `EV_DAMP_DONE` |
| [ ] | Cancel | 0 | 0 | stop | `kick_assigned = 0` (a pulse in flight finishes) |
| [ ] | Abort | 0 | 0 | stop | cut the pulse in flight; `kick_assigned = 0` |

**"kept":** in the damp machine `armed` is a latched flag, like `kick_assigned`: Arm Kick in Damp sets it, every box
that leaves the hold clears it, and the loop boxes (Wait, HV Adjustment, Set Duty, Renew Damp) don't touch it. A
queued kick has to survive the 25 ms duty updates and renews (element 17); the other way would be a second copy of
the whole loop for "kick queued". Draw it as a note on the loop.

## ANY STATE boxes (priority order)

| Done | # | ANY STATE (except …) | Label | To |
|---|---|---|---|---|
| [ ] | 1 | except Abort | `abort_kicker_mode_ctrl == 1` | Abort |
| [ ] | 2 | except Abort, Cancel, Ready | `damp_enable == 0` | Cancel |

## Arrows

| Done | From | Label | To |
|---|---|---|---|
| [ ] | Ready | `damp_enable == 1 && new damp request` | Take Damp Request |
| [ ] | Take Damp Request | (none) | Wait for Spacing and HV |
| [ ] | Wait for Spacing and HV | `new damp request` | Take Damp Request |
| [ ] | Wait for Spacing and HV | `time since last pulse >= 500 ms && HV >= DAMP_START_V (180 V)` | Charge Hold |
| [ ] | Charge Hold | `new damp request` | Take Damp Request |
| [ ] | Charge Hold | GUARD: `done == 0 && CHARGE low && kicker_idle` | Initial Kick |
| [ ] | Initial Kick | `new damp request` | Take Damp Request |
| [ ] | Initial Kick | `time since Initial Kick >= DAMP_SETTLE_US (5 × PW = 4 ms) && kicker_idle` | Start Damping PWM |
| [ ] | Start Damping PWM | (none) | Wait |
| [ ] | Wait | `new damp request` | Renew Damp |
| [ ] | Wait | `new kick request` | Arm Kick in Damp |
| [ ] | Wait | `kick_assigned == 1 && HV >= 100 V && done == 0 && CHARGE low` | Kick with PW Assigned |
| [ ] | Wait | `kick_assigned == 1 && HV < 100 V` | Stop PWM |
| [ ] | Wait | `time since last DAMP >= timeout \|\| time since Initial Kick >= DAMP_MAX_TOTAL_MS (6 s)` | Damp Done |
| [ ] | Wait | `time since HV adjustment >= DAMP_ADJUST_PERIOD_MS (25 ms)` | HV Adjustment |
| [ ] | HV Adjustment | (none) | Set Duty |
| [ ] | Set Duty | (none) | Wait |
| [ ] | Renew Damp | (none) | Wait |
| [ ] | Arm Kick in Damp | (none) | Wait |
| [ ] | Kick with PW Assigned | (none) | Ready |
| [ ] | Stop PWM | `time in Stop PWM >= 50 ms` | Recharge for Kick |
| [ ] | Recharge for Kick | `new damp request` | Take Damp Request |
| [ ] | Recharge for Kick | `HV >= 100 V` | Kick Charge Hold |
| [ ] | Kick Charge Hold | `new damp request` | Take Damp Request |
| [ ] | Kick Charge Hold | GUARD: `done == 0 && CHARGE low && kicker_idle` | Kick after Recharge |
| [ ] | Kick after Recharge | (none) | Ready |
| [ ] | Damp Done | (none) | Ready |
| [ ] | Cancel | (none) | Ready |
| [ ] | Abort | `abort_kicker_mode_ctrl == 0` | Ready |

- Requests are only checked in the waiting boxes (Ready, Wait for Spacing and HV, Charge Hold, Initial Kick, Wait,
  Recharge for Kick, Kick Charge Hold). The one-pass boxes (HV Adjustment, Set Duty, Renew Damp, Arm Kick in Damp)
  leave a request waiting; it is taken one or two passes later in Wait.
- A new **kick** request only reaches the damp machine while the PWM runs (the mode machine sends it to Pass Kick to Damp
  only when `pwm_running`). An AUTOKICK during Charge Hold, Initial Kick or the low-bank recharge goes to the kick
  machine instead, and the damp is cancelled.
- No 2 s arm timeout for a kick during a damp (element 22): the damp's own timeout ends it.
- CAUTION (DMP-5): the held-out plunger may block the beam during a damp. Test on the bench.

## Flowchart: Assign Kick (run by the beam interrupt, hardware)

- [ ] `beam_on && armed == 1` → `kick_assigned = 1` (the damp's own `kick_assigned`).
- [ ] Latched until a box sets it to 0.
