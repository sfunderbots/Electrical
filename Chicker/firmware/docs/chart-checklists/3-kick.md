# Page 3: Kick machine

Every step of an AUTOKICK, its charge hold and its renews. Runs only while the mode machine is in Pass Kick Request or
Autokick Mode (`kick_enable == 1`).

## Legend box

- [ ] **Inputs:** `kick_enable`, `kick_request_id` + PW (mode machine), `abort_kicker_mode_ctrl` (mode machine), `HV`,
  `done` (LT3750 DONE pin), `CHARGE low`, `kicker_idle`, `last pulse time` (kicker driver: any pulse, kick or
  damp), `kick_assigned` (Assign Kick flowchart).
- [ ] **Outputs:** `kick_wants_hold` (to the mode machine: 1 = please hold the charger, keep the caps), `armed`,
  `kick_taken_id`, the PW in use, kicker actions, events.
- [ ] **New request** = `kick_request_id != kick_taken_id`. It stays new until a box takes it, so none is lost.

## Boxes

| Done | Box | `kick_wants_hold` | `armed` | On entry |
|---|---|---|---|---|
| [ ] | Ready | 0 | 0 | `kick_assigned = 0` |
| [ ] | Take Kick Request | 0 | 0 | `kick_assigned = 0`; `kick_taken_id = kick_request_id`; take the new PW; restart the 2 s arm timer |
| [ ] | Wait for Spacing | 0 | 0 | — |
| [ ] | Arm Kick | 0 | 1 | — (the beam may assign from now) |
| [ ] | Wait for Kick | 0 | 1 | — |
| [ ] | Renew Kick | 0 | 1 | `kick_taken_id = kick_request_id`; take the new PW; restart the 2 s arm timer; `kick_assigned` kept (element 23) |
| [ ] | Charge Hold | 1 | 1 | — |
| [ ] | Kick with PW Assigned | 1 | 0 | fire PW; `kick_assigned = 0`; event `EV_KICK_FIRED` (PW, HV) |
| [ ] | Kick Timed Out | 0 | 0 | `kick_assigned = 0`; event `EV_ARM_EXPIRED` |
| [ ] | Cancel | 0 | 0 | `kick_assigned = 0` (a pulse in flight finishes) |
| [ ] | Abort | 0 | 0 | cut the pulse in flight; `kick_assigned = 0` |

## ANY STATE boxes (priority order)

| Done | # | ANY STATE (except …) | Label | To |
|---|---|---|---|---|
| [ ] | 1 | except Abort | `abort_kicker_mode_ctrl == 1` | Abort |
| [ ] | 2 | except Abort, Cancel, Ready | `kick_enable == 0` | Cancel |

## Arrows (a new request is checked before the box's other arrows)

| Done | From | Label | To |
|---|---|---|---|
| [ ] | Ready | `kick_enable == 1 && new request` | Take Kick Request |
| [ ] | Take Kick Request | (none) | Wait for Spacing |
| [ ] | Wait for Spacing | `new request` | Take Kick Request |
| [ ] | Wait for Spacing | `time since last pulse >= KICK_MIN_INTERVAL_MS` (500 ms) | Arm Kick |
| [ ] | Arm Kick | (none) | Wait for Kick |
| [ ] | Wait for Kick | `new request` | Renew Kick |
| [ ] | Wait for Kick | `HV >= KICK_MIN_HV (100 V) && kick_assigned == 1` | Charge Hold |
| [ ] | Wait for Kick | `kick_assigned == 0 && time since request >= KICK_ARM_TIMEOUT_MS (2 s)` | Kick Timed Out |
| [ ] | Renew Kick | (none) | Wait for Kick |
| [ ] | Charge Hold | `new request` | Renew Kick |
| [ ] | Charge Hold | GUARD: `done == 0 && CHARGE low && kicker_idle` | Kick with PW Assigned |
| [ ] | Kick with PW Assigned | (none) | Ready |
| [ ] | Kick Timed Out | (none) | Ready |
| [ ] | Cancel | (none) | Ready |
| [ ] | Abort | `abort_kicker_mode_ctrl == 0` | Ready |

- The 500 ms spacing gates the **arm**, not the fire (KCK-2). It counts from the last pulse of **any** machine
  (the kicker driver keeps the time), so a kick right after a damp's Initial Kick is spaced too.
- A renew in Charge Hold goes through Renew Kick → Wait for Kick → Charge Hold, and the mode machine goes Pass Kick Request
  → Autokick Mode → Autokick Hold: the hold drops for about three loop passes. The charger can't start in that time
  (New Charge holds CHARGE low for 50 ms first).
- The mode machine sees `kick_wants_hold` one loop pass late; the charger is still on in that pass, so no HV is lost. The
  GUARD's `CHARGE low` makes the kick wait for the real hold.
- A repeat AUTOKICK in the same pass as the GUARD is taken first (new request before the box's arrows): one kick,
  newest PW, a few ms later. Never a second kick.
- PW range (100–5000 µs) is checked in CAN Receive, so the GUARD box no longer lists it.

## Flowchart: Assign Kick (run by the beam interrupt, hardware)

- [ ] `beam_on && armed == 1` → `kick_assigned = 1`.
- [ ] `kick_assigned` stays set (latched) until a box sets it to 0 (KCK-2).
