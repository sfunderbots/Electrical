# Page 3: Kick machine

Every step of an AUTOKICK: wait for the spacing, arm, wait for the ball, hold the charger, fire. Also its renews and
its 2 s arm timeout. Runs only while the mode machine is in Autokick Mode (`kick_enable == 1`). Run order each pass:
supervisor → mode → **kick** → damp → charge, so Kick sees `kick_enable` and `command` from the mode machine in the
same pass.

**How to read this page (same rules as the mode page):**
- Every state lists **every** output, and the value holds for as long as the machine is in that state.
- A one-time action (fire a pulse, send an event) sits in a **one-pass state**: its arrow out has no label, so it is
  taken on the next pass. Held for one pass = done once.
- Arrows out of a state are checked in the numbered order; the first true one is taken (one arrow per pass).

## Legend box

- [ ] **Inputs:**
  - `kick_enable` (mode machine): 1 = run, and take an AUTOKICK
  - `command` (mode machine, passed through; one per pass, `none` otherwise): Kick takes an AUTOKICK + PW
  - `HV` (cap voltage), `done` (LT3750 DONE pin), `CHARGE low` (charge pin)
  - `kicker_idle`, `last pulse time` (kicker driver: any pulse, kick or damp)
  - `kick_assigned` (Assign Kick flowchart below: the ball broke the beam while armed)
- [ ] **Outputs:**
  - `kick_wants_chg_hold` (to the mode machine): 1 = please hold the charger, keep the caps
  - `armed` (to Assign Kick): 1 = the beam may assign the kick
  - `kicker action` (to the kicker driver): none / fire PW / abort
  - `event` (to the supervisor's CAN Send): none / `EV_KICK_FIRED` / `EV_ARM_EXPIRED`
- [ ] **Variables** (kept by this machine, changed only where a state says so):
  - `new request`: latched by Take in Command, cleared by Take Kick Request, Renew Kick and De-arm. It stays set until
    a state takes it, so no AUTOKICK is lost.
  - `PW`: the pulse width in use. `arm timer`: restarted by each AUTOKICK.

## Diagram

```
ANY STATE 1 (except De-arm Kick / Stop PWM, Ready) ── kick_enable == 0 ──▶ De-arm Kick / Stop PWM ── (next pass) ──▶ Ready

Ready
  │ (1) kick_enable == 1 && new request
  ▼
Take Kick Request
  │ (next pass)
  ▼
Wait for Spacing ──── (1) new request ───────────────────────────────▶ Take Kick Request
  │ (2) time since last pulse >= 500 ms
  ▼
Arm Kick
  │ (next pass)
  ▼
Wait for Kick ─────── (1) new request ───────────────────────────────▶ Renew Kick ── (next pass) ──▶ Wait for Kick
  │  └─────────────── (3) kick_assigned == 0 && time since request >= 2 s ──▶ Kick Timed Out ── (next pass) ──▶ Ready
  │ (2) HV >= 100 V && kick_assigned == 1
  ▼
Charge Hold ───────── (1) new request ───────────────────────────────▶ Renew Kick
  │ (2) GUARD: done == 0 && CHARGE low && kicker_idle
  ▼
Kick with PW Assigned
  │ (next pass)
  ▼
Ready
```

## States and their outputs (paste into the output blocks)

| Done | State | `kick_wants_chg_hold` | `armed` | `kicker action` | `event` | Also does | Lasts |
|---|---|---|---|---|---|---|---|
| [ ] | Ready | 0 | 0 | none | none | `kick_assigned = 0` | until a request |
| [ ] | Take Kick Request | 0 | 0 | none | none | `kick_assigned = 0`, `new request = 0`, take the new PW, restart the arm timer | one pass |
| [ ] | Wait for Spacing | 0 | 0 | none | none | — | until 500 ms |
| [ ] | Arm Kick | 0 | 1 | none | none | — (the beam may assign from now) | one pass |
| [ ] | Wait for Kick | 0 | 1 | none | none | — | until the ball / 2 s |
| [ ] | Renew Kick | 0 | 1 | none | none | `new request = 0`, take the new PW, restart the arm timer, `kick_assigned` kept (element 23) | one pass |
| [ ] | Charge Hold | 1 | 1 | none | none | — | until the GUARD |
| [ ] | Kick with PW Assigned | 1 | 0 | fire PW | `EV_KICK_FIRED` (PW, HV) | `kick_assigned = 0` | one pass |
| [ ] | Kick Timed Out | 0 | 0 | none | `EV_ARM_EXPIRED` (PW) | `kick_assigned = 0` | one pass |
| [ ] | De-arm Kick / Stop PWM | 0 | 0 | abort (pin low now, cuts a pulse in flight) | none | `kick_assigned = 0`, `new request = 0` | one pass |

Example output block (Charge Hold):
```
kick_wants_chg_hold = 1
armed = 1
kicker action = none
event = none
```

## Arrows (numbered = checked in that order)

| Done | From | # | Label | To |
|---|---|---|---|---|
| [ ] | ANY STATE (except De-arm Kick / Stop PWM, Ready) | 1 | `kick_enable == 0` | De-arm Kick / Stop PWM |
| [ ] | Ready | 1 | `kick_enable == 1 && new request` | Take Kick Request |
| [ ] | Take Kick Request | — | (next pass) | Wait for Spacing |
| [ ] | Wait for Spacing | 1 | `new request` | Take Kick Request |
| [ ] | Wait for Spacing | 2 | `time since last pulse >= KICK_MIN_INTERVAL_MS` (500 ms) | Arm Kick |
| [ ] | Arm Kick | — | (next pass) | Wait for Kick |
| [ ] | Wait for Kick | 1 | `new request` | Renew Kick |
| [ ] | Wait for Kick | 2 | `HV >= KICK_MIN_HV (100 V) && kick_assigned == 1` | Charge Hold |
| [ ] | Wait for Kick | 3 | `kick_assigned == 0 && time since request >= KICK_ARM_TIMEOUT_MS (2 s)` | Kick Timed Out |
| [ ] | Renew Kick | — | (next pass) | Wait for Kick |
| [ ] | Charge Hold | 1 | `new request` | Renew Kick |
| [ ] | Charge Hold | 2 | GUARD: `done == 0 && CHARGE low && kicker_idle` | Kick with PW Assigned |
| [ ] | Kick with PW Assigned | — | (next pass) | Ready |
| [ ] | Kick Timed Out | — | (next pass) | Ready |
| [ ] | De-arm Kick / Stop PWM | — | (next pass) | Ready |

## Why it works this way

- **Renew:** a repeat AUTOKICK while armed (Wait for Kick, Charge Hold) goes to Renew Kick: newest PW, timer
  restarted, `kick_assigned` kept, still armed. Before arming (Ready, Wait for Spacing) it is a fresh request. Kick
  decides this from its own state; the mode machine never reads `armed` (page 2).
- **One AUTOKICK = one take:** `command` is only there in the pass the AUTOKICK arrives, so Take in Command latches it
  once. A Pi spamming AUTOKICK just renews; it never makes a second kick.
- **Spacing:** the 500 ms gates the **arm**, not the fire (KCK-2). It counts from the last pulse of **any** machine
  (the kicker driver keeps the time), so a kick right after a damp's Initial Kick is spaced too.
- **Charge hold:** the mode machine copies `kick_wants_chg_hold` into `chg_hold_mode_ctrl` one pass late (it runs before Kick); the charger
  is still on in that pass, so no HV is lost. The GUARD's `CHARGE low` makes the fire wait for the real hold.
- **Renew during Charge Hold:** Renew Kick → Wait for Kick → Charge Hold drops the hold for about two passes. The
  charger can't start in that time (New Charge holds CHARGE low for 50 ms first).
- **AUTOKICK in the same pass as the GUARD:** `new request` is arrow 1, so it is taken first: one kick, newest PW, a
  few ms later. Never a second kick.
- PW range (100–5000 µs) is checked by the supervisor's CAN Receive, so the GUARD doesn't list it.

## Flowchart: Take in Command (every pass, before the state's arrows)

```
( Start ) ──▶ ◇ kick_enable == 1 && command == AUTOKICK? ◇ ── Yes ──▶ ▭ new request = 1, keep its PW ▭ ──▶ ( End )
                                    │ No
                                    ▼
                                 ( End )   (disabled, or not an AUTOKICK: ignore)
```

- [ ] Yes branch: the newest PW wins.
- [ ] No branch: a disabled Kick never keeps a request, so it can't arm one later that the Pi never meant for it.

## Flowchart: Assign Kick (run by the beam interrupt, page 6)

```
( Beam interrupt ) ──▶ ◇ beam_on && armed == 1? ◇ ── Yes ──▶ ▭ kick_assigned = 1 ▭ ──▶ ( End )
                                   │ No
                                   ▼
                                ( End )
```

- [ ] `kick_assigned` stays set (latched) until a state sets it to 0 (KCK-2).
