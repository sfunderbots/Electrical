# Mode, Kick and Damp merged into one machine

Status 2026-12-15: **drawn and built** (`flowcharts/mode-sm.drawio`, `kick-sheet.drawio`, `damp-sheet.drawio`; code in
`rp2040firmware/state_machines/mode_sm/`). **Not yet run on the board** (`scenarios.run_all(False)`). Replaces the
Mode / Kick / Damp part of `MODE-SPLIT-PLAN.md`; the supervisor and Charge stay as that plan built them. The split
charts are in `../archive/flowcharts-v2-split/`. **The charts are the source; where this plan and a chart differ, the
chart is right.**

## Why

Kick and Damp never run at the same time: the mode decides whose turn it is. Separate machines are worth it when
things run in parallel (Charge charges through every mode, so it stays its own machine). Splitting Kick and Damp off
made three machines that keep telling each other what is happening, when only one is ever doing anything:

| Signal or state | Only there because of the split |
|---|---|
| `kick_enable`, `damp_enable`, `command` passed through | Mode telling Kick / Damp to run or stop |
| Abort Kick, Abort Damp, an ANY STATE box on both pages | Kick / Damp answering the enable |
| `kick_wants_chg_hold`, `damp_wants_chg_hold` | Kick / Damp asking Mode to hold the charger |
| two `kicker_action`, two `event`, run in order in loop.py | two machines on one kicker pin |
| Assign Kick and Renew Command on two pages, two `armed` | each machine taking its own commands and beam |
| the `pwm_running` diamond in Mode | Mode working out whether an AUTOKICK is Damp's or Kick's |
| Recharge for Kick, Kick Charge Hold, Kick with PW Assigned on the damp page | Damp drawing its own copy of the kick |

Each hand-off is also a pass where the machines can disagree. With one machine the state name says everything that is
happening. The split fixed a drawing problem (one sheet was unreadable); separate **sheets** fix that, so the merged
machine is still drawn on three. The code is one machine.

## What goes where

```
[Supervisor]  ready, command
     |
     v
  [Mode]  one machine, three sheets --- chg_stop_mode_ctrl, chg_hold_mode_ctrl ---> [Charge]
     |    Mode, Kick, Damp
     +--- kicker_action ---> {kicker-driver}      armed, event ---> [Supervisor]
```

26 states: Mode sheet 3, Kick sheet 8, Damp sheet 15.

## The three sheets

**Mode sheet** (`mode-sm.png`): Not Ready, Idle Mode, Charge Mode.
- ANY STATE 1 (except Not Ready): `ready == 0` → Not Ready.
- ANY STATE 2 (except Not Ready): `command? && command.mode != mode` → Which Mode?: `command.mode == MODE_IDLE` → Idle
  Mode, `MODE_CHARGE` → Charge Mode, `MODE_AUTOKICK && damp_active == 0` → De-arm Kick (Kick sheet), `MODE_DAMP` →
  De-arm Damp (Damp sheet), else → no state change (an AUTOKICK while `damp_active`: Renew Command latched it, the
  damp's Wait (2) arms it).
- **Renews never switch.** The Pi repeats AUTOKICK to keep a kick armed and DAMP to renew a damp. A repeat has
  `command.mode == mode`, so it never reaches Which Mode? and never goes back through a De-arm state; Renew Command
  latches it. Without this check every repeat restarted its sheet (an AUTOKICK repeat cleared `kick_assigned`).
- `mode` (internal) is the mode the machine is in: Not Ready `none`, Idle Mode `MODE_IDLE`, Charge Mode `MODE_CHARGE`,
  De-arm Kick `MODE_AUTOKICK`, De-arm Damp `MODE_DAMP`, and **Stop PWM** `MODE_AUTOKICK`: from there the damp is
  committed to its kick, so AUTOKICK repeats in Coil Off Wait and on the Kick sheet are renews and keep `kick_assigned`.
- `damp_active` (internal) splits an AUTOKICK during a damp into an abort or a real kick. Initial Kick sets it: from
  the throw on, the initial kick may already stop the ball, so an AUTOKICK is a real kick and Wait arms it. Before
  Initial Kick nothing has been thrown, so an AUTOKICK switches to the Kick sheet. Stop PWM and Damp Done clear it
  (the damp ends), and so do Not Ready, Idle Mode and Charge Mode (they stop the PWM; without this an AUTOKICK after
  an IDLE mid-damp would never switch). It replaced the kicker driver's `pwm_running`, which started the real-kick
  window at Start Damping PWM, a few ms after the throw.
- Not Ready, Idle Mode and Charge Mode output `kicker_action = stop PWM`. That replaces Abort Kick / Abort Damp: the
  damping PWM is the only thing that keeps running when the machine leaves a sheet, and `stop_pwm()` does nothing when
  it is not running. A single kick pulse in flight is left to finish (at most 5 ms).
- **Renew Command** (every pass, before the arrows): `MODE_DAMP` → `new_damp_request = 1`, settings capped, restart
  `damp_timer`; `MODE_AUTOKICK` → `new_kick_request = 1`, PW capped, restart `kick_timer`. No enable check: there is one
  machine, and the supervisor rejects every command while `ready == 0`.
- **Assign Kick** (beam interrupt): `beam_on && armed` → `kick_assigned = 1`. Drawn once.

**Kick sheet** (`kick-sheet.png`): De-arm Kick → Kick Ready → Wait for Spacing → Arm Kick → Wait for Kick →
Kick Charge Hold → Kick with PW Assigned → De-arm Kick; Wait for Kick → Timeout (`kick_assigned == 0 &&
kick_timer >= 2 s`) → De-arm Kick.
- Entered from the Mode sheet at De-arm Kick, and from the Damp sheet's Coil Off Wait at **Wait for Kick** (skips Kick
  Ready's 500 ms spacing; `new_kick_request` is kept). Wait for Kick's `HV >= 100 V && kick_assigned` is also the
  damp's "kick at 100 V, charge first if not", and its 2 s timeout (from the AUTOKICK) ends a damp's kick with no ball.
- De-arm Kick clears `kick_assigned` only.

**Damp sheet** (`damp-sheet.png`): De-arm Damp → Damp Ready → Wait for Spacing and HV → Damp Charge Hold → Initial Kick
→ Wait for Settle → Start Damping PWM → Wait, with the loop (Renew Damp, HV Duty Adjustment).
- Wait (2): `new_kick_request && kick_timer >= 100 ms` → **Stop PWM** → Coil Off Wait (50 ms) → Wait for Kick on the
  Kick sheet. The beam can't see the ball while the plunger is held out, so the AUTOKICK itself ends the hold, and
  `armed` stays 0 on the whole Damp sheet; Wait for Kick arms once the plunger is back, with the charger free, and the
  kick fires as soon as the robot drives the ball into the beam. The damp's kick ends like any autokick, at De-arm
  Kick. (2026-12-15: replaced Damp Arm Kick and `kick_armed`, which armed during the hold and waited for the beam.)
- Wait (3) → Damp Done → Arm Expired (`new_kick_request`: an AUTOKICK inside the 100 ms blank) or De-arm Damp.
- De-arm Damp clears `kick_assigned` and `new_kick_request`, **not** `new_damp_request` (that is the DAMP that just
  brought the machine there). `kick_assigned` can still be 1 from the Kick sheet, and the damp's kick enters at Wait
  for Kick, past De-arm Kick.

**Variables:** one `kick_timer` (was Kick's `kick_timeout` and Damp's `kick_blank_timer`; both restarted on every
AUTOKICK, so always equal), one `new_kick_request` (was Kick's `new_request`), one `kick_assigned`, one `armed`.

## Behaviour that changes (decided)

1. A fault or a mode change no longer cuts a single kick pulse in flight; it finishes (at most 5 ms). The damping PWM is
   still stopped on the same pass.
2. Entering the kick or the damp takes one pass more (the De-arm state, ~2 ms).
3. The damp's kick takes about 2 passes more after Coil Off Wait (Wait for Kick, Kick Charge Hold).
4. After a kick during a damp the machine is in the Kick sheet's states: STATUS byte 0 reads 3 (Autokick), not 4 (the
   Pi's last command was the AUTOKICK). Tell Matt.
5. An AUTOKICK during Stop PWM or Coil Off Wait renews the PW; the split machines switched to Autokick Mode and lost
   the damp's kick.
6. A DAMP after the damp's kick (Kick sheet, `mode == MODE_AUTOKICK`) is a switch: De-arm Damp, a new damp.

## What changed in the code (built 2026-12-15)

1. `state_machines/mode_sm/` folder, the same three-file pattern as the others: `mode_sm.py` (states numbered by
   sheet, inputs, `status_mode()`, Renew Command, Assign Kick, `update_state`), `mode_next_state_logic.py` (ANY STATE,
   Which Mode?, then one switch over every state with a divider per sheet), `mode_output_logic.py` (the chart's 0 /
   none defaults, then the same one switch). The top-level `mode_sm.py` is deleted.
2. `kick_sm/` and `damp_sm/` are deleted; git history keeps them. `damp_duty` and `_damp_done_event` move across as
   they are. `ACT_ABORT` leaves the machine (`shutdown()` keeps its own pin-low for the crash path).
3. `loop.py`: one machine and one `ModeInputs` (`ready`, `command`, `HV_voltage`, `done_state`, time since the last
   pulse in ms and µs); one `_run_kicker_action` and one `_queue_machine_event` for it; the beam interrupt calls one
   `assign_kick`; FL_ARMED is `mode.armed`; STATUS byte 0 is `status_mode()` (Mode sheet states 0–2, Kick sheet 3, Damp
   sheet 4); the garbage-collection quiet check is "a Mode sheet state, De-arm / Kick Ready, De-arm / Damp Ready, and
   the PWM is off". The machine's kicker action is skipped while a bench dry fire runs (Idle's stop PWM would end
   it).
4. Telemetry: `kick=` and `damp=` go, `mode=` is the state name, add `mnum=` (the mode number). `bench/bring_up.py`
   and `bench/onboard/scenarios.py` read the new names.
5. `constants.py`: no new constants; `KICK_ARM_TIMEOUT_MS` and `DAMP_BEAM_BLANK_MS` are the two limits on `kick_timer`.
6. Board scenarios use the new state names. `scenario_kick_during_damp` sends an AUTOKICK repeat in Coil Off Wait
   (behaviour 5); `scenario_damp_kick_low_hv` (was `recharge_for_kick`) charges in Wait for Kick, then fires;
   `scenario_idle_ends_kick` / `scenario_idle_stops_damp` replace the two Abort scenarios. **Open:** run them on the
   board.
7. `to-test/kick-hv-compensation/README.md` re-pointed: one edit in `mode_output_logic.py` and one switch
   `KICK_COMP_ON`, since the damp's kick fires from the Kick sheet. `to-test/damp-impact-capture` reads `app.mode`.
8. Docs: `CHANGES-v2.md`, `docs/README.md`, the archive README, `chart-checklists/0-overview.md` rows 2–4 (now in `../archive/`).
9. The simulator (`sim/`) is already out of date (plan step 5) and stays so.

The kick-now fallback (`../archive/chart-checklists/4-damp-kick-now.md`) is no longer needed: since 2026-12-15 the
AUTOKICK stops the hold before the beam is used (Damp sheet above).
