# Page 3: Kick machine

Every step of an AUTOKICK, its charge hold and its renews. Runs only while the mode machine is in Autokick Mode
(`kick_enable == 1`).

## Legend box

- [ ] **Inputs:** `kick_enable`, `kick_command` (AUTOKICK + PW, mode machine, one pass), `HV`,
  `done` (LT3750 DONE pin), `CHARGE low`, `kicker_idle`, `last pulse time` (kicker driver: any pulse, kick or
  damp), `kick_assigned` (Assign Kick flowchart).
- [ ] **Outputs:** `kick_wants_charger_hold` (to the mode machine: 1 = please hold the charger, keep the caps), `armed`,
  the PW in use, kicker actions, events.
- [ ] **New request** = a latched flag, like `kick_assigned`: set by the Take in Command flowchart, cleared by Take
  Kick Request, Renew Kick and De-arm Kick / Stop PWM. It stays set until a box takes it, so none is lost.

## Boxes

| Done | Box | `kick_wants_charger_hold` | `armed` | On entry |
|---|---|---|---|---|
| [ ] | Ready | 0 | 0 | `kick_assigned = 0` |
| [ ] | Take Kick Request | 0 | 0 | `kick_assigned = 0`; `new request = 0`; take the new PW; restart the 2 s arm timer |
| [ ] | Wait for Spacing | 0 | 0 | — |
| [ ] | Arm Kick | 0 | 1 | — (the beam may assign from now) |
| [ ] | Wait for Kick | 0 | 1 | — |
| [ ] | Renew Kick | 0 | 1 | `new request = 0`; take the new PW; restart the 2 s arm timer; `kick_assigned` kept (element 23) |
| [ ] | Charge Hold | 1 | 1 | — |
| [ ] | Kick with PW Assigned | 1 | 0 | fire PW; `kick_assigned = 0`; event `EV_KICK_FIRED` (PW, HV) |
| [ ] | Kick Timed Out | 0 | 0 | `kick_assigned = 0`; event `EV_ARM_EXPIRED` |
| [ ] | De-arm Kick / Stop PWM | 0 | 0 | pin low now (cuts a pulse in flight); `kick_assigned = 0`; `new request = 0` |

## ANY STATE boxes (priority order)

| Done | # | ANY STATE (except …) | Label | To |
|---|---|---|---|---|
| [ ] | 1 | except De-arm Kick / Stop PWM, Ready | `kick_enable == 0` | De-arm Kick / Stop PWM |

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
| [ ] | De-arm Kick / Stop PWM | (none) | Ready |

- The 500 ms spacing gates the **arm**, not the fire (KCK-2). It counts from the last pulse of **any** machine
  (the kicker driver keeps the time), so a kick right after a damp's Initial Kick is spaced too.
- A renew in Charge Hold goes through Renew Kick → Wait for Kick → Charge Hold: the hold drops for about two loop
  passes. The charger can't start in that time (New Charge holds CHARGE low for 50 ms first).
- The mode machine sees `kick_wants_charger_hold` one loop pass late; the charger is still on in that pass, so no HV is lost. The
  GUARD's `CHARGE low` makes the kick wait for the real hold.
- A repeat AUTOKICK in the same pass as the GUARD is taken first (new request before the box's arrows): one kick,
  newest PW, a few ms later. Never a second kick.
- PW range (100–5000 µs) is checked in CAN Receive, so the GUARD box no longer lists it.

## Flowchart: Take in Command (every loop pass, before the boxes)

- [ ] `kick_command` = AUTOKICK → `new request = 1`, keep its PW (the newest PW wins).

## Flowchart: Assign Kick (run by the beam interrupt, hardware)

- [ ] `beam_on && armed == 1` → `kick_assigned = 1`.
- [ ] `kick_assigned` stays set (latched) until a box sets it to 0 (KCK-2).
