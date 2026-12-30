# Break2 plan: the plunger beam

Chart changes to draw. Delete this plan once the PNGs have them. `damp-sheet.png` has the Break2 design (Ball
Caught, `plunger_back_start`, `break2_ok`, Break2 Stuck, 2026-12-30); `kick-sheet.png` doesn't change. The damp
also gets its own timeout event (EV_DAMP_TIMEOUT, below).

Break2 is broken when the plunger is back at rest. Same pattern as Break1: {sensors} only reads the pin, [mode-sm]
decides. For now Break2 is a hand switch on a 2-pin JST under the chicker.

No setting, no Pi frame: a robot without Break2 (old midplate / stackup, or the JST unplugged) reads "clear" forever,
so `plunger_back` never ends a damp and the damp works as today (the timeout or the AI's kick request). A Break2 that
fails can never stop or delay a kick: nothing on the kick path reads it.

What the damp waits for: the plunger coming back (the catch), the AI's kick request, or the timeout, whichever comes
first.

Break2 is checked twice in each damp, at the two moments its reading is known: at Initial Kick the plunger is at rest
(must read "back"), and at Start Damping PWM the Initial Kick has pushed it out (must read "clear"). A wrong reading
goes to Break2 Stuck, which sends EV_BREAK2_FAILURE, at most once per damp.

**`sensors.png`**

- [ ] INPUTS: `DONE_pin, BREAKBEAM_pin` becomes `DONE_pin, BREAKBEAM_pin, PLUNGER_BEAM_pin`.
- [ ] OUTPUTS, after `breakbeam_on`:
  ```
  plunger_back		- 1 = (pin == 0); the plunger is back at rest (to [mode-sm] Initial Kick, Start Damping PWM, Wait (3), [Supervisor] STATUS)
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

Code once drawn: `supervisor_tables.png` renumbers the events (every code from 2 on moves) and changes STATUS byte 1
(FL_ARMED to 0x20, FL_PLUNGER_BACK at 0x40, FL_HV_ABOVE_DAMP_MIN gone), so `protocol.py`, the C port's
`protocol.h`, the bench scenarios and the Pi's decoder all follow.

**How often it reports**

| Break2 | Initial Kick (must read back) | Start Damping PWM (must read clear) | Event |
|---|---|---|---|
| Working | back | clear | none |
| Frozen "clear", unplugged, not fitted | clear | clear | EV_BREAK2_FAILURE (1) |
| Frozen "back" | back | back | EV_BREAK2_FAILURE (2) |
| Flickering, wired inverted | clear | back | EV_BREAK2_FAILURE (3) |

At most one event per damp, none per kick. A robot without Break2 sends one (1) with every damp.

**Bench checks**

- At Initial Kick (at least 500 ms after the last pulse), the plunger must read "back", or a working beam sends
  EV_BREAK2_FAILURE (1).
- 4 ms after the Initial Kick (Start Damping PWM), the plunger must have cleared Break2, or a working beam sends
  EV_BREAK2_FAILURE (2) (no catches).
- Damp with no ball: `plunger_back` stays 0 for the whole hold (the PWM holds the plunger out).
- Ball rolled into a damp: `plunger_back` reads 1 and stays there; the plunger must reach Break2.
