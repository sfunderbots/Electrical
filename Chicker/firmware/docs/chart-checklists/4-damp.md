# Page 4: Damp machine

Every step of a damp: the Initial Kick, the damping PWM, its renews, and a kick during the damp (with its own charge
hold). Runs only while the mode machine is in Damp Mode (`damp_enable == 1`). Run order each pass:
supervisor → mode → kick → **damp** → charge.

**How to read this page (same rules as the mode and kick pages):**
- Every state lists **every** output, and the value holds for as long as the machine is in that state.
- A one-time action (fire, start/stop the PWM, send an event) sits in a **one-pass state**: its arrow out has no label,
  so it is taken on the next pass.
- Arrows out of a state are checked in the numbered order; the first true one is taken (one arrow per pass).
- A one-time action followed by a wait is two states: the action (one pass), then a wait state with no action
  (Initial Kick → Wait for Settle, Stop PWM → Wait After Stop). The wait is timed from the action, so the split adds
  no delay.

## Legend box

- [ ] **Inputs:**
  - `damp_enable` (mode machine): 1 = run, and take a DAMP or AUTOKICK
  - `command` (mode machine, passed through; one per pass, `none` otherwise): Damp takes DAMP + settings (freq,
    duty, timeout, Initial Kick PW) or AUTOKICK + PW
  - `HV` (cap voltage), `done` (LT3750 DONE pin), `CHARGE low` (charge pin)
  - `kicker_idle`, `last pulse time` (kicker driver: any pulse, kick or damp)
  - `kick_assigned` (Assign Kick flowchart below: the ball broke the beam while armed)
- [ ] **Outputs:**
  - `damp_wants_chg_hold` (to the mode machine): 1 = please hold the charger, keep the caps
  - `armed` (to Assign Kick): 1 = the beam may assign a kick during the damp
  - `kicker action` (to the kicker driver): none / fire PW / start PWM / set duty / renew PWM / fire PW replacing
    the PWM / stop PWM / abort
  - `event` (to the supervisor's CAN Send): none / `EV_KICK_FIRED` / `EV_DAMP_DONE` (Kick with PW Assigned sends both)
- [ ] **Variables** (kept by this machine, changed only where a state says so):
  - `new damp request`, `new kick request`: latched by Take in Command. Each stays set until a state takes it
    (Take Damp Request / Renew Damp, Arm Kick in Damp) or De-arm Kick / Stop PWM clears it.
  - `kick queued`: set by Arm Kick in Damp, cleared by Ready and by every state that fires or ends the damp. The loop
    states output
    `armed = kick queued`, so a queued kick survives the 25 ms duty updates and the renews (element 17). The other
    way would be a second copy of the whole loop for "kick queued".
  - the settings, the kick PW, the damp timer, the Initial Kick time, the PWM stop time, the HV-adjustment timer,
    the start HV.

## Diagram

```
ANY STATE 1 (except De-arm Kick / Stop PWM, Ready) ── damp_enable == 0 ──▶ De-arm Kick / Stop PWM ── (next pass) ──▶ Ready

Ready
  │ (1) damp_enable == 1 && new damp request
  ▼
Take Damp Request ◀───── (1) new damp request ───── from Wait for Spacing and HV, Charge Hold, Wait for Settle,
  │ (next pass)                                     Recharge for Kick, Kick Charge Hold (a new damp starts over)
  ▼
Wait for Spacing and HV
  │ (2) time since last pulse >= 500 ms && HV >= 180 V
  ▼
Charge Hold
  │ (2) GUARD: done == 0 && CHARGE low && kicker_idle
  ▼
Initial Kick
  │ (next pass)
  ▼
Wait for Settle
  │ (2) time since Initial Kick >= 4 ms && kicker_idle
  ▼
Start Damping PWM
  │ (next pass)
  ▼
┌─────────────────────────── damp loop: armed = kick queued ───────────────────────────┐
│ Wait ── (1) new damp request ──────────▶ Renew Damp ── (next pass) ──▶ Wait            │
│   │ ─── (2) new kick request ──────────▶ Arm Kick in Damp ── (next pass) ──▶ Wait      │
│   │ ─── (6) 25 ms since HV adjustment ─▶ HV Adjustment ── (next pass) ──▶ Set Duty     │
│   │                                       Set Duty ── (next pass) ──▶ Wait             │
└───┼───────────────────────────────────────────────────────────────────────────────────┘
    ├── (3) kick_assigned == 1 && HV >= 100 V && done == 0 && CHARGE low ──▶ Kick with PW Assigned ── (next pass) ──▶ Ready
    ├── (4) kick_assigned == 1 && HV < 100 V ──▶ Stop PWM
    │                                              │ (next pass)
    │                                              ▼
    │                                            Wait After Stop
    │                                              │ (1) time since PWM stopped >= 50 ms
    │                                              ▼
    │                                            Recharge for Kick
    │                                              │ (2) HV >= 100 V
    │                                              ▼
    │                                            Kick Charge Hold
    │                                              │ (2) GUARD: done == 0 && CHARGE low && kicker_idle
    │                                              ▼
    │                                            Kick after Recharge ── (next pass) ──▶ Ready
    └── (5) time since last DAMP >= timeout || time since Initial Kick >= 6 s ──▶ Damp Done ── (next pass) ──▶ Ready
```

## States and their outputs (paste into the output blocks)

| Done | State | `damp_wants_chg_hold` | `armed` | `kicker action` | `event` | Also does | Lasts |
|---|---|---|---|---|---|---|---|
| [ ] | Ready | 0 | 0 | none | none | `kick_assigned = 0`, `kick queued = 0` | until a request |
| [ ] | Take Damp Request | 0 | 0 | none | none | `kick_assigned = 0`, `new damp request = 0`, take the settings | one pass |
| [ ] | Wait for Spacing and HV | 0 | 0 | none | none | — | until 500 ms and 180 V |
| [ ] | Charge Hold | 1 | 0 | none | none | — | until the GUARD |
| [ ] | Initial Kick | 1 | 0 | fire the Initial Kick PW (800 µs) | none | note the Initial Kick time | one pass |
| [ ] | Wait for Settle | 1 | 0 | none | none | — | until 4 ms after the Initial Kick |
| [ ] | Start Damping PWM | 1 | 0 | start PWM (freq, duty corrected for HV) | none | restart the damp timer and the HV-adjustment timer, store the start HV | one pass |
| [ ] | Wait | 1 | `kick queued` | none (the PWM keeps running) | none | — | until an arrow |
| [ ] | HV Adjustment | 1 | `kick queued` | none | none | compute the new duty from HV and hold time, restart the HV-adjustment timer | one pass |
| [ ] | Set Duty | 1 | `kick queued` | set duty | none | — | one pass |
| [ ] | Renew Damp | 1 | `kick queued` | renew PWM (settings kept, no new Initial Kick) | none | `new damp request = 0`, restart the damp timer | one pass |
| [ ] | Arm Kick in Damp | 1 | 1 | none | none | `new kick request = 0`, take the PW, `kick_assigned = 0`, `kick queued = 1` | one pass |
| [ ] | Kick with PW Assigned | 1 | 0 | fire PW replacing the PWM (same PIO step) | `EV_KICK_FIRED`, `EV_DAMP_DONE` | `kick_assigned = 0`, `kick queued = 0` | one pass |
| [ ] | Stop PWM | 1 | 1 | stop PWM | `EV_DAMP_DONE` | note the PWM stop time (the kick stays assigned) | one pass |
| [ ] | Wait After Stop | 1 | 1 | none | none | — | until 50 ms after the PWM stopped |
| [ ] | Recharge for Kick | 0 | 1 | none | none | — | until 100 V |
| [ ] | Kick Charge Hold | 1 | 1 | none | none | — | until the GUARD |
| [ ] | Kick after Recharge | 1 | 0 | fire PW | `EV_KICK_FIRED` | `kick_assigned = 0`, `kick queued = 0` | one pass |
| [ ] | Damp Done | 0 | 0 | stop PWM | `EV_DAMP_DONE` | `kick_assigned = 0`, `kick queued = 0` | one pass |
| [ ] | De-arm Kick / Stop PWM | 0 | 0 | abort (pin low now, cuts a pulse in flight) | none | `kick_assigned = 0`, `kick queued = 0`, both new requests = 0 | one pass |

## Arrows (numbered = checked in that order)

| Done | From | # | Label | To |
|---|---|---|---|---|
| [ ] | ANY STATE (except De-arm Kick / Stop PWM, Ready) | 1 | `damp_enable == 0` | De-arm Kick / Stop PWM |
| [ ] | Ready | 1 | `damp_enable == 1 && new damp request` | Take Damp Request |
| [ ] | Take Damp Request | — | (next pass) | Wait for Spacing and HV |
| [ ] | Wait for Spacing and HV | 1 | `new damp request` | Take Damp Request |
| [ ] | Wait for Spacing and HV | 2 | `time since last pulse >= 500 ms && HV >= DAMP_MIN_HV (180 V)` | Charge Hold |
| [ ] | Charge Hold | 1 | `new damp request` | Take Damp Request |
| [ ] | Charge Hold | 2 | GUARD: `done == 0 && CHARGE low && kicker_idle` | Initial Kick |
| [ ] | Initial Kick | — | (next pass) | Wait for Settle |
| [ ] | Wait for Settle | 1 | `new damp request` | Take Damp Request |
| [ ] | Wait for Settle | 2 | `time since Initial Kick >= DAMP_SETTLE_US (5 × PW = 4 ms) && kicker_idle` | Start Damping PWM |
| [ ] | Start Damping PWM | — | (next pass) | Wait |
| [ ] | Wait | 1 | `new damp request` | Renew Damp |
| [ ] | Wait | 2 | `new kick request` | Arm Kick in Damp |
| [ ] | Wait | 3 | `kick_assigned == 1 && HV >= 100 V && done == 0 && CHARGE low` | Kick with PW Assigned |
| [ ] | Wait | 4 | `kick_assigned == 1 && HV < 100 V` | Stop PWM |
| [ ] | Wait | 5 | `time since last DAMP >= timeout \|\| time since Initial Kick >= DAMP_MAX_TOTAL_MS (6 s)` | Damp Done |
| [ ] | Wait | 6 | `time since HV adjustment >= DAMP_ADJUST_PERIOD_MS (25 ms)` | HV Adjustment |
| [ ] | HV Adjustment | — | (next pass) | Set Duty |
| [ ] | Set Duty | — | (next pass) | Wait |
| [ ] | Renew Damp | — | (next pass) | Wait |
| [ ] | Arm Kick in Damp | — | (next pass) | Wait |
| [ ] | Kick with PW Assigned | — | (next pass) | Ready |
| [ ] | Stop PWM | — | (next pass) | Wait After Stop |
| [ ] | Wait After Stop | 1 | `time since PWM stopped >= 50 ms` | Recharge for Kick |
| [ ] | Recharge for Kick | 1 | `new damp request` | Take Damp Request |
| [ ] | Recharge for Kick | 2 | `HV >= 100 V` | Kick Charge Hold |
| [ ] | Kick Charge Hold | 1 | `new damp request` | Take Damp Request |
| [ ] | Kick Charge Hold | 2 | GUARD: `done == 0 && CHARGE low && kicker_idle` | Kick after Recharge |
| [ ] | Kick after Recharge | — | (next pass) | Ready |
| [ ] | Damp Done | — | (next pass) | Ready |
| [ ] | De-arm Kick / Stop PWM | — | (next pass) | Ready |

## Why it works this way

- **Requests wait for a waiting state.** Only the waiting states check requests (Ready, Wait for Spacing and HV,
  Charge Hold, Wait for Settle, Wait, Recharge for Kick, Kick Charge Hold). The one-pass states (Initial Kick,
  HV Adjustment, Set Duty, Renew Damp, Arm Kick in Damp, Stop PWM) leave a request latched; the next waiting state
  takes it. Wait After Stop doesn't check: it lasts only 50 ms, and Recharge for Kick takes it after.
- **A kick request only reaches Damp while the PWM runs.** The mode machine stays in Damp Mode for an AUTOKICK only
  when `pwm_running` (page 2). An AUTOKICK before the PWM starts (Charge Hold, Initial Kick, Wait for Settle) or after it
  stops (Wait After Stop, the low-bank recharge) sends the mode machine to Autokick Mode instead: `damp_enable` drops and this machine goes through De-arm Kick / Stop PWM.
- **Renew:** a repeat DAMP in the loop goes to Renew Damp (timer restarted, same settings, no new Initial Kick).
  Before the PWM starts, a repeat DAMP starts over at Take Damp Request.
- **Kick during the damp, enough HV:** the kick replaces the PWM in the same PIO step, so the ball is never let go.
- **Kick during the damp, low HV:** Stop PWM, wait 50 ms (Wait After Stop), release the hold (Recharge for Kick) until 100 V, hold
  again, then fire. `armed` stays 1 the whole way, so the kick stays assigned.
- No 2 s arm timeout for a kick during a damp (element 22): the damp's own timeout ends it.
- CAUTION (DMP-5): the held-out plunger may block the beam during a damp. Test on the bench.

## Flowchart: Take in Command (every pass, before the state's arrows)

```
( Start ) ──▶ ◇ damp_enable == 1? ◇ ── No ──▶ ( End )   (disabled: ignore)
                     │ Yes
                     ▼
              ◇ command? ◇ ── DAMP ─────▶ ▭ new damp request = 1, keep the settings ▭ ──▶ ( End )
                     │ ──── AUTOKICK ──▶ ▭ new kick request = 1, keep its PW ▭ ──────────▶ ( End )
                     │ else (none, IDLE, CHARGE)
                     ▼
                  ( End )   (ignore)
```

- [ ] DAMP branch.
- [ ] AUTOKICK branch: only happens while the PWM holds the ball, otherwise the mode machine is in Autokick Mode and
  `damp_enable == 0`.
- [ ] Else branch: ignore. The mode machine passes `command` through and decides who takes it with `damp_enable`
  (page 2).

## Flowchart: Assign Kick (run by the beam interrupt, page 6)

```
( Beam interrupt ) ──▶ ◇ beam_on && armed == 1? ◇ ── Yes ──▶ ▭ kick_assigned = 1 ▭ ──▶ ( End )
                                   │ No
                                   ▼
                                ( End )
```

- [ ] The damp's own `kick_assigned`, latched until a state sets it to 0.
