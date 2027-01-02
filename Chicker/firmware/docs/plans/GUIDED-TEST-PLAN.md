# Guided board test (semi-automated) — plan

Decided 2026-12-31. Built before the manual walkthrough is used (`WALKTHROUGH-PLAN.md`, kept as its own plan).
No runner chart (decided 2026-12-31): the runner is a straight line and a loop over the steps, so
`bench/onboard/guided.py` and `bench/run_board_tests.py` are built from this page. The test steps stay as the
tables below: each test is a straight line.

## What it is

The suite drives the board itself: it sends every command and checks every state, event and time on its own
(PASS / FAIL). It only asks you for what it can't do: the real sensors. While it waits for you it pauses, so no
timer on the board races your hand. At the end the PC checks every state change against the arrows on the
firmware's charts.

* **Runs at real speed,** with the chart's numbers: 500 µs kick, 800 µs Initial Kick, 4 ms settle (5 × PW),
  500 ms spacing, 2 s arm timeout, 50 ms Coil Off Wait, 30 kHz PWM, duty adjusted every 25 ms, the damp's
  1000 ms timeout. (The walkthrough is the slow one.)
* **Real pins:** BKBM1 (GPIO23, powered from 5 V), Break2 (GPIO13, a switch to GND, internal pull-up), the shell
  reed (flywired to GPIO28, ADC).
* **Faked (no battery, power pillar removed):** battery, HV, DONE and 5 V (`fake_plant.py`), and the Pi's 5 Hz
  heartbeat. The kicker drives the CAN LED; the real KICK pin is held low.
* **Before the first run:** meter GPIO23 with BKBM1 powered (3.3 V or less); `python bench/upload.py --port COM7`.

## The runner

Two parts: `bench/onboard/guided.py` on the board, `bench/run_board_tests.py` on the PC.

### PC: `python bench/run_board_tests.py --port COM7`

1. Runs `scenarios.run_all(False)` (the 48 automatic scenarios), then `guided.run_all()`, one mpremote run each
   (`--guided-only` skips the scenarios). The prompts show in this terminal. No typing: the suite waits on the
   sensors themselves.
2. Saves everything the board printed to a log file.
3. **Chart check:**
   * Reads the arrows from `mode-sm.png`, `kick-sheet.png`, `damp-sheet.png` and `charge-sm.png` in
     `flowcharts/fw-flowcharts/pngs/` (the XML inside each PNG), never from a hand-copied table.
   * A box name becomes a state name by dropping spaces and hyphens (`De-arm Damp` → `DeArmDamp`). Boxes that are
     actions (`chg_hold_mode_ctrl = 1 ...`) aren't states and are skipped.
   * Hand-written in the script, the only part that is: the connectors (Kick Mode Connector → De-arm Kick, Damp
     Mode Connector → De-arm Damp, Kick during Damp Connector → Wait for Kick), the ANY STATE boxes, and the four
     charge faults whose box names differ from the code's (`overvoltage fault` = `FaultOvervoltage`,
     `UVLO/thermal fault` = `FaultUVLOThermal`, `Too slow to charge fault` = `FaultTooSlow`,
     `Charge not granted fault` = `FaultNotGranted`).
   * Every state change the board logged must be an arrow on a chart, or FAIL naming it.
   * Every chart arrow no test took is listed as not covered.
   * It checks which arrows are taken, not their conditions: the conditions are what the tests' own checks and
     times are for.
4. **Summary:** PASS / FAIL counts (scenarios, guided), the chart check, the arrows not covered.

### Board: `guided.run_all()`

Each test runs on a fresh board (a new stand-in board and MainLoop, as in `scenarios.py`), then every pin is made
safe. Every state change is printed as a log line for the PC. A test is a list of steps; each step is one of:

| Step | What the suite does |
|---|---|
| **Command** | sends a frame through the same decoder as CAN: `charge`, `idle`, `kick`, `damp`, a renew; or sets a fake input: battery off, heartbeat off, HV |
| **Prompt** | pauses, prints `DO: ...`, waits until the real sensor shows it, then resumes (below). The shell prompts don't pause: the firmware's shell filter has to run to see the reed, and nothing is timing in Idle |
| **Do nothing** | prints `do nothing`, runs on without pausing (an arm timeout, a damp timeout) |
| **Expect** | runs until the machine is in the expected state: PASS with the measured time, or FAIL if late. Also checks events (code and values) |

**Pause and resume** (the walkthrough's, shared):

* Pause: the firmware's clock stops (every module's `utime` is swapped for one that can stop). If a pulse or a
  damp hold is under way, it waits for the kick pin to read low, halts the kicker's PIO, and reads the pin
  again; if it rose in between, it restarts the PIO and tries again. So a damp pauses too, the pin low.
* While paused the pin interrupts still run, so Assign Kick and Assign Catch latch as on the robot.
* Resume: the PIO first, from where it stopped (same segment, same budget, no underrun), then the clock.
* The paused time is never counted in any timer or in any measured time.

**What a prompt waits for:**

| Prompt | Done when |
|---|---|
| block / clear BKBM1 | the firmware's beam reading changes (the beam interrupt) |
| close / open Break2 | `plunger_back` changes (the BKBM2 interrupt) |
| tap Break2 | closed, then open again |
| shell off / on, unplug / plug the reed | the firmware's own shell reading changes (its 500 ms filter, running) |

**Timing check (as `scenarios.py`):** a timed arrow is never early, and late by at most two loop passes (one to
see the input, one to act on it).

### When a step fails (agreed 2026-12-31)

* A prompt that isn't done within **30 s** is a FAIL ("no action"); that test ends and the next one starts.
* Any other FAIL ends that test too; the next test starts on its fresh board.
* The log goes to `bench/results/` with the date in its name.

## The tests

Every test starts in Charge Mode with the bank charged (the suite sends `charge` and waits for Assuming Charged),
unless it says otherwise. "Expect" times are the firmware's own (paused time not counted).

### G1. Sensors

Starts in Idle.

| # | Suite does | You do (prompt) | Expect |
|---|---|---|---|
| 1 | — | block BKBM1 | beam reads ball. **The other way round = `BEAM_ACTIVE_LOW` is wrong: stop** |
| 2 | — | clear BKBM1 | beam reads clear |
| 3 | — | close Break2 | `plunger_back` = 1 |
| 4 | — | open Break2 | `plunger_back` = 0 |
| 5 | — | shell off | shell reading off |
| 6 | — | shell on | shell reading on |
| 7 | — | unplug the reed | shell reading unplugged |
| 8 | — | plug it back | shell reading on |

### G2. Kick from the real beam

| # | Suite does | You do (prompt) | Expect |
|---|---|---|---|
| 1 | `kick 500` | — | De-arm Kick → Kick Ready → Wait for Spacing → Arm Kick → Wait for Kick, armed |
| 2 | — | block BKBM1 | Kick Charge Hold → Kick with PW Assigned → De-arm Kick; `EV_KICK_FIRED` a = 500 |
| 3 | — | clear BKBM1 | — |

### G3. Arm timeout

| # | Suite does | You do (prompt) | Expect |
|---|---|---|---|
| 1 | `kick 500` | — | Wait for Kick |
| 2 | — | do nothing | Timeout 2000 ms after the `kick`; `EV_ARM_EXPIRED`; De-arm Kick |

### G4. Ball already in the beam when the kick arms

| # | Suite does | You do (prompt) | Expect |
|---|---|---|---|
| 1 | — | block BKBM1 | — |
| 2 | `kick 500` | — | Arm Kick → Wait for Kick, assigned by the once-per-pass beam check → Kick Charge Hold → fires; `EV_KICK_FIRED` |
| 3 | — | clear BKBM1 | — |

### G5. Damp catch

| # | Suite does | You do (prompt) | Expect |
|---|---|---|---|
| 1 | — | close Break2 (plunger at rest) | — |
| 2 | `damp 30000 12 1000` | — | De-arm Damp → Damp Ready → Wait for Spacing and HV → Damp Charge Hold → Initial Kick (reads back) → Wait for Settle |
| 3 | — | open Break2 | Start Damping PWM after 4 ms → Wait, `break2_ok` = 1, no Break2 Stuck |
| 4 | — | close Break2 | Ball Caught → De-arm Damp → Damp Ready; `EV_BALL_CAUGHT` a = hold ms |

### G6. Bounce (the catch latch)

As G5, but step 4 is **tap Break2** (close and open). Expect Ball Caught all the same: Assign Catch latched it.

### G7. Break2 stuck clear

| # | Suite does | You do (prompt) | Expect |
|---|---|---|---|
| 1 | — | open Break2 | — |
| 2 | `damp 30000 12 1000` | — | Initial Kick (reads clear) → Wait for Settle |
| 3 | — | do nothing (leave it open) | Start Damping PWM → Break2 Stuck; `EV_BREAK2_FAILURE` a = 1 → Wait |
| 4 | — | close Break2 | no Ball Caught (`break2_ok` = 0) |
| 5 | — | do nothing | Damp Timeout 1000 ms after Start Damping PWM; `EV_DAMP_TIMEOUT` a = 1 |

### G8. Break2 stuck back

As G7, but step 1 is **close Break2** and step 3 leaves it closed: `EV_BREAK2_FAILURE` a = 2; no catch; Damp
Timeout.

### G9. Break2 both wrong

As G7, but step 3 is **close Break2** during the settle: `EV_BREAK2_FAILURE` a = 3.

### G10. Kick during a damp, the real beam

| # | Suite does | You do (prompt) | Expect |
|---|---|---|---|
| 1–3 | as G5 | as G5 | Wait, `break2_ok` = 1 |
| 4 | `kick 500` | — | Damp Done; `EV_DAMP_DONE` a = hold ms → Coil Off Wait → Wait for Kick after 50 ms, armed |
| 5 | — | block BKBM1 | Kick Charge Hold → Kick with PW Assigned → De-arm Kick; `EV_KICK_FIRED` |
| 6 | — | clear BKBM1 | — |

### G11. Shell (the real reed)

Starts in Idle.

| # | Suite does | You do (prompt) | Expect |
|---|---|---|---|
| 1 | — | shell off | Not Ready after the shell filter |
| 2 | — | shell on | Idle Mode after the shell filter |
| 3 | — | unplug the reed | `EV_SHELL_FAILURE`; stays in Idle Mode |
| 4 | — | plug it back | — |

Everything that needs no hand (charge faults, power-stage faults, bad frames, renews and ANY STATE arrows with no
sensor in them) stays in `scenarios.py`, which the PC runs first.
