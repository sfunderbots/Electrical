# Session notes

Where we left off, so the next session starts here.

## 2027-01-01: first full guided run (`bench/results/board-tests-2027-01-01-2328.log`)

* **75 checks, 4 failed** (`--guided-only`). G1-G4, G7, G8, G11 pass. BKBM1 reads blocked / clear the right way
  round (`BEAM_ACTIVE_LOW` confirmed), the new Break2 switch reads back / out the right way round.
* **G5, G6, G9, G10 failed, one cause, a firmware bug:** `F_NO_PULSE_AFTER_FIRE` from the Initial Kick, in the
  tests that move Break2 during Wait for Settle (G7, G8 don't, and pass). MicroPython's GPIO interrupt handler
  clears the raw edge bits (INTR) of every pin, not just the pin with the interrupt, and `PinEdges` keeps
  `pulse_rise_seen` / `pulse_fall_seen` in those bits. Proven on the board (2027-01-01): a rise on GPIO6, then one
  GPIO13 interrupt, and GPIO6's rise and fall bits read 0 (without the interrupt they stay 1).
* **On the robot:** any BKBM1, BKBM2 or DONE interrupt within 10 ms of a fire wipes the latches. The ball leaves
  BKBM1 within a few ms of every kick, the plunger leaves Break2 within 4 ms of every Initial Kick, so each would
  latch `power_disabled` until a reboot. After a stop, a wiped latch hides a pulse (`F_PULSE_AFTER_STOP` missed).
  The scenarios never saw it: the stand-in board's beams raise no real interrupt in that window.
* **Proposed fix (not drawn yet, `docs/plans/EDGE-LATCH-PLAN.md`): no pin interrupts anywhere.** All three (BKBM1, BKBM2, DONE) only latch for
  the next pass, and the RP2040's own edge latch does that straight from the pad. Both checks passed on the board
  (2027-01-01):
  * no pin interrupt enabled (all four INTE registers 0): a latch set on GPIO13 survived 9.9 s of the real loop
    (a full damp at real speed, the real PIO on the LED, GC), and the power stage saw no fault;
  * BKBM1's latch with no interrupt and the pin not read: clear 5 s = no edges; a finger waved through = went low
    1, went high 1, pin back at 1 (a once-a-pass read of the level would miss it); held = low 1, pin 0; cleared =
    high 1, pin 1.
* **Bench, not firmware:** the runner's summary counts each guided FAIL twice and names the repeats after the last
  test (G11); `expect_ready_again()` looks for Not Ready only after the prompt, so its info line says False though
  the log shows Not Ready on the way (unplug and plug the reed); `check()` prints "never went low: halted high" on
  a PASS. 5 V still reads 3.08 V. Slowest pass 23-26 ms (the PWM queue is 25 ms).
## 2026-12-31: hand walkthrough on the board

* **Built, not yet run on the board:** `bench/onboard/walkthrough.py` and its checklist,
  `docs/plans/WALKTHROUGH-PLAN.md` (its own plan; the semi-automated suite comes first). The real MainLoop with BKBM1 (GPIO23) and Break2 (GPIO13)
  on their real pins; battery, HV, DONE and 5 V faked (no power pillar); the heartbeat sent for you.
  Walk speed by default (60 ms kick, 0.5 s Initial Kick so a 2.5 s settle, 3 s spacing, 5 s arm timeout, 1 s
  Coil Off Wait, 2 Hz PWM, 4 s fake charge). Prints every state change with its time. `upload.py` imports it in
  its check.
* **Pauses (C7-C9, same day):** it pauses in every mode state that waits on something (8: Wait for Spacing, Wait
  for Kick, Kick Charge Hold, Wait for Spacing and HV, Damp Charge Hold, Wait for Settle, Wait on its first entry,
  Coil Off Wait), each listing its triggers: sensors, commands, renews, then the ANY STATE ones. A pause during a
  pulse or hold waits for the kick pin to be low and halts the kicker's PIO, so the damp pauses too and goes on
  where it stopped. The shell reed is real (flywired to GPIO28).
* **Semi-automated suite first (decided):** `docs/plans/GUIDED-TEST-PLAN.md`. No runner chart (decided later the
  same day): `bench/onboard/guided.py` and `bench/run_board_tests.py` are built from the plan, not yet run on the
  board. It is for a board with no battery: no flyback, every peripheral and every state change checked. Agreed too: a prompt not done within 30 s is a FAIL, any FAIL ends that test (the next starts on a
  fresh board), the log goes to `bench/results/`.
* **Before the first run:** meter GPIO23 with BKBM1 on 5 V (must read 3.3 V or less); checklist B2 confirms
  `BEAM_ACTIVE_LOW`.
* **Kick stays at 60 ms at walk speed:** the KICK frame and EV_KICK_FIRED / EV_ARM_EXPIRED carry the width in
  2 bytes (65 ms at most). The Initial Kick comes from a constant and is in no event, so it can be 0.5 s.
* **Found:** the slow-motion scenarios never raise `DAMP_INITIAL_KICK_MAX_US` (`fake_board.py`), so their 60 ms
  Initial Kick is capped to 1 ms and their settle is ~5 ms, not the 300 ms the plan's 2026-12-14 results describe.
  Not changed.

### First guided run on the board (2026-12-31 evening)

* **Uploaded and checked:** all 37 files byte-identical on the board (SHA-256), also after a hard reset. `upload.py`
  now imports each bench module after its own soft reset (C11, C12): all three at once run out of RAM.
* **Scenarios:** stopped after 16 of 48 (51 PASS, 0 FAIL). C10 applied and uploaded, not yet rerun.
* **G1 stopped at its first check:** BKBM1 read "blocked" with nothing in it. GPIO23 floats: it follows any pull set
  on it, with the beam clear or blocked, even with the pillars tightened (BKBM, 5 V, GND). On the PCB the BKBM net is
  only U1 pin 35, D25 (BZT52C3V3 Zener to GND) and pillar H9: no pull-up. **Cause found:** the test-jig harness to
  the break-beam board had power and signal swapped (receiver's VCC on the BKBM net, its output on 5 V), so the
  receiver was never powered. No sign of 5 V on the net (GPIO23 read 0 with pull-down and no pull). Its output type
  (open-collector?) and `BEAM_ACTIVE_LOW` still to check.
* **BKBM1 works (2027-01-01):** with the harness pins swapped back, the midplate cable's signal line was faulty.
  Soldered straight on for testing, the beam works, so the receiver survived the swapped harness. The cable still
  needs replacing.
* **Break2 (GPIO13):** the internal pull-up works, the pin follows the switch. The bench switch conducts to GND in
  its "off" position (wired NC or on the other leg), so it reads inverted. Not a firmware issue.
* **Break2 switch broken (2027-01-01):** the wires are still on GPIO13 / GND, but the contact can't be held, so the
  pin chatters high / low. Fixed the same day.
* **Shell reed:** GPIO9 shares the reed's net; without `Pin(9, IN, None)` its reset pull-down holds an open reed at
  0.51 V (ON). `board.py` already does this; `WalkBoard` didn't: fixed (C13).
* **5 V telemetry reads 3.07 V** with 5 V connected: either the rail doesn't reach the sense point or `V5_DIVIDER`
  is wrong (already marked disputed).
* **Open:** a firmware pull-up on GPIO23 (a lost H9 contact floats the pin and can read "blocked"), Henry's call
  once BKBM1's output type is known; the runner counts each guided FAIL twice in its summary (GUIDED END repeats
  them).

## 2026-12-30 (afternoon): Break2 checks moved to the damp, events renumbered, catch latch drawn and coded

### Done (charts, Henry, exported 14:50-16:04)

* **Break2 check moved off the kick** (a fire-time "stuck clear" could be false: the plunger may not be home yet).
  Both checks are in the damp: Initial Kick records `plunger_back_start` (must read back), Start Damping PWM sets
  `break2_ok = plunger_back_start && !plunger_back` (must read clear). `!break2_ok` → one state, Break2 Stuck →
  `EV_BREAK2_FAILURE(reason, HV)`, reason 1 = stuck clear, 2 = stuck back, 3 = else (both wrong). The kick sheet
  doesn't change. This replaces the fire-time check in the morning section below.
* **Damp states renamed:** Stop PWM → Damp Done (kick request, EV_DAMP_DONE as before); Damp Done → Damp Timeout
  (timeout or HV floor) with the new `EV_DAMP_TIMEOUT(reason, hv_before_damp, hv_after_damp)`, reason 1 = timeout,
  2 = HV floor, 3 = both. No hold ms: the Pi knows when it sent the DAMP. EV_BALL_CAUGHT keeps hold ms (how far the
  HV drained in a real catch).
* **`supervisor_tables` (edited in the .drawio, Henry exported):** events renumbered and grouped: 1 BOOT, 2 FAULT,
  3 SAFE_CHG_DONE, 4 CMD_REJECTED, 5 HEARTBEAT_LOST, 6 HEARTBEAT_ACQUIRED, 7 KICK_FIRED, 8 ARM_EXPIRED, 9 DAMP_DONE,
  10 BALL_CAUGHT, 11 DAMP_TIMEOUT, 12 BREAK2_FAILURE, 13 SHELL_FAILURE, 14 SHELL_READING. STATUS byte 1:
  FL_HV_ABOVE_DAMP_MIN gone, FL_ARMED 0x20 (was 0x40), FL_PLUNGER_BACK 0x40 (new). Still 4 bytes.
* **`supervisor.png`, `mode-sm.png`:** event lists in the new order, `plunger_back` → FL_PLUNGER_BACK, armed 0x20.
* **`sensors.png`:** `BKBM2_pin`, `plunger_back`, "Plunger Back (BKBM2 interrupt on either edge, once per pass)",
  the switch / pull-up note (GPIO13).

### Coded (MicroPython, 2026-12-30 evening; `BREAK2-PLAN.md` deleted, git history)

* `constants.py` `BKBM2_PIN = 13`; `board.py` `beam2` with a pull-up.
* `protocol.py`: events renumbered, `EV_DAMP_TIMEOUT` / `EV_BREAK2_FAILURE` and their reasons, USB E lines for
  BALL_CAUGHT / DAMP_TIMEOUT / BREAK2_FAILURE; `FL_ARMED` 0x20, `FL_PLUNGER_BACK` 0x40, `FL_HV_ABOVE_DAMP_MIN` gone.
* `supervisor.py` `status_flags()` takes `plunger_back`, drops the damp-min flag.
* `mode_sm/`: states Break2 Stuck, Damp Done (was Stop PWM), Ball Caught, Damp Timeout (was Damp Done);
  `plunger_back_start`, `break2_ok`, `plunger_returned`, `assign_catch()`; Wait's (3) and (4) as drawn.
* `loop.py`: BKBM2 interrupt (either edge) → Assign Catch, also once per pass; `plunger_back` into the mode inputs
  and STATUS; telemetry `plunger=` `returned=`.
* Bench: `fake_board.py` `beam2` + `set_plunger_back()`; `scenarios.py` renames (DampDone → DampTimeout with
  `EV_DAMP_TIMEOUT`, StopPWM → DampDone), `start_damp()` sets Break2, 4 new scenarios (catch with a latched bounce,
  stuck clear, stuck back, both wrong): 48 in all.
* `CHANGES-v2.md` updated (damp ends, Break2, events, STATUS byte 1, the 100 ms blank gone).
* **Checked:** every file parses, mpy-cross 1.29 passes, line endings CRLF. **Not yet run on the board.**
* Not updated: `protocol.h` / the C port (paused), `sim/` (stale anyway), `to-test/damp-impact-capture/`.
* As drawn: Damp Timeout's and Break2 Stuck's reasons are worked out one pass after Wait / Start Damping PWM, so
  if the other cause turns up in that pass the reason reads 3 (both / both wrong).

### Next

1. Run the 48 board scenarios (`python bench/upload.py --port COM7`, then run_all), with C10 (the
   `scenario_autokick_from_idle` expectation) approved first (applied 2026-12-31).
2. The Pi's decoder must follow the new event numbers and STATUS byte 1.
3. `sim/tests/` are stale anyway (state names from before the mode merge). Henry's call.

### Catch latch (drawn 2026-12-30, 16:27-16:36)

Henry: "I think it's necessary." Assign Catch on mode-sm beside Assign Kick, run by the BKBM2 interrupt
(`plunger_back? → plunger_returned = 1`, latched); Start Damping PWM clears it; Wait (3) = `break2_ok &&
plunger_returned`. Break1 is latched the same way (`kick_assigned`). Without it a plunger that touches home and
bounces back out before the next pass is a missed catch. No gate like `armed`: every way into Wait passes Start
Damping PWM, which clears the latch with the plunger out. Checked the other charts (2026-12-30): DONE and the
KICK / CHIP pins are already latched, the rest are steady or filtered levels; only the beams needed it.

### How often Break2 reports

| Break2 | Initial Kick (must read back) | Start Damping PWM (must read clear) | Event |
|---|---|---|---|
| Working | back | clear | none |
| Frozen "clear", unplugged, not fitted | clear | clear | EV_BREAK2_FAILURE (1) |
| Frozen "back" | back | back | EV_BREAK2_FAILURE (2) |
| Flickering, wired inverted | clear | back | EV_BREAK2_FAILURE (3) |

At most one event per damp, none per kick. A robot without Break2 sends one (1) with every damp.

### Break2 bench checks (before any number is final)

- At Initial Kick (at least 500 ms after the last pulse), the plunger must read "back", or a working beam sends
  EV_BREAK2_FAILURE (1).
- 4 ms after the Initial Kick (Start Damping PWM), the plunger must have cleared Break2, or a working beam sends
  EV_BREAK2_FAILURE (2) (no catches).
- Damp with no ball: `plunger_back` stays 0 for the whole hold (the PWM holds the plunger out). With the latch,
  one blip is a false catch.
- Ball rolled into a damp: the plunger must reach Break2 (if the PWM stops it short of the beam, a catch is never
  seen). It doesn't have to stay there: the latch keeps a bounce.

### Open

* **The hand-switch catch test no longer works:** a catch needs the switch closed at Initial Kick and open within
  4 ms (else `break2_ok = 0`). Stuck clear / stuck back / no Break2 can still be tested by hand; a catch needs the
  real plunger. Henry's call.
* The morning section's "Decided" bullets and the 12-29 hand-switch bullets still describe the fire-time check
  and the old event numbers (12, 13): superseded by this section, not yet rewritten.
* Not guarded, Henry's call 2026-12-30: noise on the beams (resilient; the plunger bounce is the only noise, the
  latch covers it), CAN receive overflow (left to the Rust merge with Steven's code).

## 2026-12-30: dropped-AUTOKICK fix drawn and coded, a catch event proposed

### Done

* **Charts (Henry):**
  * `damp-sheet.png`: Wait (2) is just `new_kick_request`. Arm Expired, its event box and its arrows are gone, and
    Damp Done → De-arm Damp is unlabelled.
  * `supervisor_tables.png`: EV_ARM_EXPIRED's c column is empty. Only the kick sheet's Timeout sends it now (armed,
    no ball within 2 s).
* **Code, to match:**
  * `mode_next_state_logic.py`: Wait (2) without the 100 ms check; Damp Done always goes to De-arm Damp; the
    ARM_EXPIRED branch is gone.
  * `mode_output_logic.py`: Arm Expired's output is gone, and Timeout sends EV_ARM_EXPIRED with c = 0.
  * `mode_sm.py`: the `ARM_EXPIRED` state and name are gone.
  * `constants.py`: `DAMP_BEAM_BLANK_MS` is gone.
  * `protocol.py`: the EV_ARM_EXPIRED comment and the USB E line no longer use c.
* **Bench, to match:**
  * `fake_board.py`: the blank override is gone.
  * `scenarios.py`:
    * Kick during a damp expects Stop PWM on the next pass.
    * The low-HV and no-ball damp kicks don't wait for the blank.
    * The two EV_ARM_EXPIRED checks look at a (the kick width), not c.
    * `scenario_damp_kick_in_blank` is replaced by `scenario_damp_kick_as_it_ends`: the AUTOKICK and HV below 30 V in
      the same pass, and Stop PWM must win and the ball fire.
* **Checked:** every edited file parses, and line endings are CRLF. **Not yet run on the board.**

### Next

1. Run the 44 board scenarios (`python bench/upload.py --port COM7`, then run_all), with C10 (the
   `scenario_autokick_from_idle` expectation) approved first. This is also the "check the current machines" step
   before any Break2 code.
2. `CHANGES-v2.md` lines 163-176 still describe the 100 ms blank and Arm Expired: update them.
3. `sim/tests/` are stale anyway (state names from before the mode merge, e.g. `WaitForMessage`). Henry's call.

### Open questions

* **DAMP duty cap:** the new `supervisor_tables.png` says `capped 5–95 %`, but it was 0.5–95 % and the code has
  `DAMP_DUTY_MIN = 0.5`. Was it on purpose? If yes, set the constant to 5.0; if not, put the chart back.
* **A DAMP re-sent after a catch:** Damp Ready would start a new damp whose Initial Kick pushes the caught ball away.
  Does the Pi keep sending DAMP after the ball is caught? Suggested: Damp Ready → Wait for Spacing and HV only on
  `new_damp_request && breakbeam_on == 0`.
* **Damp settings:** go back to the settings tuned from the RIO 2025 robot. Not yet: a newer robot is coming, so
  don't change them until Henry says.

### A catch gets its own event (EV_BALL_CAUGHT)

Henry: a catch should send its own event, not be ORed into (3). He drew the Ball Caught box on `damp-sheet.png`
(2026-12-30 00:31), then the renumbering and Ball Caught → De-arm Damp (11:20). What's left to draw is in
`docs/plans/BREAK2-PLAN.md`: the (3) label, the event's values, `damp_active = 0`, the event rows, and the two
Break2 checks. Decided 2026-12-30:

* (3) reads the level `plunger_back`, read once a pass like `done`. On a tuned damp the plunger is held out, and the
  ball pushes it home and it stays, so no latch, interrupt or reset is needed (Plunger Watch, `plunger_left` dropped).
* No setting and no 0x2A5 frame: without Break2 the pin reads "clear" forever, so the damp works as today.
* Coil Off Wait stays one 50 ms arrow: once the PWM stops the plunger always comes home (EV_PLUNGER_NOT_BACK and
  `PLUNGER_BACK_MAX_MS` dropped).
* Break2 is checked at the two moments its reading is known, each with a split arrow and a one-pass state that
  sends EV_BREAK2_FAILURE (13):
  * the fire: Kick with PW Assigned records `plunger_back_at_fire`; "clear" → Break2 Stuck Clear (1). Missing,
    unplugged or frozen "clear". The kick is never delayed (the pulse has gone).
  * Start Damping PWM: the plunger is out, `break2_ok = !plunger_back`; "back" → Break2 Stuck Back (2). Frozen
    "back", the likely failure (dirt, misalignment, dead LED all read "blocked"). Wait (3) is
    `break2_ok && plunger_back`, so that damp runs on its timeout instead of ending at once.
  * At most one event per kick and one per damp (the checks look for opposite readings). Henry: one per kick at
    most; a dedicated event is fine. Mounting Break2 the other way round (blocked when out) isn't possible.

The design:

```
Wait --(1) new_damp_request--> Renew Damp
Wait --(2) new_kick_request--> Stop PWM
Wait --(3) break2_ok && plunger_back--> Ball Caught              (new)
Wait --(4) damp_timer >= timeout || HV <= 30--> Damp Done        (was (3))
Wait --(5) hv_adjust_timer >= 25ms--> HV Duty Adjustment         (was (4))

Ball Caught --> De-arm Damp        (next pass, no label)
  outputs:   kicker_action = stop PWM
             event = EV_BALL_CAUGHT(hold ms, hv_before_damp, hv_after_damp)
  variables: (damp_active = 0, hv_after_damp = HV)
```

* **Why (2) comes before (3):** the order only matters when both are true in the same pass. If Ball Caught went first,
  De-arm Damp would clear `new_kick_request` while the mode is still DAMP, so no ANY STATE 2, and the kick would be
  dropped (the same bug as the timeout). With the kick first: Stop PWM → Coil Off Wait (plunger already back) →
  kick. The rule: anything that ends the damp comes after the kick request.
* **Why (3) comes before the timeout:** "caught" says more than "timed out".
* **`chg_hold_mode_ctrl = 0`** (the chart default), like Damp Done: charging starts again at once, which is the point
  of Break2. It's safe with stop PWM in the same pass, because the charger can't raise CHARGE yet: New Charge holds it
  low for 50 ms and the GUARD needs 500 ms since the last charge. Only the states where the coil is or may be on hold
  the charge (Damp Charge Hold to Wait, Renew Damp, HV Duty Adjustment, Stop PWM, Coil Off Wait).
* **Why De-arm Damp, not back to Wait:** Wait holds the charge off, and `plunger_back` stays 1 with the ball
  against the plunger, so (3) would fire again. After De-arm Damp the machine waits in Damp Ready. The AI's AUTOKICK
  changes the mode, so ANY STATE 2 → kick sheet, and Break1 sees the ball and fires.
* **What the Pi can then tell apart:** EV_BALL_CAUGHT = caught. EV_DAMP_DONE then EV_KICK_FIRED = kicked during the
  damp. EV_DAMP_DONE alone = timeout or flat bank. A flickering Break2 shows as EV_BALL_CAUGHT with no ball.


## 2026-12-29: second break-beam (plunger back), new robot

Nothing in the code or charts changed that day. Everything here is a design to draw, or a question; the
dropped-AUTOKICK parts were drawn and coded on 2026-12-30 (above).

### New robot, what the firmware needs to know

* **Second break-beam, `Break2`:** broken when the plunger is back (at rest). It replaces the HV impact detector:
  the damp sees the ball land by the plunger coming back, not by a step in HV. `to-test/damp-impact-capture/` is no
  longer needed for the firmware (keep or delete: Henry's call).
* **The 10-pin connector (Akhil):** CANL, CANH, Break1, Break2, I2C SDA, I2C SCL (IMU), 5 V, GND: 8 of 10 pins used.
  The IMU sits dead centre on the bottom of the baseplate.
* **Power:** two side packs, `2S 18650, 8.4 V max` each, in series as before (lower centre of gravity). The
  baseplate holds the power switch and sends power to the midplate over an XT30, like the motor drivers.
* Answered by Henry: the packs are in series, same voltage as before (`battery_ok` window unchanged). The chicker
  does not read the IMU (nothing changes here).
* **C port paused** (Henry, 2026-12-29): MicroPython only until everything is validated.

Still open (Akhil): **which RP2040 pin is Break2 on with the new midplate?** (For now: Henry's JST, below.) Today used: 2-6, 8, 9, 16-20 (CAN SPI, INT), 23 (Break1),
26-29 (ADC). Polarity: assume low = broken, like Break1 (`BEAM_ACTIVE_LOW`, still "confirm on the bench").

### Chart changes to draw

* `docs/plans/BREAK2-PLAN.md`: the plunger beam (a hand switch on a JST for now).
* Drawn and coded on 2026-12-30 (above): Wait (2) = `new_kick_request`, Arm Expired gone.

Code once drawn (Python only, the C port is paused):

* `mode_next_state_logic.py`, `mode_output_logic.py`, `mode_sm.py`: Wait (3) and Ball Caught, `break2_ok` in
  Start Damping PWM, `plunger_back_at_fire` in Kick with PW Assigned, the two split arrows, Break2 Stuck Back and
  Break2 Stuck Clear.
* `sensors.py` / `loop.py`: the plunger pin read once a pass, handing `plunger_back` to the mode machine.
* `protocol.py`: EV_BALL_CAUGHT (12), EV_BREAK2_FAILURE (13).
* `constants.py`: `PLUNGER_BEAM_PIN = 13` (pull-up, so unplugged reads "clear"); `BREAKBEAM_PIN` stays 23.
* `CHANGES-v2.md` (Break2), `scenarios.py` (new ones: a catch, no Break2, stuck back, stuck clear), `sim/tests/`.

### Break2, not chart changes

**What a broken Break2 does:**

* stuck "clear" (never reads back), unplugged or not fitted: the damp works as today (timeout or kick request);
  every kick sends EV_BREAK2_FAILURE (1).
* stuck "back": `break2_ok = 0` at each damp, so the damp runs on its timeout or kick request, with
  EV_BREAK2_FAILURE (2) once per damp. Kicks still work.
* flickering: false catches end damps early. The Pi sees EV_BALL_CAUGHT with no ball.

**Trying it now: a hand switch as Break2** (Henry, 2026-12-29)

* Break1 stays on the power pillar (GPIO23), as today, so most pins stay the same.
* Break2: a 2-pin JST with GPIO13 (header J5 pin 8) and GND beside it. The switch shorts GPIO13 to GND (closed =
  plunger back); keep it closed "at rest". No protection diode: an optional series resistor in the cable
  (330 Ω-4.7 kΩ).
* Internal pull-up on GPIO13, **only for this switch**, until the Break2 beam board. With the real board: no internal
  pull, like Break1, and check its output never goes above 3.3 V (the RP2040 isn't 5 V tolerant).
* Old midplate / stackup with no JST: the pull-up reads "clear", so the damp works as before.
* Catch: open the switch, send a DAMP; once in Wait, close it. The damp ends (EV_BALL_CAUGHT, hold ms shorter
  than the timeout) and charging starts.
* A kick with the switch open sends EV_BREAK2_FAILURE (1). A DAMP with the switch closed through the Initial Kick
  sends EV_BREAK2_FAILURE (2) and runs to its timeout. A hand can't open the switch within 4 ms of the Initial Kick:
  hold it open before sending the DAMP to test a catch.
* Switch bounce: harmless, Wait leaves on the first "back" it reads.

**Ideas only (not proposed yet):**

* Kick proof: after `fire PW`, the plunger must leave the beam within a few ms. "Pin pulsed, plunger never moved"
  catches an open solenoid or dead IGBT that the KICK pin check can't see.
* Plunger travel time per kick (fire to back) in EV_KICK_FIRED: a per-kick number tied to launch speed, for the
  per-robot calibration. Unproven, needs measuring against vision.
* Don't arm a kick while the plunger is still out (a kick from a forward plunger is weak); a plunger not back long
  after a kick = jammed.
* Wait for Settle on `plunger_back == 0` instead of the 4 ms (5 x PW) guess.
* A STATUS flag for `plunger_back`: byte 1 is full (0x01-0x80), it needs another byte.

**First bench checks with the real beam (before any number is final):** the plunger clears Break2 within 4 ms of
the Initial Kick (or `break2_ok = 0` on a working beam); stop PWM to `plunger_back = 1` well under Coil Off Wait's
50 ms (or a kick during a damp sends EV_BREAK2_FAILURE (1)). Damp with no ball: `plunger_back` must
stay 0 for the whole hold (the PWM holds the plunger out). Ball rolled down a ramp into a damp: `plunger_back` must
read 1 and stay there, and the plunger must reach Break2 (if the PWM stops the plunger short of the beam, a catch is
never seen).

### Kick calibration, from Matthew (2026-12-21)

* Measure the spread between 2-3 robots before building it per robot: if they match, one shared table is simpler
  and saves calibration time.
* Not the star pass for one-touch: angled one-touch kicks behave differently. Two robots back and forth instead
  (easier to control the speed at contact too). Henry: with a damp the robot can turn first, so a damped kick is a
  straight back-and-forth anyway; Matthew: yes, just not one-touch star passes.
* Open: most of the AI's play is angled one-touch shots, so they still need calibrating, as their own case after
  the straight one. `to-test/kick-speed-calibration/` still has the pentagram schedule: not changed until Henry
  decides.

### Chart intent review (not done yet)

What has been checked so far: the code against the charts (every arrow of both machines run in the simulator,
2026-10-26, and on the board, 2026-12-22), plus intent problems found along the way (the kick-cancel gap, the reed
unplug, trusting the driver). Not done: a list of what we want the chicker to do in a match, walked through the
charts one situation at a time. Proposed: write the situations first (damp then kick, one-touch, catch then charge,
command changes mid-action, ball already in the beam, low battery mid-damp, CAN lost, ...), each with what should
happen, then trace each through the PNGs and write down where a chart does something else.

Found so far: the dropped AUTOKICK at the end of a damp (fix drawn on `damp-sheet.png` 2026-12-30).

## 2026-12-22: every scenario on the board, no battery

State at the end of the session: `bench/onboard/scenarios.py` went from 22 to 44 scenarios (uncommitted), run on the
board (COM7, USB only, battery unplugged) at the real timings: **203 checks, 1 failed** (a wrong expectation in the
test, C10 below). Nothing in `rp2040firmware/` changed.

How to run it again, from `Chicker/firmware` (Thonny closed, no backup needed):

```
python bench/upload.py --port COM7
mpremote connect COM7 soft-reset + exec "import sys; sys.path.insert(0, '/onboard'); import scenarios; scenarios.run_all(False)"
```

What the 44 scenarios now cover:

* Every arrow of the mode machine (measured on the board), every state and fault of the charge machine, the safe_chg
  branch included.
* Every power-stage fault, with the read-back faked (a broken line can't be made on the bench): CHARGE and ~DISCHARGE
  read-back, charge + dump together, fire while charging, driver self-test, no pulse / stuck high after a fire,
  pulse / stuck high after a stop, stuck high at rest. Each one: the right EV_FAULT, `power_disabled` latched, the
  real CHARGE, ~DISCHARGE and kicker pins safe, the loop still running and refusing commands (no crash).
* Ready lost mid-action (battery during a hold, shell while armed), sheet switches (CHARGE during a hold, DAMP while
  armed, AUTOKICK from Idle), the kick width cap, reed unplugged, bad value / unused ID / repeat rejects, the old
  0x2AA frame, the battery window and hysteresis, the CAN init fault.

Not covered, on purpose:

* F_CRASH: `main.py`'s crash path never hands back to the test. By hand: Stop in Thonny while `main.py` runs, the
  pins go safe and the code blinks.
* REJ_UNHANDLED: only a broken decoder can reach it.
* The real KICK and CHIP pins: the scope (BOARD-TEST-PLAN step 6).
* The ANY STATE arrows from every state: tested from a few states each.

### C10 (applied 2026-12-31)

**C10, `scenario_autokick_from_idle`** (the one failure; Henry: the first boot only does something battery related
once it charges). Straight after boot, Idle leaves the charge machine in Wait
for Bat, not Inhibited (it only reaches Inhibited after charging once). Dumping either way, the rest of the scenario
passed. Change:

```python
# before
    bench.wait_until_ready()
    bench.check_state("charge", "Inhibited")
# after
    bench.wait_until_ready()

    # never charged since boot, so Idle leaves it in Wait for Bat (dumping)
    bench.check_state("charge", "WaitForBat")
```

### To draw

**1. `power-stage.png`: check the KICK / CHIP pin against what was commanded, not against the driver** (proposed
2026-12-22, replaces the "pick the code from what is pending" idea, rejected as a bandaid).

Why: every pin check is gated on `driver_idle` (Driver Checks, Not Proven), the driver's own word, which can't be
trusted. A hung driver hides a stuck pin, a glitch pulse at rest goes unseen (at rest only `pin_high` is read), and
a stuck pin after a fire or stop is reported as `F_STUCK_HIGH_AT_REST` (the driver is idle long before the 10 ms
checks; `scenario_stuck_high_after_stop` gets code 16 on the board, `F_STUCK_HIGH_AFTER_STOP` is never sent).
The new checks use only the power stage's own record of what it commanded and the pin (Board Pin Checks, Proven).

**Kick/Chip Action, keep:** Start → `power_disabled?` (True → force safe) → `selftest_ok?` (False →
`F_DRIVER_SELFTEST`). The self-test can only stop the board, never let something through.

**Kick/Chip Action, remove** (everything between `selftest_ok?` True and `action?`):

* `pulse_pending && time since fire_time > 10ms?`, `(pulse_pending = 0)`, `pulse_rise_seen?` →
  `F_NO_PULSE_AFTER_FIRE`, `pulse_fall_seen?` → `F_STUCK_HIGH_AFTER_FIRE` and its `power_disabled = 1`.
* `stop_pending && time since stop_time > 10ms?`, `(stop_pending = 0)`, `pulse_rise_seen?` → `F_PULSE_AFTER_STOP`,
  `pin_high?` → `F_STUCK_HIGH_AFTER_STOP` and their `power_disabled = 1`.
* `driver_idle && pin_high?` → `F_STUCK_HIGH_AT_REST` and its `power_disabled = 1`.

**Kick/Chip Action, in their place,** three checks in this order (each `power_disabled = 1` goes to force safe as now):

```
firing && now > fire_end_time?
   True  -> (firing = 0) -> pulse_rise_seen?
                               False -> event = EV_FAULT (F_NO_PULSE_AFTER_FIRE) -> power_disabled = 1
                               True  -> pulse_rise_reset = 1 -> next check
   False -> next check

holding && now > hold_end_time?
   True  -> (holding = 0) -> pulse_rise_reset = 1 -> next check
   False -> next check

!firing && !holding?                    (nothing commanded, so the pin must be quiet)
   True  -> pin_high?
               True  -> event = EV_FAULT (F_STUCK_HIGH) -> power_disabled = 1
               False -> pulse_rise_seen?
                           True  -> event = EV_FAULT (F_UNEXPECTED_PULSE) -> power_disabled = 1
                           False -> action?
   False -> action?
```

**`action?` branches:**

* fire PW: unchanged up to `{driver} = action`; the last box `(pulse_pending = 1, stop_pending = 0, fire_time = now)`
  becomes `(firing = 1, fire_end_time = now + PW + margin)`.
* start PWM: `(pwm_started = 1)` goes. `charge_on?` as now, then the latch reset → `{driver} = action` →
  `(firing = 1, fire_end_time = now + one PWM period + margin, holding = 1, hold_end_time = now + duration + one
  segment)`. The firing part keeps today's "did the hold start pulsing" check.
* renew PWM (new branch, today it falls into "else"): `{driver} = action` → `(hold_end_time = now + duration + one
  segment)` → End.
* stop PWM: `{driver} = action` → `holding?`: True → `(holding = 0)` → `pulse_rise_reset = 1` → End; False → End.
  This replaces `pwm_started?` and `(pulse_pending = 0, stop_pending = 1, stop_time = now, pwm_started = 0)`. No 10 ms
  wait: the next pass's third check judges the pin. A kick pulse in flight when a stop comes is covered by its firing
  window.
* else (none, set duty): unchanged.

**Pins, Conditions box:** in `chg_allowed`, `kicker_idle && chipper_idle` becomes `!firing && !holding` for both
drivers. A pin left high is already a fault earlier in the same pass, so "pin low" isn't needed there.

**Header and notes:** INPUTS loses `kicker_idle`, `chipper_idle` (Driver Checks keeps the self-tests) and
`pulse_fall_seen` (nothing reads it); OUTPUTS loses `pulse_fall_reset`. The Kick/Chip Action note loses
`driver_idle = kicker_idle / chipper_idle` and says `firing`, `fire_end_time`, `holding`, `hold_end_time` are per
driver. New constants: `margin` (~1 ms, bench number) and `one segment` (25 ms, the PWM segment).

What it gives: one check per fault. A stuck pin is always `F_STUCK_HIGH` (after a fire, a stop or at rest); a pulse
with nothing commanded is always `F_UNEXPECTED_PULSE`, glitches at rest included (not caught today); a hung driver is
caught by what it does to the pin (left high, pulsing by itself) or, dead with the pin low (safe, no energy), at the
next fire as `F_NO_PULSE_AFTER_FIRE`. As fast as today: the next pass after the pulse is due to end.

Once drawn (not before): `power_stage.py`, `power_stage.c`, the fault numbers (12 kept, 14 → `UNEXPECTED_PULSE`,
16 → `STUCK_HIGH`, 13 and 15 retired, team item T-4), and the kicker-pin scenarios (a real high pin for the stuck
cases, a new glitch-at-rest scenario). `loop.py`'s garbage-collection timing still reads `pwm_running`, not a safety
check.

**2. `sensors.png`, the shell box: unplugging the reed drops Ready** (measured 2026-12-22). The reed reads 0 V (on),
1.65 V (off) or 3.3 V (unplugged). Unplugged, the 500 ms average climbs through the 1.2-2.5 V "off" band: on the
board the reading was "off" for 523 ms before "disconnected", and the board went Not Ready (bank dumped, kick
disarmed). Plugging it back in does the same on the way down. A false "off" costs a kick, so it must not happen.
The fix: 3.3 V samples carry no on/off information, so they never enter the average.

* Each 10 ms sample: raw >= 2.5 V counts as a disconnected sample and is left out of the average; under 2.5 V resets
  that count and goes into the average as now.
* 5 disconnected samples in a row = "disconnected"; otherwise the average decides on / off with today's thresholds.
* Unplugged with the shell on: the average stays near 0 V, the reading goes straight from on to disconnected. Plugged
  back in: the average carries on from where it was, nothing restarts, no blip. A loose connector chattering between
  0 V and 3.3 V leaves the average alone.
* No new false "on": a shell taken off while the reed was unplugged reads "off" ~0.65 s after the reconnect, the same
  delay as taking it off normally. Vibration is filtered exactly as now (a bouncing reed only gives 0 V and 1.65 V).
* The 2.5 V and the 5 samples are bench numbers: one shake test before they are final.
* Once drawn: `sensors.py` and the C port, and `scenario_shell_disconnected` turns its "info" line into a check
  (no Not Ready on the way).

### Open, not urgent

* **The three `raise`s in `kicker.py`** (lines 54, 62, 72: clock not whole MHz, kick width, damp frequency) still end in
  F_CRASH. Renew Command caps width and frequency first, so they shouldn't fire. Latching a power-stage fault instead
  is a small chart change, if wanted.
* **Loop headroom.** Slowest pass ~21.5 ms in every scenario (2026-12-14: 14-17 ms), average ~2.65 ms (was ~2.1 ms),
  one pass of 26.3 ms (`scenario_driver_selftest`, no damp running). Inside the 25 ms PWM queue, no underruns, but
  little room: find what grew before a real damp.

## 2026-12-20: fault instead of crash, cancelling a kick during a damp

State at the end of the session: **drawn by Henry and coded** (Python and the C port, uncommitted). C tests:
138 checks, 0 failed, including a new one that fails without C1. Not run on the board.

Coded from the charts:

* `mode-sm.png`, C1: Renew Command's DAMP clears `new_kick_request` (`mode_sm.py`, `mode_sm.c`). C2: the
  `new_kick_request = 0` added to Not Ready, Idle and Charge earlier in the session are back out (chart only).
* `power-stage.png`: `crash_pending` → `power_disabled` (latched until a reboot, to the supervisor). The Crash Check,
  `PowerStageError` and the raise are gone; `run_actions` now clears the event and takes the HV each pass. Force safe
  runs every pass while disabled (`kicker.shutdown()` repeats are harmless: already locked out, pin re-driven low).
* `supervisor.png`: `update_ready` takes `power_disabled`.
* Not on a chart: `loop.py` blinks the fault code with the lit pause for `power_disabled` too; `main.py` only crashes
  on a Python exception (F_CRASH). Comments, `CHANGES-v2.md`, `BOARD-TEST-PLAN.md` (an injected power-stage fault in
  Session 1's safety paths), the C README, the bench profile list and `sim/tests/test_l4_power_stage.py` follow.

Left on the charts:

* `mode-sm.png`: the note under the Kick Mode Connector is answered by C1, remove it.
* `power-stage.png`: the "faulted state not a firmware crash" note is answered, remove it. `power_disabled` is
  missing from the OUTPUTS list (e.g. "1 = a fault, everything forced safe; latched until reboot (to [Supervisor])").

### Also from the 2026-12-20 meeting

* **Rust, probably, merged with our charts.** The team is probably moving the firmware to Rust: Steven Guido has
  `origin/rust-firmware` (last commits 2026-07-12: a built-in bring-up self-test, first hardware PASS, a runtime
  charge ceiling, CHIP gated behind `config::CHIP_INSTALLED`). Not final. Steven's branch doesn't replace ours: the two
  are merged, and the flowcharts stay the design. The state machines come from the charts; what Steven's branch has
  that the charts don't (self-test, charge ceiling, CHIP gate, flashing) is weighed piece by piece and drawn on a
  chart if it stays. Until Rust is final, the C port (`rp2040firmware_c/`) stays in step with the charts but gets no
  new parts. Next: compare Steven's branch with the charts, part by part: what it has that the charts don't, and
  which chart rules it is missing.
* **Kick calibration, TIGERs method.** Henry talked to TIGERs people on Discord. GitHub Copilot drafted
  `to-test/kick-speed-calibration/BALL-CALIBRATION-FIT-PLAN.md` on 2026-12-19 from their 2026 TDP (section 2.3, PDF
  in the same folder, both untracked). It adds a fit of the whole vision track per kick, beside the endpoint-timing
  fit (`kick_calibration_fit.py`). Rewritten by Claude on 2026-12-20 after checking it against the paper: what
  TIGERs do (CMA-ES, average of kept kicks, 2σ drop, diagonal kicks, in-match median of 31), `k_switch` fitted (the
  paper puts it at 0.58–0.71; Rustware's 0.685 is high), and how it merges: **the launch speed comes from the
  track fit**, so it no longer depends on the Pi clocks or the kick offset; "Timing a pass" becomes the check.
  Merge agreed and applied on 2026-12-20 to `AI-SIDE-CHART-PLAN.md`, `KICK-SPEED-TABLE.md`, `BALL-MODEL.md` (list in
  the plan's "What changed where"). The track file already keeps every vision frame of the test.
* **The autoref is out** (decided 2026-12-20, `AUTOREF-KICK-SPEED-NOTES.md`). Andre (TIGERs) on Discord: the TIGERs
  autoref fits the same model with the slow-downs fixed at vision's broadcast numbers, so its `vel` can't calibrate
  them. Andre also said TIGERs fit speed samples (the positions differentiated); our plan fits positions (less
  noise) plus the chicker's fire time as a weighted pull on the launch time, and tries the speed samples on the
  simulator. Still to build: the track fitter and its simulator test.

### 1. Fault instead of crash (reviewers' request)

**Before 2026-12-20.** Any power-stage fault (codes 11-19) set `crash_pending`. The next pass's Crash Check raised
`PowerStageError`, and `main.py` forced every pin safe and blinked the code until a power cycle. Any other Python
exception still does the same with F_CRASH (6). Once crashed, STATUS stops: to the Pi a crashed board looks the same as a
cut CAN wire, and nothing can bring it back mid-match.

**The idea.** Keep the board doing nothing, but keep the loop running. The charge machine's Disabled state is the
pattern: one-way, loop still runs, STATUS still goes out with the fault in byte 3, LED blinks with the lit pause.

* Power stage (done): `crash_pending` became a latched `power_disabled`. Its True branches keep going to Force safe
  every pass, so the pins stay safe without trusting the machines.
* **Not done, not drawn:** `main.py`, F_CRASH (a real code bug): pins forced safe as now, but instead of only
  blinking, a small loop keeps sending STATUS with fault 6 and feeds the watchdog.

**Decided 2026-12-20: `!power_disabled` is in the supervisor's Ready gate** (drawn). Henry's doubt was that the power
stage already refuses everything, so nothing would happen anyway. Why it's in:

* The Pi gets REJ_NOT_READY instead of its commands being accepted and silently doing nothing.
* The mode machine goes to Not Ready (stop PWM, `chg_stop_mode_ctrl = 1` every pass) and STATUS byte 0 shows it.
* Without it the charge machine keeps asking for CHARGE, never gets it, and faults F_CHG_NOT_GRANTED after 1 s.
  STATUS byte 3 keeps the latest fault, so that would hide the power-stage code that started it.

**Undecided: how to get back from a fault.** As built, `power_disabled` only clears on a reboot (power cycle). Recommendation: no automatic clear (these faults are pins not behaving,
and `kicker.shutdown()` is one-way on purpose, only a reboot re-runs its self-test). Options:

* a new reboot frame from the Pi (`machine.reset()`): clean boot, self-tests run again, the Pi decides when
  (recommended);
* stay latched until a power cycle, just without crashing.

### 2. Cancelling a kick asked for during a damp

**Already works.** Something only fires from a state (Kick with PW Assigned, Initial Kick, Start Damping PWM, Renew
Damp), and ANY STATE 1 and 2 are checked before every state's own arrows, every pass. Stop PWM sets
`mode = MODE_AUTOKICK`, so in Stop PWM, Coil Off Wait, Wait for Kick and Kick Charge Hold an IDLE, CHARGE or DAMP
leaves the kick sheet, up to the very pass it would fire. Leftover variables can't fire anything: `armed` is an
output (0 unless the state sets it), and `new_kick_request` / `kick_assigned` are cleared by De-arm Kick or De-arm
Damp before anything reads them.

**The gap (fixed by C1, drawn and coded).** AUTOKICK, then DAMP, while still in the damp (Initial Kick to Wait: `damp_active = 1`,
`mode` still MODE_DAMP). The mode is the same, so ANY STATE 2 doesn't fire; Renew Command sets `new_damp_request = 1`
but leaves `new_kick_request = 1`. Wait takes (1) Renew Damp, then on the next pass with no command (2) Stop PWM, and
the kick fires. The AI changing its mind back to a catch doesn't cancel the kick.

* **C1 (drawn):** Renew Command's MODE_DAMP box adds `new_kick_request = 0`, so the latest command wins.
* **C2 (drawn):** take out the `new_kick_request = 0` added to Not Ready, Idle and Charge, and the note. Harmless,
  but they don't close the gap and nothing reads what they clear: every way into the kick sheet comes with an
  AUTOKICK that sets it to 1 that pass, every way into the damp passes De-arm Damp, which clears it.
* A kick cancelled this way sends no EV_ARM_EXPIRED, the same as one cancelled by IDLE or CHARGE today.

**Answered.** AUTOKICK must not clear `new_damp_request`: Wait's (1) beats (2), so a waiting damp request is always
used up first, and the kick sheet never reads it.

**Declined 2026-12-20.** Merging `new_kick_request` and `new_damp_request` into one `request` (none / kick / damp).
Henry keeps the two booleans.

**Parked.** A table on the mode page of the variables that steer arrows (set by / cleared by / read by):

| Variable | Remembers | Set by | Cleared by | Read by |
|---|---|---|---|---|
| `new_kick_request` | an AUTOKICK not acted on yet | Renew Command (AUTOKICK) | Renew Command (DAMP), Kick with PW Assigned, Timeout, De-arm Damp | Kick Ready, Wait (2), Damp Done |
| `new_damp_request` | a DAMP not acted on yet | Renew Command | Wait for Spacing and HV, Renew Damp | Damp Ready, Wait (1) |
| `kick_assigned` | the beam saw the ball while armed | Assign Kick | De-arm Kick, De-arm Damp | Wait for Kick |
| `damp_active` | the damp has started: an AUTOKICK is a kick, not a switch | Initial Kick | Stop PWM, Damp Done, Not Ready, Idle, Charge | Which Mode? |
| `mode` | the mode the Pi last switched to | Not Ready, Idle, Charge, De-arm Kick, De-arm Damp, Stop PWM | (only overwritten) | ANY STATE 2 |

The other variables can't decide whether the kicker fires: the settings (PW, damp settings) set how hard or how
long, the timers only feed arrows already drawn, and `kick_fired_pending`, `kick_fire_time`, `hv_before/after_kick`
and `hv_before/after_damp` only fill in events.
