# Page 4: Damp machine

Code: `rp2040firmware/state_machines/damp_sm/` (built 2026-12-14).

Every step of a damp: the Initial Kick, the damping PWM, its renews, and a kick during the damp (with its own charge
hold). A kick during a damp is armed by the AUTOKICK and fires on the beam, as on the Kick page. The version that
fires without the beam is kept as a fallback in `../../chart-checklists/4-damp-kick-now.md`. Runs only while the mode machine is in Damp Mode (`damp_enable == 1`). Run order each pass:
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

- [x] **Inputs:**
  - `damp_enable` (mode machine): 1 = run, and take a DAMP or AUTOKICK
  - `command` (mode machine, passed through; one per pass, `none` otherwise): Damp takes DAMP + settings (freq,
    duty, timeout, Initial Kick PW) or AUTOKICK + PW
  - `HV` (cap voltage), `done` (LT3750 DONE pin)
  - `last pulse time` (kicker driver: any pulse, kick or damp; the PWM's last pulse is when it stopped)
  - `beam_on` (Break-beam, page 6; read by Assign Kick below)
- [x] **Outputs:**
  - `damp_wants_chg_hold` (to the mode machine): 1 = please hold the charger, keep the caps
  - `armed` (to the supervisor: `FL_ARMED` in STATUS): 1 = the beam may assign a kick during the damp. Assign Kick
    below reads it too. Each state sets it like any output: the loop states copy the latched variable
    (`armed = kick_armed`) in Wait, Renew Damp and HV Duty Adjustment. Arm Kick and the kick path output 1. The endings output 0, as Kick's Timeout and De-arm Kick.
  - `kicker_action` (to the kicker driver): none / fire PW / start PWM / set duty / renew PWM / stop PWM / abort
  - `event` (to the supervisor's CAN Send): none / `EV_KICK_FIRED` / `EV_DAMP_DONE` / `EV_ARM_EXPIRED`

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
De-arm Damp ◀── (next pass) ── Kick with PW Assigned, Arm Expired
  │ (kick_assigned = 0,        (and Damp Done when no kick asked for)
  │  new_kick_request = 0,
  │  kick_armed = 0,
  │  new_damp_request = 0)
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
  │ (1) time since last pulse >= 4 ms
  ▼
Start Damping PWM
  │ (next pass)
  ▼
Wait (the damp loop)
```

**The damp loop**

**Arming a kick during the damp:** an AUTOKICK → the Renew Command box sets `new_kick_request = 1` and `kick_PW` and
restarts `kick_blank_timer` → after 100 ms, Wait's arrow (2) → Arm Kick sets `(kick_armed = 1)` and outputs `armed = 1` → the beam can assign the ball
(`kick_assigned = 1`) → Wait's arrow (3) kicks. `kick_armed` stays 1 (latched) until De-arm Damp, and the loop states
output `armed = kick_armed`, so the loop keeps running while armed.

Each branch: the condition, then the path it takes. Every arrow after Renew Damp, Arm Kick, Kick with PW Assigned,
Arm Expired and HV Duty Adjustment is "next pass".

```
Wait
  │
  ├─ (1) new_damp_request
  │        ──▶ Renew Damp ──▶ Wait
  │
  ├─ (2) new_kick_request == 1 && kick_blank_timer >= 100 ms
  │        ──▶ Arm Kick ──▶ Wait
  │
  ├─ (3) kick_assigned == 1
  │        ──▶ Stop PWM (the kick, below)
  │
  ├─ (4) damp_timer >= timeout || HV <= 30 V
  │        ──▶ Damp Done
  │              │
  │              ├─ (1) kick_armed == 1 || new_kick_request == 1
  │              │        ──▶ Arm Expired ──▶ De-arm Damp
  │              │
  │              └─ (2) kick_armed == 0 && new_kick_request == 0
  │                       ──▶ De-arm Damp
  │
  └─ (5) hv_adjust_timer >= 25 ms
           ──▶ HV Duty Adjustment ──▶ Wait
```

**The kick** (the ball is assigned; the PWM stops first, at any HV)

```
Stop PWM
  │ (next pass)
  ▼
Coil Off Wait
  │
  ├─ (1) time since last pulse >= 50 ms && HV >= 100 V && done == 0,
  │      then GUARD: PW capped to 100–5000 µs
  │        ──▶ Kick with PW Assigned ──▶ De-arm Damp
  │
  └─ (2) time since last pulse >= 50 ms && HV < 100 V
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
| [x] | De-arm Damp | 0 | 0 | none | none | `kick_assigned = 0`, `new_kick_request = 0`, `kick_armed = 0`, `new_damp_request = 0` | until `damp_enable == 1` (one pass after an ending) |
| [x] | Ready | 0 | 0 | none | none | — | until a request |
| [x] | Wait for Spacing and HV | 0 | 0 | none | none | `new_damp_request = 0` (the damp is starting) | until 500 ms and 180 V |
| [x] | Charge Hold | 1 | 0 | none | none | — | until done == 0 |
| [x] | Initial Kick | 1 | 0 | fire the Initial Kick PW (800 µs) | none | — | one pass |
| [x] | Wait for Settle | 1 | 0 | none | none | — | until 4 ms after the Initial Kick |
| [x] | Start Damping PWM | 1 | 0 | start PWM (freq, duty corrected for HV) | none | restart `damp_timer` | one pass |
| [x] | Wait | 1 | `kick_armed` | none (the PWM keeps running) | none | — | until an arrow |
| [x] | Renew Damp | 1 | `kick_armed` | renew PWM (no new Initial Kick) | none | `new_damp_request = 0` | one pass |
| [x] | Arm Kick | 1 | 1 | none | none | `kick_armed = 1`, `new_kick_request = 0` | one pass |
| [x] | HV Duty Adjustment | 1 | `kick_armed` | set duty (corrected for HV) | none | restart `hv_adjust_timer` | one pass |
| [x] | Stop PWM | 1 | 1 | stop PWM | `EV_DAMP_DONE` | — (the kick stays assigned) | one pass |
| [x] | Coil Off Wait | 1 | 1 | none | none | — | until 50 ms after the PWM stopped |
| [x] | Recharge for Kick | 0 | 1 | none | none | — | until 100 V |
| [x] | Kick Charge Hold | 1 | 1 | none | none | — | until done == 0 |
| [x] | Kick with PW Assigned | 1 | 1 | fire PW | `EV_KICK_FIRED` | — | one pass |
| [x] | Damp Done | 0 | 0 | stop PWM | `EV_DAMP_DONE` | — | one pass |
| [x] | Arm Expired | 0 | 0 | none | `EV_ARM_EXPIRED` (kick_PW, was armed = `kick_armed`) | — (the kick asked for was never assigned) | one pass |
| [x] | Abort Damp | 0 | 0 | abort (pin low now, cuts a pulse in flight) | none | — (De-arm Damp clears the requests and `kick_armed`) | one pass |

## State boxes for the drawing (short form)

In each state box: ▱ outputs ▱ (they leave the sheet; each one is 0 / none unless the box lists it), then
(variables) in brackets (kept by this machine; each one keeps its value unless the box sets it). Put this rule in
the legend.

| Done | State | ▱ Outputs | (Variables) |
|---|---|---|---|
| [x] | De-arm Damp | `armed = 0` | (`kick_assigned = 0`, `new_kick_request = 0`, `kick_armed = 0`, `new_damp_request = 0`) |
| [x] | Ready | — | — |
| [x] | Wait for Spacing and HV | — | (`new_damp_request = 0`) |
| [x] | Charge Hold | `damp_wants_chg_hold = 1` | — |
| [x] | Initial Kick | `damp_wants_chg_hold = 1`, `kicker_action = fire Initial Kick PW` | — |
| [x] | Wait for Settle | `damp_wants_chg_hold = 1` | — |
| [x] | Start Damping PWM | `damp_wants_chg_hold = 1`, `kicker_action = start PWM` | restart `damp_timer` |
| [x] | Wait | `damp_wants_chg_hold = 1`, `armed = kick_armed` | — |
| [x] | Renew Damp | `damp_wants_chg_hold = 1`, `armed = kick_armed`, `kicker_action = renew PWM` | (`new_damp_request = 0`) |
| [x] | Arm Kick | `damp_wants_chg_hold = 1`, `armed = 1` | (`kick_armed = 1`, `new_kick_request = 0`) |
| [x] | HV Duty Adjustment | `damp_wants_chg_hold = 1`, `armed = kick_armed`, `kicker_action = set duty` | (restart `hv_adjust_timer`) |
| [x] | Stop PWM | `damp_wants_chg_hold = 1`, `armed = 1`, `kicker_action = stop PWM`, `event = EV_DAMP_DONE` | — |
| [x] | Coil Off Wait | `damp_wants_chg_hold = 1`, `armed = 1` | — |
| [x] | Recharge for Kick | `armed = 1` | — |
| [x] | Kick Charge Hold | `damp_wants_chg_hold = 1`, `armed = 1` | — |
| [x] | Kick with PW Assigned | `damp_wants_chg_hold = 1`, `armed = 1`, `kicker_action = fire PW`, `event = EV_KICK_FIRED` | — |
| [x] | Damp Done | `kicker_action = stop PWM`, `event = EV_DAMP_DONE` | — |
| [x] | Arm Expired | `event = EV_ARM_EXPIRED` with kick_PW, was armed = `kick_armed` | — |
| [x] | Abort Damp | `kicker_action = abort` | — |

## Arrows (numbered = checked in that order)

| Done | From | # | Label | To |
|---|---|---|---|---|
| [x] | ANY STATE 1 (except Abort Damp, De-arm Damp) | 1 | `damp_enable == 0` | Abort Damp |
| [x] | Ready | 1 | `new_damp_request` | Wait for Spacing and HV |
| [x] | Wait for Spacing and HV | 1 | `time since last pulse >= 500 ms && HV >= DAMP_MIN_HV (180 V)` | Charge Hold |
| [x] | Charge Hold | 1 | `done == 0` | Initial Kick |
| [x] | Initial Kick | — | (next pass) | Wait for Settle |
| [x] | Wait for Settle | 1 | `time since last pulse >= DAMP_SETTLE_US (5 × PW = 4 ms)` (code: `DAMP_SETTLE_PW_MULTIPLE` × PW after the Initial Kick ends, a placeholder to tune) | Start Damping PWM |
| [x] | Start Damping PWM | — | (next pass) | Wait |
| [x] | Wait | 1 | `new_damp_request` | Renew Damp |
| [x] | Wait | 2 | `new_kick_request == 1 && kick_blank_timer >= DAMP_BEAM_BLANK_MS (100 ms)` | Arm Kick |
| [x] | Wait | 3 | `kick_assigned == 1` | Stop PWM |
| [x] | Wait | 4 | `damp_timer >= timeout \|\| HV <= DAMP_MIN_HOLD_HV (30 V, tune on the bench)` | Damp Done |
| [x] | Wait | 5 | `hv_adjust_timer >= DAMP_ADJUST_PERIOD_MS (25 ms)` | HV Duty Adjustment |
| [x] | HV Duty Adjustment | — | (next pass) | Wait |
| [x] | Renew Damp | — | (next pass) | Wait |
| [x] | Arm Kick | — | (next pass) | Wait |
| [x] | Stop PWM | — | (next pass) | Coil Off Wait |
| [x] | Coil Off Wait | 1 | `time since last pulse >= 50 ms && HV >= 100 V && done == 0`, then GUARD: PW capped to 100–5000 µs | Kick with PW Assigned |
| [x] | Coil Off Wait | 2 | `time since last pulse >= 50 ms && HV < 100 V` | Recharge for Kick |
| [x] | Recharge for Kick | 1 | `HV >= 100 V` | Kick Charge Hold |
| [x] | Kick Charge Hold | 1 | `done == 0`, then GUARD: PW capped to 100–5000 µs | Kick with PW Assigned |
| [x] | Kick with PW Assigned | — | (next pass) | De-arm Damp |
| [x] | Damp Done | 1 | `kick_armed == 1 \|\| new_kick_request == 1` | Arm Expired |
| [x] | Damp Done | 2 | `kick_armed == 0 && new_kick_request == 0` | De-arm Damp |
| [x] | Arm Expired | — | (next pass) | De-arm Damp |
| [x] | Abort Damp | — | (next pass) | De-arm Damp |
| [x] | De-arm Damp | 1 | `damp_enable == 1` | Ready |

## Why it works this way

- **Few variables, as on the Kick page:** the waits after a pulse use the kicker driver's `last pulse time` (Wait for
  Settle, Coil Off Wait), `damp_timer` counts from the last DAMP (Renew Command, the original
  chart's "time since last DAMP") and restarts in Start Damping PWM, so the wait before the PWM doesn't use up the
  timeout (as RoboCup and the old v2 code), and HV Adjustment + Set Duty are one state (HV Duty Adjustment). The code also keeps the
  HV and time at the start of the PWM, for the duty formula (mode 1, catch boost) and the `EV_DAMP_DONE` payload; they
  aren't on the chart.
- **Settings are capped, not rejected** (Renew Command): freq 1–40 kHz, duty 0.5–95 %, timeout up to 5 s, Initial
  Kick PW and kick PW 100–5000 µs. A DAMP or AUTOKICK outside them still runs, at the nearest limit.
- **`kick_assigned`, `new_kick_request`, `kick_armed` and `new_damp_request` are cleared in De-arm Damp**, as Kick's De-arm Kick clears
  `kick_assigned`: every damp starts from there. `kick_armed` is 0 until Arm Kick, so the beam can't assign a ball before then.
- **`new_damp_request` is cleared where the damp starts and in De-arm Damp.** Wait for Spacing and HV clears it, so
  the DAMP that started the damp isn't taken again as a renew. Every ending (Kick with PW Assigned, Damp Done, Arm
  Expired, Abort Damp) goes to De-arm Damp, which clears it in the same pass, so a DAMP in a damp's last pass
  doesn't start a second damp.
- **Arming is set in one state and latched in a variable:** Arm Kick sets `(kick_armed = 1)`, and it stays 1 until
  De-arm Damp, so a kick asked for survives the 25 ms duty updates and the renews (element 17) without a second
  copy of the loop. Every state still sets the output `armed`, as on the Kick page: 1 in Arm Kick and the kick path,
  0 in the endings, and the loop states (Wait, Renew Damp, HV Duty Adjustment) copy `kick_armed`. Damp Done's arrows read the variable `kick_armed`, not the output. There is no kick renew in a
  damp: the Pi sends AUTOKICK once and renews the damp with DAMP.
- **A renew overwrites `damp_settings`:** Renew Command writes them straight away (a renew normally sends the
  same settings).
- **One `kick_PW`:** Renew Command writes it straight away and sets `new_kick_request`; Wait passes it on to Arm
  Kick, as a DAMP to Renew Damp.
- **Only Ready starts a damp. Anywhere else a DAMP is a renew**, as an AUTOKICK on the Kick page: the Renew Command
  box takes the settings and restarts `damp_timer` straight away. Before the PWM runs, the request waits latched
  until Wait, which passes it on in Renew Damp. During the kick De-arm Damp clears it. So a Pi that keeps
  sending DAMP never restarts a damp, never repeats the Initial Kick, and never drops an assigned kick.
- **A kick request only reaches Damp while the PWM runs.** The mode machine stays in Damp Mode for an AUTOKICK only
  when `pwm_running` (page 2). An AUTOKICK before the PWM starts (Charge Hold, Initial Kick, Wait for Settle) or after it
  stops (Coil Off Wait, the low-bank recharge) sends the mode machine to Autokick Mode instead: `damp_enable` drops and this machine goes through Abort Damp.
  This doesn't happen in normal use: during a damp the Pi renews with DAMP, and sends AUTOKICK once, to kick. A
  DAMP during the kick waits latched and De-arm Damp clears it.
- **Disabled = waiting in De-arm Damp**, as on the Kick page: ANY STATE 1 skips Abort Damp and De-arm Damp, so a
  disable sends one abort, never one every pass on the shared kicker pin.
- **Renew:** a repeat DAMP in the loop goes to Renew Damp (Renew Command already restarted the timer and took the
  new settings; no new Initial Kick).
  Before the PWM starts, a repeat DAMP waits latched for Wait; it never starts the damp over.
- **One kick path, at any HV:** Stop PWM, wait 50 ms for the solenoid current to die down (Coil Off Wait), then Kick with PW Assigned. Under
  100 V it releases the hold first (Recharge for Kick) until 100 V, then holds again (Kick Charge
  Hold) before the fire. The PWM always stops before the
  fire, for safety, so the kicker has one fire action (fire PW) and no "fire PW replacing the PWM". The 50 ms also delays a good-HV kick:
  tune it on the bench. `armed` is 1 the whole way, through the fire, as on the Kick page.
- **GUARD on both fire arrows** (Coil Off Wait (1), Kick Charge Hold (1)): `done == 0`, then the PW capped to 100–5000 µs, as on the Kick page.
- No 2 s arm timeout for a kick during a damp (element 22): the damp's own timeout ends it. A kick still asked for then
  is reported (Arm Expired), so every AUTOKICK ends with EV_KICK_FIRED or EV_ARM_EXPIRED, as on the Kick page.
  `EV_ARM_EXPIRED` says whether the kick was armed (b = 1: armed, no ball) or not (b = 0: the damp ended inside
  the 100 ms, before Arm Kick), so it never claims an arm that didn't happen.
- **The damp ends on its timeout or a drained bank** (`HV <= 30 V`), not on a max hold. Below 30 V the hold doesn't
  work, and the IGBT shouldn't keep pulsing for nothing, so the damp ends even if the Pi keeps renewing: "HV
  drained, can't damp, try again". Without it, a Pi that keeps renewing would hold the machine in Wait forever. `EV_DAMP_DONE` carries the HV at the end, so the Pi can tell a drained bank from
  a timeout. A kick still waiting for the ball ends with `EV_ARM_EXPIRED`, so the Pi never thinks it kicked; it
  resends AUTOKICK, which goes to Autokick Mode (PWM off) and the Kick page recharges and kicks on the beam. A new
  DAMP waits in Wait for Spacing and HV until the bank is back to 180 V. With a ball assigned, arrow (3) comes
  before (4), so it recharges and kicks instead. No max hold: it would end a working damp for no reason. 30 V is a
  placeholder: find on the bench the HV where the hold stops working.
- **Why the beam can be trusted here (DMP-5):** while the PWM holds the plunger out, the beam can't see the ball.
  **Assumption:** the Pi sends AUTOKICK during a damp only when the robot wants to kick and the ball has pushed the
  plunger back in, so the beam works again. A ball already in the beam when the kick is armed makes no interrupt;
  the per-pass check on page 6 assigns it. If the beam still can't be trusted, use `../../chart-checklists/4-damp-kick-now.md`. Test on the
  bench.
- **The kick is armed `DAMP_BEAM_BLANK_MS` after the AUTOKICK:** the plunger can bounce after the ball hits it
  and flicker the beam. A debounce doesn't help (each flicker can look like a real ball), so Wait's arrow (2) waits
  out a fixed time before Arm Kick. The wait is on the chart, and Assign Kick stays the same as on the Kick page. Start at 100 ms (mechanical settling is slower than the coil) and tune it from
  the scope trace. The beam is in STATUS
  (`FL_BALL_IN_BEAM`), so the Pi can see the flicker in theory; STATUS can miss a flicker shorter than its period, so
  check it on a scope too.
  **Open:** the blank starts at the AUTOKICK's arrival, not at the bounce itself. If the Pi's AUTOKICK
  comes late, the bounce is over before the blank starts (harmless); if it comes early, the bounce can come after the
  blank ends. Check on the bench with a scope on the beam pin, the CAN line and the kicker pin, during a damp.

## Flowchart: Renew Command (every pass, before the state's arrows)

```
( Start ) ──▶ ◇ damp_enable == 1? ◇ ── No ──▶ ( End )   (disabled: ignore)
                     │ Yes
                     ▼
              ◇ command? ◇ ── DAMP ─────▶ ▭ new_damp_request = 1, damp_settings = its settings, capped, restart damp_timer ▭ ──▶ ( End )
                     │
                     │ ── AUTOKICK ──▶ ▭ new_kick_request = 1, kick_PW = its PW capped, restart kick_blank_timer ▭ ──▶ ( End )
                     │ else (none, IDLE, CHARGE)
                     ▼
                  ( End )   (ignore)
```

- [x] DAMP branch.
- [x] AUTOKICK branch: only happens while the PWM holds the ball, otherwise the mode machine is in Autokick Mode and
  `damp_enable == 0`.
- [x] `new_kick_request` and `kick_blank_timer`: Wait passes the request on to Arm Kick 100 ms later (plunger
  bounce), which sets `(kick_armed = 1)`. No kick
  renew in a damp: the Pi sends AUTOKICK once and renews with DAMP.
- [x] Else branch: ignore. The mode machine passes `command` through and decides who takes it with `damp_enable`
  (page 2).

## Flowchart: Assign Kick (run by the beam interrupt, page 6)

```
( Beam interrupt ) ──▶ ◇ beam_on && armed == 1? ◇ ── Yes ──▶ ▭ kick_assigned = 1 ▭ ──▶ ( End )
                                   │ No
                                   ▼
                                ( End )
```

- [x] The damp's own `kick_assigned`, latched until a state sets it to 0.
- [x] Same as Kick's Assign Kick: the 100 ms plunger-bounce wait is before Arm Kick (Wait's arrow (2)), not here.
