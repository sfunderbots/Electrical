# Page 4 (alternative, not built): Damp machine, kick fires when asked

**Kept as a fallback, not the plan.** Page 4 (`4-damp.md`) arms the kick and waits for the beam. This version
fires as soon as the AUTOKICK arrives during a damp, without the beam. Use it if the beam turns out not to work
during a damp. In the code, a constant picks the version (`DAMP_KICK_WAITS_FOR_BEAM`, 1 = page 4, 0 = this page).
Saved as it stood on 2026-12-13.

Every step of a damp: the Initial Kick, the damping PWM, its renews, and a kick during the damp (with its own charge
hold). A kick during a damp fires as soon as the AUTOKICK arrives; the beam is not used here (see "Why": DMP-5).
The beam version is page 4 (`4-damp.md`). Runs only while the mode machine is in Damp Mode (`damp_enable == 1`). Run order each pass:
supervisor → mode → kick → **damp** → charge.

**How to read this page (same rules as the mode and kick pages):**
- Every state lists **every** output, and the value holds for as long as the machine is in that state.
- A one-time action (fire, start/stop the PWM, send an event) sits in a **one-pass state**: its arrow out has no label,
  so it is taken on the next pass.
- Arrows out of a state are checked in the numbered order; the first true one is taken (one arrow per pass).
- A one-time action followed by a wait is two states: the action (one pass), then a wait state with no action
  (Initial Kick → Wait for Settle, Stop PWM → Coil Off Wait). The wait is timed from the action, so the split adds
  no delay.

## Legend box

- [ ] **Inputs:**
  - `damp_enable` (mode machine): 1 = run, and take a DAMP or AUTOKICK
  - `command` (mode machine, passed through; one per pass, `none` otherwise): Damp takes DAMP + settings (freq,
    duty, timeout, Initial Kick PW) or AUTOKICK + PW
  - `HV` (cap voltage), `done` (LT3750 DONE pin)
  - `last pulse time` (kicker driver: any pulse, kick or damp)
- [ ] **Outputs:**
  - `damp_wants_chg_hold` (to the mode machine): 1 = please hold the charger, keep the caps
  - `armed` (to the supervisor: `FL_ARMED` in STATUS): 1 = a kick asked for during the damp is on its way (from
    Stop PWM to the fire)
  - `kicker_action` (to the kicker driver): none / fire PW / start PWM / set duty / renew PWM / stop PWM / abort
  - `event` (to the supervisor's CAN Send): none / `EV_KICK_FIRED` / `EV_DAMP_DONE`

## Diagram

Start: De-arm Damp (it waits there until Damp Mode enables Damp).

**Enable and disable**

```
ANY STATE 1 (except Abort Damp, De-arm Damp)
  │ damp_enable == 0
  ▼
Abort Damp
  │ (next pass)
  ▼
De-arm Damp ◀── (next pass) ── Kick with PW Assigned, Damp Done
  │ (new_kick_request = 0)
  │ (1) damp_enable == 1
  ▼
Ready
```

**Starting a damp** (a DAMP here is a renew: Renew Command takes it, and Wait's Renew Damp passes it on)

```
Ready
  │ (1) new_damp_request
  ▼
Wait for Spacing and HV (new_damp_request = 0)
  │ (1) time since last pulse >= 500 ms && HV >= 180 V
  ▼
Charge Hold
  │ (1) done == 0
  ▼
Initial Kick
  │ (next pass)
  ▼
Wait for Settle
  │ (1) initial_kick_timer >= 4 ms
  ▼
Start Damping PWM
  │ (next pass)
  ▼
Wait (the damp loop)
```

**The damp loop**

**A kick during the damp:** an AUTOKICK → the Renew Command box sets `new_kick_request = 1` and `kick_PW` → Wait
kicks: arrow (2) stops the PWM first, then fires (recharging first if the bank is under 100 V). No arming, no
beam.

Each branch: the condition, then the path it takes. Every arrow after Renew Damp, Kick with PW Assigned, Damp
Done, HV Adjustment and Set Duty is "next pass".

```
Wait
  │
  ├─ (1) new_damp_request
  │        ──▶ Renew Damp ──▶ Wait
  │
  ├─ (2) new_kick_request == 1
  │        ──▶ Stop PWM (the kick, below)
  │
  ├─ (3) damp_timer >= timeout || HV <= 30 V
  │        ──▶ Damp Done ──▶ De-arm Damp
  │
  └─ (4) hv_adjust_timer >= 25 ms
           ──▶ HV Adjustment ──▶ Set Duty ──▶ Wait
```

**The kick** (a kick was asked for; the PWM stops first, at any HV)

```
Stop PWM
  │ (next pass)
  ▼
Coil Off Wait
  │
  ├─ (1) pwm_stop_timer >= 50 ms && HV >= 100 V && done == 0,
  │      then GUARD: PW capped to 100–5000 µs
  │        ──▶ Kick with PW Assigned ──▶ De-arm Damp
  │
  └─ (2) pwm_stop_timer >= 50 ms && HV < 100 V
           ──▶ Recharge for Kick
                 │ (1) HV >= 100 V
                 ▼
               Kick Charge Hold
                 │ (1) done == 0, then GUARD: PW capped to 100–5000 µs
                 ▼
               Kick with PW Assigned ──▶ De-arm Damp
```

## States and their outputs (paste into the output blocks)

| Done | State | `damp_wants_chg_hold` | `armed` | `kicker_action` | `event` | Also does | Lasts |
|---|---|---|---|---|---|---|---|
| [ ] | Ready | 0 | 0 | none | none | — | until a request |
| [ ] | Wait for Spacing and HV | 0 | 0 | none | none | `new_damp_request = 0` (the damp is starting) | until 500 ms and 180 V |
| [ ] | Charge Hold | 1 | 0 | none | none | — | until done == 0 |
| [ ] | Initial Kick | 1 | 0 | fire the Initial Kick PW (800 µs) | none | restart `initial_kick_timer` | one pass |
| [ ] | Wait for Settle | 1 | 0 | none | none | — | until 4 ms after the Initial Kick |
| [ ] | Start Damping PWM | 1 | 0 | start PWM (freq, duty corrected for HV) | none | restart `damp_timer` and `hv_adjust_timer`, `start_HV = HV` | one pass |
| [ ] | Wait | 1 | 0 | none (the PWM keeps running) | none | — | until an arrow |
| [ ] | HV Adjustment | 1 | 0 | none | none | `new_duty` from `damp_settings` duty, `start_HV`, HV and hold time, restart `hv_adjust_timer` | one pass |
| [ ] | Set Duty | 1 | 0 | set duty (`new_duty`) | none | — | one pass |
| [ ] | Renew Damp | 1 | 0 | renew PWM (no new Initial Kick) | none | `new_damp_request = 0` | one pass |
| [ ] | Stop PWM | 1 | 1 | stop PWM | `EV_DAMP_DONE` | restart `pwm_stop_timer` (the kick stays asked for) | one pass |
| [ ] | Coil Off Wait | 1 | 1 | none | none | — | until 50 ms after the PWM stopped |
| [ ] | Recharge for Kick | 0 | 1 | none | none | — | until 100 V |
| [ ] | Kick Charge Hold | 1 | 1 | none | none | — | until done == 0 |
| [ ] | Kick with PW Assigned | 1 | 1 | fire PW | `EV_KICK_FIRED` | `new_damp_request = 0` | one pass |
| [ ] | Damp Done | 0 | 0 | stop PWM | `EV_DAMP_DONE` | `new_damp_request = 0` | one pass |
| [ ] | Abort Damp | 0 | 0 | abort (pin low now, cuts a pulse in flight) | none | `new_damp_request = 0` (De-arm Damp clears `new_kick_request`) | one pass |
| [ ] | De-arm Damp | 0 | 0 | none | none | `new_kick_request = 0` | until `damp_enable == 1` (one pass after an ending) |

## State boxes for the drawing (short form)

In each state box: ▱ outputs ▱ (they leave the sheet; each one is 0 / none unless the box lists it), then
(variables) in brackets (kept by this machine; each one keeps its value unless the box sets it). Put this rule in
the legend.

| Done | State | ▱ Outputs | (Variables) |
|---|---|---|---|
| [ ] | Ready | — | — |
| [ ] | Wait for Spacing and HV | — | (`new_damp_request = 0`) |
| [ ] | Charge Hold | `damp_wants_chg_hold = 1` | — |
| [ ] | Initial Kick | `damp_wants_chg_hold = 1`, `kicker_action = fire Initial Kick PW` | (restart `initial_kick_timer`) |
| [ ] | Wait for Settle | `damp_wants_chg_hold = 1` | — |
| [ ] | Start Damping PWM | `damp_wants_chg_hold = 1`, `kicker_action = start PWM` | (restart `damp_timer` and `hv_adjust_timer`, `start_HV = HV`) |
| [ ] | Wait | `damp_wants_chg_hold = 1` | — |
| [ ] | HV Adjustment | `damp_wants_chg_hold = 1` | (compute `new_duty`, restart `hv_adjust_timer`) |
| [ ] | Set Duty | `damp_wants_chg_hold = 1`, `kicker_action = set duty` to `new_duty` | — |
| [ ] | Renew Damp | `damp_wants_chg_hold = 1`, `kicker_action = renew PWM` | (`new_damp_request = 0`) |
| [ ] | Stop PWM | `damp_wants_chg_hold = 1`, `armed = 1`, `kicker_action = stop PWM`, `event = EV_DAMP_DONE` | (restart `pwm_stop_timer`) |
| [ ] | Coil Off Wait | `damp_wants_chg_hold = 1`, `armed = 1` | — |
| [ ] | Recharge for Kick | `armed = 1` | — |
| [ ] | Kick Charge Hold | `damp_wants_chg_hold = 1`, `armed = 1` | — |
| [ ] | Kick with PW Assigned | `damp_wants_chg_hold = 1`, `armed = 1`, `kicker_action = fire PW`, `event = EV_KICK_FIRED` | (`new_damp_request = 0`) |
| [ ] | Damp Done | `kicker_action = stop PWM`, `event = EV_DAMP_DONE` | (`new_damp_request = 0`) |
| [ ] | Abort Damp | `kicker_action = abort` | (`new_damp_request = 0`) |
| [ ] | De-arm Damp | — | (`new_kick_request = 0`) |

## Arrows (numbered = checked in that order)

| Done | From | # | Label | To |
|---|---|---|---|---|
| [ ] | ANY STATE 1 (except Abort Damp, De-arm Damp) | 1 | `damp_enable == 0` | Abort Damp |
| [ ] | Ready | 1 | `new_damp_request` | Wait for Spacing and HV |
| [ ] | Wait for Spacing and HV | 1 | `time since last pulse >= 500 ms && HV >= DAMP_MIN_HV (180 V)` | Charge Hold |
| [ ] | Charge Hold | 1 | `done == 0` | Initial Kick |
| [ ] | Initial Kick | — | (next pass) | Wait for Settle |
| [ ] | Wait for Settle | 1 | `initial_kick_timer >= DAMP_SETTLE_US (5 × PW = 4 ms)` | Start Damping PWM |
| [ ] | Start Damping PWM | — | (next pass) | Wait |
| [ ] | Wait | 1 | `new_damp_request` | Renew Damp |
| [ ] | Wait | 2 | `new_kick_request == 1` | Stop PWM |
| [ ] | Wait | 3 | `damp_timer >= timeout \|\| HV <= DAMP_MIN_HOLD_HV (30 V, tune on the bench)` | Damp Done |
| [ ] | Wait | 4 | `hv_adjust_timer >= DAMP_ADJUST_PERIOD_MS (25 ms)` | HV Adjustment |
| [ ] | HV Adjustment | — | (next pass) | Set Duty |
| [ ] | Set Duty | — | (next pass) | Wait |
| [ ] | Renew Damp | — | (next pass) | Wait |
| [ ] | Stop PWM | — | (next pass) | Coil Off Wait |
| [ ] | Coil Off Wait | 1 | `pwm_stop_timer >= 50 ms && HV >= 100 V && done == 0`, then GUARD: PW capped to 100–5000 µs | Kick with PW Assigned |
| [ ] | Coil Off Wait | 2 | `pwm_stop_timer >= 50 ms && HV < 100 V` | Recharge for Kick |
| [ ] | Recharge for Kick | 1 | `HV >= 100 V` | Kick Charge Hold |
| [ ] | Kick Charge Hold | 1 | `done == 0`, then GUARD: PW capped to 100–5000 µs | Kick with PW Assigned |
| [ ] | Kick with PW Assigned | — | (next pass) | De-arm Damp |
| [ ] | Damp Done | — | (next pass) | De-arm Damp |
| [ ] | Abort Damp | — | (next pass) | De-arm Damp |
| [ ] | De-arm Damp | 1 | `damp_enable == 1` | Ready |

## Why it works this way

- **Settings are capped, not rejected** (Renew Command): freq 1–40 kHz, duty 0.5–95 %, timeout up to 5 s, Initial
  Kick PW and kick PW 100–5000 µs. A DAMP or AUTOKICK outside them still runs, at the nearest limit.
- **The kick fires when asked, not on the beam (DMP-5).** While the PWM holds the plunger out, the beam can't tell
  whether the ball is there, so a beam-assigned kick can't be trusted until we know the ball pushed the plunger back
  in. Until then an AUTOKICK during a damp kicks on the next pass. **Assumption:** the Pi sends that AUTOKICK only
  after the ball has hit the plunger, so the ball is there when it fires. The board doesn't check it. The beam version (arm, then wait for the beam)
  is page 4 (`4-damp.md`); a constant will pick between them in the code.
- **`new_kick_request` is cleared in De-arm Damp:** every kick during a damp ends there, and every damp starts
  there.
- **`new_damp_request` is cleared where the damp starts and where it ends.** Wait for Spacing and HV clears it, so the
  DAMP that started the damp isn't taken again as a renew. The endings (Kick with PW
  Assigned, Damp Done, Abort Damp) clear it, so a DAMP in a damp's last pass doesn't start a
  second damp, as Kick's `new_request`.
- **`armed` during a damp:** 0 in the loop (nothing is waiting on the beam), 1 from Stop PWM through Kick with PW
  Assigned, as on the Kick page.
- **A renew overwrites `damp_settings`:** Renew Command writes them straight away (a renew normally sends the
  same settings).
- **One `kick_PW`:** Renew Command writes it straight away and sets `new_kick_request`. No kick renew in a damp: the
  Pi sends AUTOKICK once.
- **Only Ready starts a damp. Anywhere else a DAMP is a renew**, as an AUTOKICK on the Kick page: the Renew Command
  box takes the settings and restarts `damp_timer` straight away. Before the PWM runs, the request waits latched
  until Wait, which passes it on in Renew Damp. During the kick the endings clear it. So a Pi that keeps
  sending DAMP never restarts a damp, never repeats the Initial Kick, and never drops a kick it asked for.
- **A kick request only reaches Damp while the PWM runs.** The mode machine stays in Damp Mode for an AUTOKICK only
  when `pwm_running` (page 2). An AUTOKICK before the PWM starts (Charge Hold, Initial Kick, Wait for Settle) or after it
  stops (Coil Off Wait, the low-bank recharge) sends the mode machine to Autokick Mode instead: `damp_enable` drops and this machine goes through Abort Damp.
- **Disabled = waiting in De-arm Damp**, as on the Kick page: ANY STATE 1 skips Abort Damp and De-arm Damp, so a
  disable sends one abort, never one every pass on the shared kicker pin.
- **Renew:** a repeat DAMP in the loop goes to Renew Damp (timer restarted, new settings, no new Initial Kick).
  Before the PWM starts, a repeat DAMP waits latched for Wait; it never starts the damp over.
- **One kick path, at any HV:** Stop PWM, wait 50 ms for the solenoid current to die down (Coil Off Wait), then Kick with PW Assigned. Under
  100 V it releases the hold first (Recharge for Kick) until 100 V, then holds again (Kick Charge
  Hold) before the fire. The PWM always stops before the
  fire, for safety, so the kicker has one fire action (fire PW). The 50 ms also delays a good-HV kick: tune it on
  the bench. `armed` is 1 the whole way, through the fire, as on the Kick page.
- **GUARD on both fire arrows** (Coil Off Wait (1), Kick Charge Hold (1)): `done == 0`, then the PW capped to 100–5000 µs, as on the Kick page.
- No arm timeout for a kick during a damp (element 22): it fires after Stop PWM, or after the low-HV recharge.
  Every AUTOKICK during a damp ends with EV_KICK_FIRED, unless Damp is aborted.
- **The damp ends on its timeout or a drained bank** (`HV <= 30 V`), not on a max hold. Below 30 V the hold doesn't
  work, and the IGBT shouldn't keep pulsing for nothing, so the damp ends even if the Pi keeps renewing;
  `EV_DAMP_DONE` carries the HV at the end. With a kick asked for, arrow (2) comes first, so the kick still happens
  (recharging first if HV < 100 V). 30 V is a placeholder: find on the bench the HV where the hold stops working.

## Flowchart: Renew Command (every pass, before the state's arrows)

```
( Start ) ──▶ ◇ damp_enable == 1? ◇ ── No ──▶ ( End )   (disabled: ignore)
                     │ Yes
                     ▼
              ◇ command? ◇ ── DAMP ─────▶ ▭ new_damp_request = 1, damp_settings = its settings, capped, restart damp_timer ▭ ──▶ ( End )
                     │ ──── AUTOKICK ──▶ ▭ new_kick_request = 1, kick_PW = its PW capped ▭ ────────────────────────────────────▶ ( End )
                     │ else (none, IDLE, CHARGE)
                     ▼
                  ( End )   (ignore)
```

- [ ] DAMP branch.
- [ ] AUTOKICK branch: only happens while the PWM holds the ball, otherwise the mode machine is in Autokick Mode and
  `damp_enable == 0`.
- [ ] Else branch: ignore. The mode machine passes `command` through and decides who takes it with `damp_enable`
  (page 2).

Damp has no Assign Kick flowchart: it doesn't use the beam (see page 4, `4-damp.md`, for the version that does).
