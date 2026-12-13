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
  - `HV` (cap voltage), `done` (LT3750 DONE pin)
  - `last pulse time` (kicker driver: any pulse, kick or damp)
  - `beam_on` (Break-beam, page 6; read by Assign Kick below)
- [ ] **Outputs:**
  - `damp_wants_chg_hold` (to the mode machine): 1 = please hold the charger, keep the caps
  - `armed` (to the supervisor: `FL_ARMED` in STATUS): 1 = the beam may assign a kick during the damp. Assign Kick
    below reads it too.
  - `kicker_action` (to the kicker driver): none / fire PW / start PWM / set duty / renew PWM / fire PW replacing
    the PWM / stop PWM / abort
  - `event` (to the supervisor's CAN Send): none / `EV_KICK_FIRED` / `EV_DAMP_DONE` (Kick with PW Assigned sends both)

## Diagram

```
ANY STATE 1 (except De-arm Kick / Stop PWM, Ready) ── damp_enable == 0 ──▶ De-arm Kick / Stop PWM ── (next pass) ──▶ Ready

Ready
  │ (1) damp_enable == 1 && new_damp_request
  ▼
Take Damp Request ◀───── (1) new_damp_request ───── from Wait for Spacing and HV, Charge Hold, Wait for Settle,
  │ (next pass)                                     Recharge for Kick, Kick Charge Hold (a new damp starts over)
  ▼
Wait for Spacing and HV
  │ (2) time since last pulse >= 500 ms && HV >= 180 V
  ▼
Charge Hold
  │ (2) GUARD: done == 0
  ▼
Initial Kick
  │ (next pass)
  ▼
Wait for Settle
  │ (2) initial_kick_timer >= 4 ms
  ▼
Start Damping PWM
  │ (next pass)
  ▼
┌─────────────────────────── damp loop: armed = kick_queued ───────────────────────────┐
│ Wait ── (1) new_damp_request ──────────▶ Renew Damp ── (next pass) ──▶ Wait            │
│   │ ─── (2) new_kick_request ──────────▶ Arm Kick in Damp ── (next pass) ──▶ Wait      │
│   │ ─── (6) hv_adjust_timer >= 25 ms ──▶ HV Adjustment ── (next pass) ──▶ Set Duty     │
│   │                                       Set Duty ── (next pass) ──▶ Wait             │
└───┼───────────────────────────────────────────────────────────────────────────────────┘
    ├── (3) kick_assigned == 1 && HV >= 100 V && done == 0 ──▶ Kick with PW Assigned ── (next pass) ──▶ Ready
    ├── (4) kick_assigned == 1 && HV < 100 V ──▶ Stop PWM
    │                                              │ (next pass)
    │                                              ▼
    │                                            Wait After Stop
    │                                              │ (1) pwm_stop_timer >= 50 ms
    │                                              ▼
    │                                            Recharge for Kick
    │                                              │ (2) HV >= 100 V
    │                                              ▼
    │                                            Kick Charge Hold
    │                                              │ (2) GUARD: done == 0
    │                                              ▼
    │                                            Kick after Recharge ── (next pass) ──▶ Ready
    └── (5) damp_timer >= timeout || initial_kick_timer >= 6 s ──▶ Damp Done ── (next pass) ──▶ Ready
```

## States and their outputs (paste into the output blocks)

| Done | State | `damp_wants_chg_hold` | `armed` | `kicker_action` | `event` | Also does | Lasts |
|---|---|---|---|---|---|---|---|
| [ ] | Ready | 0 | 0 | none | none | — | until a request |
| [ ] | Take Damp Request | 0 | 0 | none | none | `kick_assigned = 0`, `kick_queued = 0`, `new_damp_request = 0`, `damp_settings = new_damp_settings` | one pass |
| [ ] | Wait for Spacing and HV | 0 | 0 | none | none | — | until 500 ms and 180 V |
| [ ] | Charge Hold | 1 | 0 | none | none | — | until the GUARD |
| [ ] | Initial Kick | 1 | 0 | fire the Initial Kick PW (800 µs) | none | restart `initial_kick_timer` | one pass |
| [ ] | Wait for Settle | 1 | 0 | none | none | — | until 4 ms after the Initial Kick |
| [ ] | Start Damping PWM | 1 | 0 | start PWM (freq, duty corrected for HV) | none | restart `damp_timer` and `hv_adjust_timer`, `start_HV = HV` | one pass |
| [ ] | Wait | 1 | `kick_queued` | none (the PWM keeps running) | none | — | until an arrow |
| [ ] | HV Adjustment | 1 | `kick_queued` | none | none | `new_duty` from `damp_settings` duty, `start_HV`, HV and hold time, restart `hv_adjust_timer` | one pass |
| [ ] | Set Duty | 1 | `kick_queued` | set duty (`new_duty`) | none | — | one pass |
| [ ] | Renew Damp | 1 | `kick_queued` | renew PWM (settings kept, no new Initial Kick) | none | `new_damp_request = 0`, restart `damp_timer` | one pass |
| [ ] | Arm Kick in Damp | 1 | 1 | none | none | `new_kick_request = 0`, `kick_assigned = 0`, `kick_queued = 1` | one pass |
| [ ] | Kick with PW Assigned | 1 | 0 | fire PW replacing the PWM (same PIO step) | `EV_KICK_FIRED`, `EV_DAMP_DONE` | — | one pass |
| [ ] | Stop PWM | 1 | 1 | stop PWM | `EV_DAMP_DONE` | restart `pwm_stop_timer` (the kick stays assigned) | one pass |
| [ ] | Wait After Stop | 1 | 1 | none | none | — | until 50 ms after the PWM stopped |
| [ ] | Recharge for Kick | 0 | 1 | none | none | — | until 100 V |
| [ ] | Kick Charge Hold | 1 | 1 | none | none | — | until the GUARD |
| [ ] | Kick after Recharge | 1 | 0 | fire PW | `EV_KICK_FIRED` | — | one pass |
| [ ] | Damp Done | 0 | 0 | stop PWM | `EV_DAMP_DONE` | — | one pass |
| [ ] | De-arm Kick / Stop PWM | 0 | 0 | abort (pin low now, cuts a pulse in flight) | none | `new_damp_request = 0`, `new_kick_request = 0` | one pass |

## State boxes for the drawing (short form)

In each state box: ▱ outputs ▱ (they leave the sheet; each one is 0 / none unless the box lists it), then
(variables) in brackets (kept by this machine; each one keeps its value unless the box sets it). Put this rule in
the legend.

| Done | State | ▱ Outputs | (Variables) |
|---|---|---|---|
| [ ] | Ready | — | — |
| [ ] | Take Damp Request | — | (`kick_assigned = 0`, `kick_queued = 0`, `new_damp_request = 0`, `damp_settings = new_damp_settings`) |
| [ ] | Wait for Spacing and HV | — | — |
| [ ] | Charge Hold | `damp_wants_chg_hold = 1` | — |
| [ ] | Initial Kick | `damp_wants_chg_hold = 1`, `kicker_action = fire Initial Kick PW` | (restart `initial_kick_timer`) |
| [ ] | Wait for Settle | `damp_wants_chg_hold = 1` | — |
| [ ] | Start Damping PWM | `damp_wants_chg_hold = 1`, `kicker_action = start PWM` | (restart `damp_timer` and `hv_adjust_timer`, `start_HV = HV`) |
| [ ] | Wait | `damp_wants_chg_hold = 1`, `armed = kick_queued` | — |
| [ ] | HV Adjustment | `damp_wants_chg_hold = 1`, `armed = kick_queued` | (compute `new_duty`, restart `hv_adjust_timer`) |
| [ ] | Set Duty | `damp_wants_chg_hold = 1`, `armed = kick_queued`, `kicker_action = set duty` to `new_duty` | — |
| [ ] | Renew Damp | `damp_wants_chg_hold = 1`, `armed = kick_queued`, `kicker_action = renew PWM` | (`new_damp_request = 0`, restart `damp_timer`) |
| [ ] | Arm Kick in Damp | `damp_wants_chg_hold = 1`, `armed = 1` | (`new_kick_request = 0`, `kick_assigned = 0`, `kick_queued = 1`) |
| [ ] | Kick with PW Assigned | `damp_wants_chg_hold = 1`, `kicker_action = fire PW replacing the PWM`, `event = EV_KICK_FIRED, EV_DAMP_DONE` | — |
| [ ] | Stop PWM | `damp_wants_chg_hold = 1`, `armed = 1`, `kicker_action = stop PWM`, `event = EV_DAMP_DONE` | (restart `pwm_stop_timer`) |
| [ ] | Wait After Stop | `damp_wants_chg_hold = 1`, `armed = 1` | — |
| [ ] | Recharge for Kick | `armed = 1` | — |
| [ ] | Kick Charge Hold | `damp_wants_chg_hold = 1`, `armed = 1` | — |
| [ ] | Kick after Recharge | `damp_wants_chg_hold = 1`, `kicker_action = fire PW`, `event = EV_KICK_FIRED` | — |
| [ ] | Damp Done | `kicker_action = stop PWM`, `event = EV_DAMP_DONE` | — |
| [ ] | De-arm Kick / Stop PWM | `kicker_action = abort` | (`new_damp_request = 0`, `new_kick_request = 0`) |

## Arrows (numbered = checked in that order)

| Done | From | # | Label | To |
|---|---|---|---|---|
| [ ] | ANY STATE (except De-arm Kick / Stop PWM, Ready) | 1 | `damp_enable == 0` | De-arm Kick / Stop PWM |
| [ ] | Ready | 1 | `damp_enable == 1 && new_damp_request` | Take Damp Request |
| [ ] | Take Damp Request | — | (next pass) | Wait for Spacing and HV |
| [ ] | Wait for Spacing and HV | 1 | `new_damp_request` | Take Damp Request |
| [ ] | Wait for Spacing and HV | 2 | `time since last pulse >= 500 ms && HV >= DAMP_MIN_HV (180 V)` | Charge Hold |
| [ ] | Charge Hold | 1 | `new_damp_request` | Take Damp Request |
| [ ] | Charge Hold | 2 | GUARD: `done == 0` | Initial Kick |
| [ ] | Initial Kick | — | (next pass) | Wait for Settle |
| [ ] | Wait for Settle | 1 | `new_damp_request` | Take Damp Request |
| [ ] | Wait for Settle | 2 | `initial_kick_timer >= DAMP_SETTLE_US (5 × PW = 4 ms)` | Start Damping PWM |
| [ ] | Start Damping PWM | — | (next pass) | Wait |
| [ ] | Wait | 1 | `new_damp_request` | Renew Damp |
| [ ] | Wait | 2 | `new_kick_request` | Arm Kick in Damp |
| [ ] | Wait | 3 | `kick_assigned == 1 && HV >= 100 V && done == 0` | Kick with PW Assigned |
| [ ] | Wait | 4 | `kick_assigned == 1 && HV < 100 V` | Stop PWM |
| [ ] | Wait | 5 | `damp_timer >= timeout \|\| initial_kick_timer >= DAMP_MAX_TOTAL_MS (6 s)` | Damp Done |
| [ ] | Wait | 6 | `hv_adjust_timer >= DAMP_ADJUST_PERIOD_MS (25 ms)` | HV Adjustment |
| [ ] | HV Adjustment | — | (next pass) | Set Duty |
| [ ] | Set Duty | — | (next pass) | Wait |
| [ ] | Renew Damp | — | (next pass) | Wait |
| [ ] | Arm Kick in Damp | — | (next pass) | Wait |
| [ ] | Kick with PW Assigned | — | (next pass) | Ready |
| [ ] | Stop PWM | — | (next pass) | Wait After Stop |
| [ ] | Wait After Stop | 1 | `pwm_stop_timer >= 50 ms` | Recharge for Kick |
| [ ] | Recharge for Kick | 1 | `new_damp_request` | Take Damp Request |
| [ ] | Recharge for Kick | 2 | `HV >= 100 V` | Kick Charge Hold |
| [ ] | Kick Charge Hold | 1 | `new_damp_request` | Take Damp Request |
| [ ] | Kick Charge Hold | 2 | GUARD: `done == 0` | Kick after Recharge |
| [ ] | Kick after Recharge | — | (next pass) | Ready |
| [ ] | Damp Done | — | (next pass) | Ready |
| [ ] | De-arm Kick / Stop PWM | — | (next pass) | Ready |

## Why it works this way

- **Settings are capped, not rejected** (Take in Command): freq 1–40 kHz, duty 0.5–95 %, timeout up to 5 s, Initial
  Kick PW and kick PW 100–5000 µs. A DAMP or AUTOKICK outside them still runs, at the nearest limit.
- **`kick_assigned` and `kick_queued` are cleared only where a new damp or a new kick starts** (Take Damp Request,
  Arm Kick in Damp): every damp loop starts with Take Damp Request, so a clear anywhere else does nothing.
- **`armed = kick_queued` in the loop states:** a queued kick survives the 25 ms duty updates and the renews
  (element 17). The other way would be a second copy of the whole loop.
- **Renew Damp keeps `damp_settings`:** a repeat DAMP only restarts `damp_timer`, so Take in Command keeps the new
  settings apart (`new_damp_settings`) until Take Damp Request takes them.
- **One `kick_PW`:** Take in Command writes it straight away; `new_kick_request` (arrow 2 of Wait) arms it.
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
              ◇ command? ◇ ── DAMP ─────▶ ▭ new_damp_request = 1, new_damp_settings = its settings, capped ▭ ──▶ ( End )
                     │ ──── AUTOKICK ──▶ ▭ new_kick_request = 1, kick_PW = its PW capped ▭ ────────────────────▶ ( End )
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
