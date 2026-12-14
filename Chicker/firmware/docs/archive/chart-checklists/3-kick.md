# Page 3: Kick machine

Code: `rp2040firmware/state_machines/kick_sm/` (built 2026-12-14).

Every step of an AUTOKICK: wait for the spacing, arm, wait for the ball, hold the charger, fire. Also its renews and
its 2 s timeout. Runs only while the mode machine is in Autokick Mode (`kick_enable == 1`). Run order each pass:
supervisor → mode → **kick** → damp → charge, so Kick sees `kick_enable` and `command` from the mode machine in the
same pass.

**How to read this page (same rules as the mode page):**
- Every state lists **every** output, and the value holds for as long as the machine is in that state.
- A one-time action (fire a pulse, send an event) sits in a **one-pass state**: its arrow out has no label, so it is
  taken on the next pass. Held for one pass = done once.
- Arrows out of a state are checked in the numbered order; the first true one is taken (one arrow per pass).

## Legend box

- [x] **Inputs:**
  - `kick_enable` (mode machine): 1 = run, and take an AUTOKICK
  - `command` (mode machine, passed through; one per pass, `none` otherwise): Kick takes an AUTOKICK + PW
  - `HV` (cap voltage), `done` (LT3750 DONE pin)
  - `last pulse time` (kicker driver: any pulse, kick or damp)
  - `beam_on` (Break-beam, page 6; read by Assign Kick below)
- [x] **Outputs:**
  - `kick_wants_chg_hold` (to the mode machine): 1 = please hold the charger, keep the caps
  - `armed` (to the supervisor: `FL_ARMED` in STATUS): 1 = the beam may assign the kick. Assign Kick below reads it too.
  - `kicker_action` (to the kicker driver): none / fire PW / abort
  - `event` (to the supervisor's CAN Send): none / `EV_KICK_FIRED` / `EV_ARM_EXPIRED`

## Diagram

Start: De-arm Kick (it waits there until Autokick Mode enables Kick).

```
ANY STATE 1 (except Abort Kick, De-arm Kick)
  │ kick_enable == 0
  ▼
Abort Kick ── (next pass) ─────────────────────────────┐
                                                       ▼
Ready ◀──────── (1) kick_enable == 1 ─────────── De-arm Kick ◀─────┐
  │ (1) new_request                                    ▲           │
  ▼                                                    │           │
Wait for Spacing                                       │ (next     │
  │ (1) time since last pulse >= 500 ms                │  pass)    │
  ▼                                                    │           │
Arm Kick                                            Timeout        │
  │ (next pass)                                        ▲           │
  ▼                                                    │           │
Wait for Kick ── (2) kick_timeout >= 2 s && no ball ───┘           │
  │ (1) HV >= 100 V && kick_assigned == 1                          │
  ▼                                                                │
Charge Hold                                                        │
  │ (1) done == 0, then GUARD: PW capped to 100–5000 µs            │
  ▼                                                                │
Kick with PW Assigned ── (next pass) ──────────────────────────────┘
```

## States and their outputs (paste into the output blocks)

| Done | State | `kick_wants_chg_hold` | `armed` | `kicker_action` | `event` | Also does | Lasts |
|---|---|---|---|---|---|---|---|
| [x] | Ready | 0 | 0 | none | none | — | until a request |
| [x] | Wait for Spacing | 0 | 0 | none | none | — | until 500 ms |
| [x] | Arm Kick | 0 | 1 | none | none | — (the beam may assign from now) | one pass |
| [x] | Wait for Kick | 0 | 1 | none | none | — | until the ball / 2 s |
| [x] | Charge Hold | 1 | 1 | none | none | — | until done == 0 |
| [x] | Kick with PW Assigned | 1 | 1 | fire PW | `EV_KICK_FIRED` (PW, HV) | `new_request = 0` | one pass |
| [x] | Timeout | 0 | 0 | none | `EV_ARM_EXPIRED` (PW, was armed = 1) | `new_request = 0` | one pass |
| [x] | Abort Kick | 0 | 0 | abort (pin low now, cuts a pulse in flight) | none | `new_request = 0` | one pass |
| [x] | De-arm Kick | 0 | 0 | none | none | `kick_assigned = 0` (every ending passes here) | until `kick_enable == 1` (one pass after a kick or timeout) |

Example output block (Charge Hold):
```
kick_wants_chg_hold = 1
armed = 1
kicker_action = none
event = none
```

## State boxes for the drawing (short form)

In each state box: ▱ outputs ▱ (they leave the sheet; each one is 0 / none unless the box lists it), then
(variables) in brackets (kept by this machine; each one keeps its value unless the box sets it). Put this rule in
the legend.

| Done | State | ▱ Outputs | (Variables) |
|---|---|---|---|
| [x] | Ready | — | — |
| [x] | Wait for Spacing | — | — |
| [x] | Arm Kick | `armed = 1` | — |
| [x] | Wait for Kick | `armed = 1` | — |
| [x] | Charge Hold | `armed = 1`, `kick_wants_chg_hold = 1` | — |
| [x] | Kick with PW Assigned | `armed = 1`, `kick_wants_chg_hold = 1`, `kicker_action = fire PW`, `event = EV_KICK_FIRED` with PW, HV | (`new_request = 0`) |
| [x] | Timeout | `event = EV_ARM_EXPIRED` with PW, was armed = 1 | (`new_request = 0`) |
| [x] | Abort Kick | `kicker_action = abort` | (`new_request = 0`) |
| [x] | De-arm Kick | — | (`kick_assigned = 0`) |

## Arrows (numbered = checked in that order)

| Done | From | # | Label | To |
|---|---|---|---|---|
| [x] | ANY STATE (except Abort Kick, De-arm Kick) | 1 | `kick_enable == 0` | Abort Kick |
| [x] | Ready | 1 | `new_request` | Wait for Spacing |
| [x] | Wait for Spacing | 1 | `time since last pulse >= KICK_MIN_INTERVAL_MS` (500 ms) | Arm Kick |
| [x] | Arm Kick | — | (next pass) | Wait for Kick |
| [x] | Wait for Kick | 1 | `HV >= KICK_MIN_HV (100 V) && kick_assigned == 1` | Charge Hold |
| [x] | Wait for Kick | 2 | `kick_timeout >= KICK_ARM_TIMEOUT_MS (2 s) && no ball (kick_assigned == 0)` | Timeout |
| [x] | Charge Hold | 1 | `done == 0`, then GUARD: PW capped to 100–5000 µs | Kick with PW Assigned |
| [x] | Kick with PW Assigned | — | (next pass) | De-arm Kick |
| [x] | Timeout | — | (next pass) | De-arm Kick |
| [x] | Abort Kick | — | (next pass) | De-arm Kick |
| [x] | De-arm Kick | 1 | `kick_enable == 1` | Ready |

## Why it works this way

- **Wait for Spacing** is the old chart's Enable Charging. Kick never enables charging: it only stops asking for the
  hold (`kick_wants_chg_hold = 0`), and the mode machine decides what the charger does.
- **`new_request` is latched:** `command` is only there for one pass, so Renew Command keeps it until Ready reads
  it. Only Ready reads it, so it is cleared only where a kick ends (Kick with PW Assigned, Timeout, Abort Kick). The disable clears it too, so an AUTOKICK latched just before a disable never fires after the next enable.
- **Renew:** Renew Command writes the PW and restarts `kick_timeout` in every state, so a repeat AUTOKICK during a
  kick needs no state of its own (the old chart's "Renew kick timeout with new PW"): the machine stays where it is,
  newest PW, timeout restarted, `kick_assigned` kept (element 23). The mode machine never reads `armed` (page 2).
- **One AUTOKICK = one kick:** an AUTOKICK during a kick, even in the pass Kick with PW Assigned fires, only renews it.
  It never restarts the kick: only Ready starts one. A Pi that keeps sending AUTOKICK after the kick gets a new arm
  (500 ms spacing, then a new beam break), never a second fire from the same arm.
- **`kick_assigned` is cleared only by De-arm Kick:** it is only read in Wait for Kick. Every kick passes De-arm Kick
  before Ready (and Kick starts there), and `armed` stays 0 until Arm Kick, so the beam can't set it again before then.
- **Armed through the fire:** Kick with PW Assigned fires while armed, as on the old chart. De-arm Kick, the next
  pass, drops it.
- **`kick_assigned` is latched on purpose:** once the beam sees the ball while armed, the kick fires even if the ball
  has moved out of the beam. It can still be in front of the plunger.
- **De-arm Kick:** every ending (kick, timeout, disable) does its one action in its own state, then passes De-arm
  Kick on the way to Ready. It doesn't clear `new_request`, so an AUTOKICK arriving in that pass is kept and Ready starts it.
- **Disabled = waiting in De-arm Kick:** ANY STATE 1 covers Ready too, so a disable always goes through Abort Kick
  (it also cuts a kick pulse still running just after the fire). De-arm Kick only goes back to Ready once
  `kick_enable == 1`, and ANY STATE 1 skips it, so Abort Kick runs once per disable. It never loops, and never keeps
  aborting the shared kicker pin while Damp is using it.
- **No ball:** the 2 s timeout only de-arms a kick the beam never assigned. With the ball assigned but HV under 100 V,
  Wait for Kick keeps waiting for the HV.
- **Spacing:** the 500 ms gates the **arm**, not the fire (KCK-2). It counts from the last pulse of **any** machine
  (the kicker driver keeps the time), so a kick right after a damp's Initial Kick is spaced too.
- **Charge hold:** the mode machine copies `kick_wants_chg_hold` into `chg_hold_mode_ctrl` one pass late (it runs
  before Kick). The arrow only checks `done == 0`, as the old code did: the LT3750 isn't charging, so the kick can fire
  in the pass the hold reaches the charger.
- **GUARD vs the old chart:** `done == 0` is the old arrow. The GUARD's PW 100–5000 µs is a cap, not a check: an
  AUTOKICK outside it still fires, at the nearest limit (RoboCup capped at 5000 µs too). The code caps the PW when
  Renew Command takes it, so it is already capped at the GUARD.

## Flowchart: Renew Command (every pass, before the state's arrows)

```
( Start ) ──▶ ◇ kick_enable == 1 && command == AUTOKICK? ◇ ── Yes ──▶ ▭ new_request = 1, PW = its PW capped to 100–5000 µs, restart kick_timeout ▭ ──▶ ( End )
                                    │ No
                                    ▼
                                 ( End )   (disabled, or not an AUTOKICK: ignore)
```

- [x] Yes branch: this is the renew. During a kick the machine stays in its state with the newest PW and a fresh 2 s
  (the old chart's "Renew kick timeout with new PW"). From Ready, `new_request` starts the kick.
- [x] No branch: a disabled Kick never keeps a request, so it can't arm one later that the Pi never meant for it.

## Flowchart: Assign Kick (run by the beam interrupt, page 6)

```
( Beam interrupt ) ──▶ ◇ beam_on && armed == 1? ◇ ── Yes ──▶ ▭ kick_assigned = 1 ▭ ──▶ ( End )
                                   │ No
                                   ▼
                                ( End )
```

- [x] `kick_assigned` stays set (latched) until a state sets it to 0 (KCK-2).
