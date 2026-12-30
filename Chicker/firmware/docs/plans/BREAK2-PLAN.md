# Break2 plan: the plunger beam

Chart changes to draw. Delete this plan once the PNGs have them. The dropped-AUTOKICK fix (Wait (2) =
`new_kick_request`, Arm Expired gone) is drawn on `damp-sheet.png` (2026-12-30).

Break2 is broken when the plunger is back at rest. Same pattern as Break1: {sensors} only reads the pin, [mode-sm]
decides. For now Break2 is a hand switch on a 2-pin JST under the chicker.

No setting, no Pi frame: a robot without Break2 (old midplate / stackup, or the JST unplugged) reads "clear" forever,
so `plunger_back` never ends a damp and the damp works as today (the timeout or the AI's kick request). A Break2 that
fails can never stop or delay a kick: nothing on the kick path waits for it.

What the damp waits for: the plunger coming back (the catch), the AI's kick request, or the timeout, whichever comes
first.

Break2 is checked at the two moments its reading is known: at the fire the plunger is home (must read "back"), and
at Start Damping PWM the Initial Kick has pushed it out (must read "clear"). A wrong reading sends EV_BREAK2_FAILURE,
at most once per kick and once per damp.

**`sensors.png`**

- [ ] INPUTS: `DONE_pin, BREAKBEAM_pin` becomes `DONE_pin, BREAKBEAM_pin, PLUNGER_BEAM_pin`.
- [ ] OUTPUTS, after `breakbeam_on`:
  ```
  plunger_back		- 1 = (pin == 0); the plunger is back at rest (to [mode-sm] Wait (3), Start Damping PWM, Kick with PW Assigned)
  ```
- [ ] New block beside `done Output`, the same pattern:
  ```
  plunger_back Output

  Start -> plunger_back = PLUNGER_BEAM_pin digital value == 0 -> End
  ```
  No interrupt: in a damp the PWM holds the plunger out, and the ball pushes it home and it stays there, so a read
  once a pass sees it.
- [ ] Note beside it:
  ```
  For now (a switch, no Break2 beam board yet) PLUNGER_BEAM_pin = GPIO13 (header J5 pin 8), on a 2-pin JST with
  GND beside it. Closed to GND = plunger back. Unplugged must read "clear" (pin high), or it would end every damp:
  internal pull-up on for this switch; with the real beam board, a pull-up on the board or the pin.
  BREAKBEAM_pin stays on GPIO23 through the power pillar, as today.
  ```

**`supervisor.png`**

- [ ] INPUTS, `mode_event`: `none / EV_KICK_FIRED / EV_DAMP_DONE / EV_ARM_EXPIRED` gets
  `/ EV_BALL_CAUGHT / EV_BREAK2_FAILURE`.

**`supervisor_tables.png`**

- [ ] Events, new rows:
  ```
  12 | EV_BALL_CAUGHT    | hold ms                            | HV before | HV after    (the same values as EV_DAMP_DONE)
  13 | EV_BREAK2_FAILURE | 1 = stuck clear, 2 = stuck back    | HV        |
  ```
  1 = read "clear" at a fire (Break2 missing, unplugged or frozen "clear"); 2 = read "back" with the plunger out
  (frozen "back"). The Pi knows which robots should have Break2.

**`mode-sm.png`**

- [ ] INPUTS, after `breakbeam_on`:
  ```
  plunger_back		- plunger at rest; read by Wait (3), Start Damping PWM and Kick with PW Assigned (from hardware sensors)
  ```
- [ ] OUTPUTS, `event`: add `EV_BALL_CAUGHT` and `EV_BREAK2_FAILURE`.

**`damp-sheet.png`**

- Ball Caught: the box, its Wait arrow, its output box, Ball Caught → De-arm Damp and the renumbered (4), (5) are
  drawn (2026-12-30). Still to draw:
  - [ ] The Wait → Ball Caught label: `(3) plunger_back` becomes `(3) break2_ok && plunger_back`. A Break2 frozen
    "back" would otherwise end every damp at once.
  - [ ] The output box: `event = EV_BALL_CAUGHT` becomes `event = EV_BALL_CAUGHT(hold ms, hv_before_damp,
    hv_after_damp)`.
  - [ ] Variable box: `(damp_active = 0, hv_after_damp = HV)`. Without `damp_active = 0`, ANY STATE 2 ignores
    every AUTOKICK after the catch (De-arm Damp doesn't reset it), so the caught ball could never be kicked.
  - `chg_hold_mode_ctrl` stays at the default 0, so charging starts again at once (the point of Break2).
- [ ] Start Damping PWM, variable box: `(restart damp_timer)` becomes `(restart damp_timer, break2_ok =
  !plunger_back)`. The Initial Kick has pushed the plunger out, so a working Break2 reads "clear" here.
- [ ] Start Damping PWM → Wait: today's one arrow becomes two, in this order, plus a new one-pass state:
  ```
  Start Damping PWM --(1) break2_ok--> Wait
  Start Damping PWM --(2)--> Break2 Stuck Back --> Wait

  Break2 Stuck Back  (one pass)
    outputs:  chg_hold_mode_ctrl = 1
              event = EV_BREAK2_FAILURE (2 = stuck back, HV)
  ```
  The PWM is already running, so the state only reports. `chg_hold_mode_ctrl = 1` as in Wait: the coil is on. With
  `break2_ok = 0` the damp runs on its timeout or kick request, as on a robot without Break2.
- Coil Off Wait stays as drawn (one arrow, 50 ms). Once the PWM stops, the plunger always comes home; the 50 ms must
  cover it (bench check below).

**`kick-sheet.png`**

- [ ] Kick with PW Assigned, variable box: `hv_before_kick = HV,` becomes
  `hv_before_kick = HV, plunger_back_at_fire = plunger_back,`. Read in the fire pass, before the pulse (like
  `hv_before_kick`); a pass later the plunger is flying out.
- [ ] Kick with PW Assigned → De-arm Kick: today's one arrow becomes two, in this order, plus a new one-pass state:
  ```
  Kick with PW Assigned --(1) plunger_back_at_fire--> De-arm Kick
  Kick with PW Assigned --(2)--> Break2 Stuck Clear --> De-arm Kick

  Break2 Stuck Clear  (one pass)
    outputs:  event = EV_BREAK2_FAILURE (1 = stuck clear, HV)
  ```
  The pulse has already gone, so the kick is never delayed. Every kick fires with the plunger home, so "clear" here
  means Break2 is missing or frozen. EV_KICK_FIRED waits one more pass (a state's event goes first).

**How often it reports**

| Break2 | Start Damping PWM (must read clear) | The fire (must read back) |
|---|---|---|
| Working | ok | ok |
| Frozen "back" | EV_BREAK2_FAILURE (2) | ok |
| Frozen "clear", unplugged, not fitted | ok | EV_BREAK2_FAILURE (1) |

The two checks look for opposite readings, so one Break2 never sets off both: at most one event per kick and one per
damp. A robot without Break2 sends one (1) with every kick.

**Bench checks**

- 4 ms after the Initial Kick (Start Damping PWM), the plunger must have cleared Break2, or a working beam reads
  `break2_ok = 0` (no catches, EV_BREAK2_FAILURE (2)).
- Stop PWM to `plunger_back = 1` must be well under Coil Off Wait's 50 ms, or a kick during a damp sends
  EV_BREAK2_FAILURE (1).
- Damp with no ball: `plunger_back` stays 0 for the whole hold (the PWM holds the plunger out).
- Ball rolled into a damp: `plunger_back` reads 1 and stays there; the plunger must reach Break2.
