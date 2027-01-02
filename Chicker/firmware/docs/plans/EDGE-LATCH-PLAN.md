# Edge latch plan: no pin interrupts

Chart changes to draw. Delete this plan once the PNGs have them. Found by the first full guided run
(2027-01-01, `bench/results/board-tests-2027-01-01-2328.log`), proven on the board the same day (below).

BKBM1, BKBM2 and DONE stop using pin interrupts. Each is read once a pass from the RP2040's own edge latch, the
same hardware the power stage's `pulse_rise_seen` / `pulse_fall_seen` already use. Nothing else changes: the same
pins, the same machines, the same arrows. Beam to kick stays the same: the kick already waited for the next pass.

## Why no pin interrupts

**Not decided yet (Henry, 2027-01-01).** The final firmware won't be MicroPython (C or Rust), so MicroPython's bug
alone can't decide the design. Both sides are below; the chart changes further down are the latch version.

### For the latches (true in any language)

1. **The interrupts add nothing.** All three only latch something for the next pass to read: BKBM1 →
   `kick_assigned`, BKBM2 → `plunger_returned`, DONE → `done_latched`. None of them acts on the event, and the
   authorship rule keeps it that way (only the mode machine fires). The edge latch does the same job straight from
   the pad: it sets on any edge, even nanoseconds long, and stays set until the firmware clears it. In C a pass is
   tens of µs, so "the next pass" is almost no later than the interrupt.
2. **The power-stage check stops depending on a library.** With interrupts, every port has to prove its handler
   leaves other pins' latches alone, and again after each library update. With no interrupts the rule holds by
   construction.
3. **It fits the charts' model.** Everything is read once a pass and one arrow is taken per pass: no code runs
   between passes, so no shared-variable rules like "armed is written first, the beam interrupt reads it".

### For the interrupts

* The conventional way to read a beam, and what the old firmware did (`BREAKBEAM.irq`).
* Steven's Rust is built on them: async tasks waiting on edges (`beam.rs`, embassy's `wait_for_any_edge()`, then a
  2 ms debounce). Latches in Rust mean reading registers once a pass in a super-loop: less idiomatic in embassy,
  fully doable.
* With a handler that clears only its own pin, interrupts and the kick-pin latches can live together. In C the Pico
  SDK's handler most likely does (not checked); embassy's is unchecked.

### Found in MicroPython, why it matters now

MicroPython is the board firmware until everything is validated. Its pin interrupt handler clears the edge latches
of **every** pin when any pin interrupt fires, not just its own pin. The power stage keeps `pulse_rise_seen` /
`pulse_fall_seen` in those latches, so a BKBM1, BKBM2 or DONE interrupt within 10 ms of a fire makes a good pulse
read as `F_NO_PULSE_AFTER_FIRE` and latches `power_disabled` until a reboot. On the robot the ball leaves BKBM1
within a few ms of every kick and the plunger leaves Break2 within 4 ms of every Initial Kick, so the first real
kick or damp would disable the board. After a stop, a wiped latch hides a real pulse (`F_PULSE_AFTER_STOP`
missed). G5, G6, G9 and G10 failed on it. Until it is fixed, those tests can't pass on the board.

The handler is also weaker than the latch: MicroPython runs pin handlers as soft interrupts, which can be held off
(e.g. a ~19 ms GC), and the BKBM handlers read `pin.value()` when they run, so a blip that has ended by then reads
the wrong level. The latch has no such gap (the finger-wave check below).

If the design keeps interrupts, MicroPython still needs the latches in code only, marked as a bench workaround, and
the charts and the code then differ.

### Proven on the board (2027-01-01)

| Check | Result |
|---|---|
| A rise on GPIO6, then one GPIO13 interrupt | GPIO6's rise and fall latches read 0 (without the interrupt: 1 after 50 ms) |
| No pin interrupt enabled (all four INTE registers 0), a latch set on GPIO13, 9.9 s of the real loop (a full damp at real speed, the real PIO on the LED pin, GC) | the latch still set, no power-stage fault |
| BKBM1's latch, no interrupt, the pin not read during each window | clear 5 s: no edges. A finger waved through: went low 1, went high 1, pin back at 1. Held: low 1, pin 0. Cleared: high 1, pin 1 |

### Ways to keep interrupts in MicroPython, rejected

* A PIO program watching the kick pin (flags for rise and fall): one more program the check would have to trust;
  the Board Pin Checks (Proven) read the pad, not another program (Henry, 2027-01-01).
* The PWM edge counter: hardware, but counts only one edge direction and only on B-channel pins. GPIO3 (KICK) is
  one; GPIO2 (CHIP) and GPIO6 (the LED dry run) aren't.
* A custom MicroPython build whose handler clears only its own pin: a patched MicroPython to keep up to date, for a
  firmware that won't ship.
* An interrupt on the kick pin itself: 60,000 a second in a 30 kHz damp.

## `sensors.png`

- [ ] INPUTS, after `DONE_pin, BREAKBEAM_pin, BKBM2_pin - pin levels (from {hardware})`:
  ```
  DONE_rise_seen, BREAKBEAM_fall_seen, BKBM2_fall_seen	- 1 = that pin went high / low since its last reset; its edge latch (from {hardware})
  armed									- 1 = a kick is armed; the breakbeam latch reset (from [mode-sm])
  plunger_back_latch_reset					- 1 = the plunger is out, start watching for its return (from [mode-sm] Start Damping PWM)
  ```
- [ ] OUTPUTS, after `breakbeam_on`:
  ```
  breakbeam_latched						- 1 = the ball entered the beam since armed went on, even if it has left (to [mode-sm] Assign Kick)
  ```
  after `plunger_back`:
  ```
  plunger_back_latched					- 1 = the plunger came back since Start Damping PWM, even if it bounced out (to [mode-sm] Assign Catch)
  DONE_rise_reset, BREAKBEAM_fall_reset, BKBM2_fall_reset	- 1 = reset that pin's edge latch to 0 (to {hardware})
  ```
- [ ] `DONE Latch (interrupt: DONE_pin rising edge)` → `DONE Latch (every pass, before [charge-sm])`; its box
  `done_latched = 1` → `done_latched = DONE_rise_seen`. The `DONE_pin interrupt` label goes.
- [ ] `DONE Latch Reset (every pass, before [charge-sm])`: the True branch's `done_latched = 0` becomes
  `done_latched = 0` + `DONE_rise_reset = 1`.
- [ ] `Breakbeam (interrupt on either edge, once per pass)` → `Breakbeam (every pass, before [mode-sm])`. After
  `breakbeam_on = (BREAKBEAM_pin value == 0)`, the same pattern as the DONE reset:
  ```
  !armed?
     True  -> BREAKBEAM_fall_reset = 1 -> breakbeam_latched = 0 -> (LED as now)
     False -> breakbeam_latched = BREAKBEAM_fall_seen -> (LED as now)
  ```
  Reset every pass while not armed, not only at Arm Kick: Coil Off Wait goes straight to Wait for Kick, so an edge
  left over from the damp would otherwise kick air.
- [ ] `Plunger Back (BKBM2 interrupt on either edge, once per pass)` → `Plunger Back (every pass, before
  [mode-sm])`. After `plunger_back = (BKBM2_pin value == 0)`:
  ```
  plunger_back_latch_reset?
     True  -> BKBM2_fall_reset = 1 -> plunger_back_latched = 0 -> End
     False -> plunger_back_latched = BKBM2_fall_seen -> End
  ```
- [ ] New note beside the three latches:
  ```
  No pin interrupts: MicroPython's interrupt handler clears every pin's edge latch, the power stage's too
  (proven on the board 2027-01-01). The RP2040's own edge latch catches what the interrupts were there for:
  a short DONE pulse on a full bank, a ball through the beam between passes, a plunger bounce.
  ```

## `mode-sm.png`

- [ ] INPUTS, `breakbeam_on` line: `read by Assign Kick flowchart below` stays; new line after it:
  ```
  breakbeam_latched		- the ball entered the beam since armed went on; read by Assign Kick (from {sensors})
  ```
  after `plunger_back`:
  ```
  plunger_back_latched	- the plunger came back since Start Damping PWM; read by Assign Catch (from {sensors})
  ```
- [ ] OUTPUTS, new group:
  ```
  OUTPUTS to sensors:
  plunger_back_latch_reset	- 1 = start watching for the plunger's return (Start Damping PWM)
  ```
  `armed`'s line: `Assign Kick reads it below too` → `Assign Kick reads it below, {sensors} resets the breakbeam
  latch while it is 0`.
- [ ] `Assign Kick (run by breakbeam1)` → `Assign Kick (every pass, before state transitions)`; diamond
  `breakbeam_on && armed` → `(breakbeam_on || breakbeam_latched) && armed`.
- [ ] `Assign Catch (run by breakbeam2)` → `Assign Catch (every pass, before state transitions)`; diamond
  `plunger_back?` → `plunger_back || plunger_back_latched?`.

## `damp-sheet.png`

- [ ] Start Damping PWM's box `(restart damp_timer, break2_ok = plunger_back_start && !plunger_back,
  plunger_returned = 0)` gets the output `plunger_back_latch_reset = 1` (an output, so outside the brackets).
  Without it the latch still holds the plunger at rest before the Initial Kick, a false catch on the next pass.

## `power-stage.png`

- [ ] INPUTS, `pulse_rise_seen` and `pulse_fall_seen`: `its edge latch (from {hardware})` → `its edge latch; no
  pin interrupt handler may run, it would clear it (from {hardware})`.

## Code once drawn

MicroPython:

* `hardware/board.py`: `PinEdges` for BREAKBEAM_PIN (23), BKBM2_PIN (13) and DONE_PIN (4), beside the kick and chip
  ones.
* `hardware/sensors.py`: `DoneLatch` reads and resets DONE's edge latch, no `irq()`.
* `loop.py`: no `irq()`; the breakbeam and plunger-back reads once a pass with their latch and reset, before the
  mode machine; `armed` and `plunger_back_latch_reset` from the last pass.
* `mode_sm/`: Assign Kick and Assign Catch take the latched inputs; Start Damping PWM outputs
  `plunger_back_latch_reset`; the "armed written first, the beam interrupt reads it" comments go.
* `CHANGES-v2.md`: "Why no pin interrupts", with the board proof.

C port (`rp2040firmware_c/`): `hal.h` gets the three latches and their resets, with the same "no pin interrupt
handler" rule; `mode_sm` and the PC tests follow.

Bench:

* `fake_board.py`: fake edge latches for the beams and DONE, so a scenario can pass a ball or a bounce between two
  passes. New scenarios: a ball through the beam between passes kicks; an edge before Arm Kick doesn't; an edge
  during Coil Off Wait doesn't; a plunger bounce between passes is a catch; a DONE pulse shorter than a pass is
  latched.
* `guided.py` / `walkthrough.py`: the pause keeps working (the latches hold the edges while paused). New guided
  step, **tap BKBM1** while armed and paused: the kick fires on resume.
* `GUIDED-TEST-PLAN.md`: "While paused the pin interrupts still run, so Assign Kick and Assign Catch latch" →
  "While paused the edge latches still catch the sensors, so Assign Kick and Assign Catch see them on resume".
