# Board test plan (written 2026-10-26, updated 2026-12-12)

Plan for the first sessions on the real board (USB only, then the bench with the battery).

## Where things stand

Updated 2026-12-12.

* Branch `chicker-fw-v2-sim`, last commit `3b5ac71` (reed switch, 2026-12-11). Board files are in
  `rp2040firmware/` (`state_machines/`, `hardware/`, `comms/`).
* The firmware is built from Henry's reviewed charts (`docs/reviews/*-STATE-MACHINE-REVIEW.md`, `flowcharts/*-v2.*`).
  The state machines were rewritten on 2026-12-04 (one state per chart box) and the shell reed check was added.
* Simulator: the last full run (2026-10-26, before that rewrite) passed 90 tests, 3 skipped (bench rehearsal):
  `sim/results/test-run-2026-10-26.txt`. Not re-run since.
* Design: the charts in `flowcharts/fw-flowcharts/pngs/` are the source.
* Summary for the team: `docs/CHANGES-v2.md`.
* **Never run on the real board yet.** The simulator runs the firmware under normal desktop Python, not MicroPython
  on an RP2040, so everything below is about closing that gap safely.

## Session 1: Suite 1, the board on USB only (Claude runs it)

No battery connected, so the LT3750 has no supply and no high voltage can be made.

### Before starting (Henry)

- [ ] Board, USB cable, multimeter at hand; **battery disconnected**.
- [ ] **Check with the meter that the cap bank reads 0 V** before plugging in (it may hold charge from an earlier
      session, and without a battery the dump circuit may not be able to empty it).
- [ ] Tell Claude the COM port (Device Manager → Ports) and **close Thonny** (it holds the port).
- [ ] OK for Claude to `pip install mpremote` and to back up then replace the files on the board.

How Claude talks to the board: `mpremote` from the terminal (copy files, run code, capture everything the board
prints). Henry keeps using Thonny the rest of the time; the two just can't hold the port at the same time.

### Steps

1. **Back up the board.** Copy every file currently on it into a backup folder on the PC first.
2. **Identity.** MicroPython version, whether `rp2.DMA` exists (needed for the HV ball-hit captures), CPU clock
   (`machine.freq()`), free RAM after boot, reset cause.
3. **Deploy for testing.** Everything in `Chicker/firmware/rp2040firmware/` (files and folders, see README Deploy), with the watchdog off for this
   session (`WATCHDOG_MS = 0`): the watchdog arms 1 s after a 3 s boot window and would reset the board whenever the PC
   interrupts it. The watchdog itself gets its own deliberate test (step 8).
4. **Does it run on MicroPython?** Import every module, boot the firmware, check for errors that the simulator can't
   catch: syntax MicroPython doesn't support, `micropython.const`, integer / clock-wrap behaviour, memory.
5. **Self-tests on real hardware** (Henry: all pins can be set, all tests can run): the kicker PIO self-test, the
   MCP2515 CAN loopback, pin read-back of CHARGE / ~DISCHARGE / KICK at their boot levels.
6. **Real timing.** Main-loop pass time, worst case and jitter; must stay well under 
   the 25 ms PWM segments. RAM use over a few minutes (no leak).
7. **The state machines on the chip, with fake inputs** (agreed with Henry: test the functionality on real hardware
   rather than in the simulator). Two levels:
   - **7a. Scripted inputs (cheap, first).** Call the charge and mode machines directly with hand-made input snapshots
     ("DONE rises at 12 ms", "HV reads 225 V", "battery gone", "a DAMP frame arrives") and check every state and
     failure path: battery loss, heartbeat loss, UVLO / too slow / overvoltage → Disabled → Locked, bad frames, command
     spam, AUTOKICK / DAMP renew, the 2 s arm timeout, the damp's low-HV exit (no max hold since 2026-12-13). No physics needed; proves the logic
     runs the same on the RP2040 as in the simulator.
   - **7b. A small fake plant on the chip (Henry's idea).** The state machines only work if something answers back
     (a CHARGE rise needs a DONE edge and a rising HV), so a tiny model runs on the RP2040 in place of the real HV ADC
     reading and DONE pin, reacting to what the firmware actually drives: CHARGE high → bank voltage rises towards
     ~210 V with DONE high, DONE drops at the target; dump on → voltage decays (~7 s full dump); kick → voltage drops;
     plus scripted battery present / absent, break-beam, and LT3750 faults (no DONE edge, DONE stuck). The **whole
     firmware** then runs end to end on the chip: the real main loop, PIO kicker, CAN loopback and USB console, with
     realistic inputs. Roughly 150 lines of MicroPython (the simulator's physics cut down to a few equations), plugged in
     where `board.py` reads the HV ADC and the DONE pin. Keep it light so it doesn't slow the loop (check the loop time
     with and without it), and give it an option to leave the real CHARGE / dump pins alone (fake pins too) for extra
     safety; with no battery, toggling CHARGE into an unpowered LT3750 is harmless anyway.
8. **Safety paths on the board.** The no-battery path for real (Wait for Bat, commands rejected "not ready", CHARGE
   low, dump on, STATUS / telemetry still sent); an injected power-stage fault → `power_disabled`, every pin safe,
   the loop and STATUS keep going, lit-pause blink; an injected crash → `main.py` leaves every pin safe; the watchdog
   starts after 3 s and resets a hung loop. A few short dry kicker pulses only (to check the pin), so pins aren't
   driven into unpowered chips more than needed.

### To decide before / at the start of Session 1

* **How to get past Wait for Bat with no battery** (Henry's question 5). Henry's RoboCup code had a `SIM_MODE` that
  faked the DONE signal. Options:
  - **(a) No bypass needed for most of Suite 1.** Step 7 runs the state machines on the chip with fake inputs, so the
    whole logic (every state, every failure) is covered without pretending a battery exists. **Recommended first.**
  - **(b) A bench-only fake battery for the whole firmware:** a `constants.py` flag, off by default, plus a USB console command
    that injects a battery reading. It must refuse to act whenever a real battery is measured, so it can never be left
    on by mistake on a robot. With it, the firmware leaves Wait for Bat and the charge machine toggles CHARGE into an
    unpowered LT3750 (harmless with no battery, but it does drive the pin).
  - **(c) Henry's way:** temporarily skip Wait for Bat in the code for USB testing. Simplest, but it is a code change
    that can be forgotten; (b) does the same job with a guard.
* Which supplies run from USB: Henry says everything can be tested, so the CAN chip and gate drivers are taken to be
  powered with USB alone. Confirm when connected (the CAN loopback result will show it).

<!-- NEW 2026-12-14 -->
### How Session 1 runs (decided 2026-12-14)

Steps 7a and 7b are built as three files in `bench/onboard/`. Nothing in `rp2040firmware/` changes for them. They run
from the board's flash next to the firmware, with no `main.py` on the board.

| File | What it does |
|---|---|
| `fake_board.py` | The real `Board` (chip, PIO, CAN, CHARGE and ~DISCHARGE pins) with fake HV, battery, 5 V, shell, DONE and break-beam. Makes the test's copy of the constants: kicker on the CAN LED, watchdog off, console off, optional slow motion. |
| `fake_plant.py` | The bank and the LT3750, answering the real pins: CHARGE edge → DONE high and charging, DONE low at the target, dump decay, kick and hold drain. Faults: no DONE edge, DONE stuck high, target above 225 V. Also a demo: the whole firmware with typed commands, a ball arrives by itself once a kick is armed. |
| `scenarios.py` | 44 scenarios (since 2026-12-22), each on a fresh board: every state of the mode and charge machines (safe_chg included), every charge and power-stage fault (read-backs faked), the events to the Pi, and the time of every timed arrow (never early, late by at most two loop passes). Open items: `docs/SESSION-NOTES.md`. |

**Wait for Bat bypass (question 5):** settled by the stand-in board. The fake battery only exists in the test, so
it can't be left on in a robot. Options (a) to (c) above are no longer needed.

**The steps, safest first.** Each one only starts once the one before passes.

1. **On the PC:** `mpy-cross` compiles every firmware file for the RP2040 (done 2026-12-14: 38 files, no errors).
2. **Board on USB, battery unplugged, bank at 0 V on the meter.** Back up the board first, and keep the MicroPython
   `.uf2` for the board and `flash_nuke.uf2` at hand: BOOTSEL and a reflash always recover it.
3. **Watch it in slow motion.** The kicker timings are stretched (60 ms kicks, 2 Hz damp PWM, 1 s coil off wait and
   beam blank) so the CAN LED shows every pulse and hold. Only allowed with the kicker on the LED: `FakeBoard` refuses
   to start otherwise. Before each scenario the LED blinks its number with `main.py`'s crash blink (long = tens,
   short = units, after 1 s dark), then stays dark 4 s; the USB line `== 12 scenario_kick_spacing` gives the same number.
   Copy the contents of `rp2040firmware/` except `main.py` to the board's root and `bench/onboard/` to `/onboard`,
   delete the board's `main.py`, then in the Thonny shell:
   `import sys; sys.path.insert(0, '/onboard'); import scenarios; scenarios.run_all(True)`
   Not over `mpremote mount`: there the CAN driver's import runs out of RAM (results below).
4. **Scenarios at the real timings,** PASS / FAIL with every gap measured: Stop/Restart in Thonny, then the same
   lines with `scenarios.run_all(False)`.
   **Real shell** (reed flywired to GPIO 28, added 2026-12-15): the same lines with `scenarios.run_real_shell()`. It
   prints when to put the shell on, take it off and put it back (20 s for each), and checks Not Ready, the Pi's
   `0x2A3 [0]` override, and Idle again after the 3 s on-wait.
5. **Demo:** `mpremote mount . run bench/onboard/fake_plant.py`, then type `charge`, `kick 500`, `damp 30000 12`, `idle`.
   Check first that typed commands still reach the console while `mpremote mount` is running (mount uses the same USB
   line). If they don't, run the demo from Thonny with the files copied into a test folder, and delete it after.
6. **Real KICK pin:** a few `dry kick 500` pulses only, with a scope or logic analyzer on the pin. The PIO makes the
   µs widths on its own, so only the scope shows them: the 500 µs kick, the 800 µs Initial Kick, and the damp PWM
   period and duty at 30 kHz. Also on the analyzer: CHARGE, ~DISCHARGE and DONE, to see the 50 ms dead time on the
   real pins.
7. **Loop time without the test harness:** add v2 `main.py` (README Deploy) and read the loop time from the
   telemetry. Steps 3 and 4 time the firmware with the fake plant and the recording around it. The watchdog starts
   3 s after boot.

Run from `Chicker/firmware`. Leave the `__pycache__` folders off the board (desktop Python's, of no use there).

**Checked on the PC before the board:** the three files ran on desktop Python with stand-ins for the RP2040 modules
(not the simulator): 79 checks, 0 failed, at both speeds. That proves the scenarios' own logic. The real chip,
PIO, CAN and timing are what the board run adds.

### Board run results (2026-12-14)

Board on USB, battery unplugged, COM7, MicroPython v1.25.0. Video of the flash run:
https://photos.app.goo.gl/5yyfVq6PTK6GXwEe9 (`onboard_tests_fake_sm.MOV`, 3:07 at 30 fps, slow motion, the
19-scenario `scenarios.py`).

**Over `mpremote mount` (slow motion):** the charge scenarios passed (`charge_cycle` 2003 / 64 / 4516 / 5015 / 53 ms,
`charge_spacing` 54 / 510 / 378 ms, `uvlo_fault` 59 ms, `too_slow` 4511 ms). CAN failed to start in every scenario:
`MemoryError('memory allocation failed, allocating 1280 bytes')` while compiling the CAN driver, which
`CanPort.__init__` imports after the rest of the firmware (fault 8, `F_CAN_INIT`). The chip was never reached.
Slowest firmware pass 20.7 ms, slowest cycle 24 ms.

**From flash (Thonny, slow motion): 65 checks, 0 failed.**

- CAN starts: no fault 8 in any scenario, so `mount` caused the MemoryError.
- RAM after each scenario: about 92 KB free, 153 KB used, the same in every scenario (no leak).
- Slowest firmware pass 29–34 ms, slowest cycle 32–40 ms: slower than over `mount`. CAN being on is the one change.
  The damp PWM refills every 25 ms at real speed, so this must come down before a real damp.
- The damp PWM read back from the pin: `kick LED` 0 / 1 every ~250 ms (2 Hz, 50 %), `HVDutyAdjustment` every
  ~500 ms, renew timeout 4007 ms (want 4000–4070).

**CAN LED (the kicker) from the video,** measured in all 5630 frames: the 3V3 LED tracked as the reference, red minus
green read at D13. Every blink matches its scenario, and the LED is off everywhere else.

| Video time | The LED | Scenario | Matches |
|---|---|---|---|
| 81.9 s | 2 frames on (~67 ms) | `autokick` | one 60 ms kick |
| 103.8 s | 3 frames on | `kick_spacing` | one kick, the second arms with no ball |
| 124.0 s | kick, then 8 PWM blinks over 4.0 s | `damp` | 4000 ms timeout |
| 138.4 s | kick, then 13 PWM blinks over 6.0 s | `damp_renew` | renew at 2 s, plus 4 s |
| 154.6 s | kick, 2 PWM blinks, stop, kick at 157.0 s | `kick_during_damp` | 1 s coil off wait, then the fire |
| 167.1 s | kick, 2 PWM blinks, stop, kick at 169.7 s | `recharge_for_kick` | recharge, then the fire |
| 179.5 s | kick, one frame of PWM | `damp_low_hv` | ends straight away |

Each damp's Initial Kick is followed by the PWM 0.37 s later (Wait for Settle, 6 × 60 ms = 360 ms). Each PWM blink
is 8 frames on (~267 ms) every 0.50 s, which is 250 ms at 2 Hz within one frame.

**INT LED (D9):** the CAN LED's glow spills into it, so its readings during the damps are not its own. On its own it
lit for 1–2 frames at about 1.9, 9.7, 26.0, 31.5 and 114.3 s. Each scenario opens with two events
(`E code=1`, `E code=9`), and events go out as CAN frames. The driver enabled `RX0IF`, `RX1IF`, `ERRIF` and
`MERRF`, not the transmit-done interrupts.

- **D9 lights when INT is high, i.e. idle** (`RP2040.kicad_sch`: INT → R40 510 Ω → D9 → GND; INT is active low).
  Found 2026-12-14.
- So the flashes: each scenario starts a new board, which resets the MCP2515: INT goes high and D9 lights. The
  scenario's first event fails to send (nothing on the bus ACKs it), `MERRF` pulls INT low and D9 goes out. Nothing
  called `clearMERR()` or `clearERRIF()`, so it stayed out until the next scenario's reset.
- Since C24 (error flags off INT) D9 stays lit on the bench. With the Pi on the bus it goes out briefly for each
  frame received (the 5 Hz heartbeat), until the loop reads it.
- The MCP2515 retries an un-ACKed frame forever. After three events all three TX buffers are busy and every later
  send returns `ERROR_ALLTXBUSY` (counted in `tx_errors`). Expected with no Pi.

**From flash at the real timings (`run_all(False)`, 21 scenarios): 79 checks, 1 failed.**

- Every timed arrow passed, e.g. New Charge from Bat 2005 ms, Charge Started 4513 ms, top-off 5019 ms, dump wait
  56 ms, charge spacing 517 ms, arm timeout 2004 ms, kick spacing 506 ms, damp timeout 1002 ms, renew 1013 ms,
  Coil Off Wait 54 ms, beam blank 103 ms, duty adjusted every 25 ms (35 adjustments).
- Both new damp scenarios passed (`idle_aborts_damp`, `damp_arm_timeout`).
- Average firmware pass about 4.1–4.2 ms in every scenario. Slowest pass 24.6–28.5 ms, nearly the same in every
  scenario (even `no_battery`, with no damp and few events): a regular spike, not a slow loop.
- Beam to kick pulse: 9 ms (two passes).
- RAM after each scenario: about 119–126 KB free, 120–128 KB used.
- **FAIL: `damp_renew`, 1 PWM underrun.** The PIO holds the running segment plus one waiting (25 ms each). A pass
  longer than 25 ms at the wrong moment empties the queue and the pin goes LOW until the next refill (fail-safe, but
  the hold drops). That scenario's slowest pass was 28.1 ms. `damp` (26.9 ms slowest) had none.

**Open after this run:**

1. The ~26 ms spike is garbage collection: one `gc.collect()` timed in the Thonny shell after the run took
   18 555 µs. It is inherent to MicroPython (one stop-the-world pass over the whole heap), so the fix makes sure it
   can't land during a hold or an armed kick. Fixed in MicroPython (decided 2026-12-14), in this order:
   - Profile a pass: `scenarios.run_profile(False)` prints the µs of each part of the pass and the firmware's own
     bytes a pass, charged in Charge Mode and during a damp hold (test only). First run: ~4.2 ms a pass; report
     ~0.8 ms (3.2 ms when STATUS goes), sensors ~0.7 ms (fake ADCs), CAN poll ~0.67 ms, charge ~0.5 ms; the heap
     filled in ~0.7 s (test harness included).
   - Done (C17): `gc.collect()` every 250 ms while Kick and Damp are idle and no PWM runs. MicroPython's own
     collection stays on as the floor (no MemoryError, at worst one PWM glitch). Also done: the CAN SPI driver's
     50 µs waits and per-byte objects (C18), the STATUS tuple per pass (C20).
   - Whole numbers instead of floats in the hold path, so a hold creates close to nothing, sized by the profile.
   - Then `run_all(False)` again: `no PWM underruns` must pass.
2. The firmware alone has less live data than with the test harness (no recorded changes, no fake plant), so its
   collection may be shorter: measure it in step 7.
3. Done: the CAN driver's SPI (C18, CAN poll 670 → 390 µs) and the CPU at 200 MHz (C22). After C18 and C17: 79
   checks, 0 failed, no PWM underruns in the 1.0 s and 1.5 s damps. 200 MHz run (2026-12-14): `machine.freq()`
   200000000, a garbage collection 11.4 ms (was 18.6), average pass ~2.4 ms (was ~4.2), slowest pass 14–16 ms (a
   scheduled collection plus a pass, inside the 25 ms PWM queue), beam to kick 6 ms (was 9), 79 checks, 0 failed,
   no lock-ups. **Open:** the KICK pulse widths on the scope at 200 MHz (step 6).
4. Watch INT once with the Pi connected. Since C24 INT only means "a frame is waiting" (error flags taken off it),
   so on the bench with no Pi the INT LED (D9, lit when INT is high) stays lit. Seen 2026-12-14, and the boot
   self-test reported `int_pin_works = True`.
5. Steps 5–7 (demo, scope on the KICK pin, loop time without the test harness).
6. Next speed round (C23–C26, 2026-12-14): CAN receive gated by INT (`info` must show `int=True`, else it falls back
   to the SPI read), INT for received frames only, 32 hot functions native (a trial), the HV scale worked out once.
   Run `run_profile(False)` and `run_all(False)`: compare with the 200 MHz run above (average ~2.4 ms, CAN poll
   ~250 µs) and the RAM free line (native code costs ~20 KB). Native stays only with a clear gain.
   Results (2026-12-14): `int_pin_works = True`, D9 stays lit (idle). Profile: CAN poll 249 → 55 µs, report
   380 → 325, charge 329 → 298, events 119 → 87, the rest within ~10 %; average pass ~2.4 → 2.09 ms. `run_all`:
   79 checks, 0 failed, no PWM underruns, average pass 1.92–2.00 ms, slowest pass 14.8–17.3 ms (was 14–16), beam to
   kick 5 ms (was 6), RAM ~96–107 KB free (the first run had ~119–126 KB). C23 is the clear win (~200 µs);
   native gives ~150 µs (~7 %) for ~15 KB of RAM and a slightly longer garbage collection, so it was taken back
   out (C27). Run without native (2026-12-14): 79 checks, 0 failed, no PWM underruns, average pass 2.07–2.16 ms,
   slowest pass 14.4–16.8 ms, beam to kick 5 ms, RAM 110–120 KB free.
7. Step 7: the real firmware prints telemetry every 100 ms (`USB_TELEMETRY_PERIOD_MS`), 27 fields with floats. Likely
   its slowest pass, measure it there.
<!-- END -->

## Board tests on USB (2026-12-31)

* Semi-automated, first: `GUIDED-TEST-PLAN.md`.
* Manual walkthrough, its own plan: `WALKTHROUGH-PLAN.md`.

## Session 2: Suite 2, real hardware with the battery (Henry runs it)

Henry has one board, so every step that adds energy is run by Henry, one stage at a time, with a confirmation prompt
before each. Claude prepares the script, rehearses it on the simulator, and reads the output Henry sends back.

* **Needs first:** the decision on the bench charge ceiling / `safe_chg` (charge review element 9, "Not on the chart").
  Then rewrite `bench/bring_up.py` for the reviewed firmware (its 3 rehearsal tests are skipped until then).
* Stages (from the earlier plan, to update): identify → sensors → dry fire (bank empty) → first charge at a low
  voltage + dump time → voltage ladder with test kicks → damp → full voltage. Automatic abort on anything unexpected;
  the bank is always dumped at the end.
* Bench measurements on the list (`CHANGES-v2.md` "Not done yet"): break-beam polarity and flicker; the break-beam during a damp
  (DMP-5); DONE pulse on a full bank (charge N-2); dump curve (~7 s); damp HV-adjustment duty and how fast a hold
  drains the bank (DMP-3); full-charge time (tighten `CHARGE_TIMEOUT_MS` if always < 3 s); kick spacing tuning.
* **Damp beam blank** (from the archived page 4 checklist): the 100 ms blank (`DAMP_BEAM_BLANK_MS`) starts when the
  AUTOKICK arrives, not at the plunger bounce. A late AUTOKICK is harmless (the bounce is over), an early one lets the
  bounce land after the blank ends. Scope the beam pin, the CAN line and the kicker pin during a damp.
* **HV ball-hit captures** (`to-test/damp-impact-capture/README.md`): noise floor → charged → hold without ball → hold
  with ball → bounces. Needs `rp2.DMA` (checked in Session 1) and the midplate with the two feedback resistors on its
  5 V buck.

## Tabled for later (Henry, 2026-10-26)

* **Damping PWM precision.** The PIO itself is exact (full 125 MHz clock, 8 ns steps: ~4,200 steps per period at
  30 kHz, the same as the hardware PWM; only a 40 ns longer low gap once every 25 ms when the next segment loads).
  Where precision is lost:
  1. the RoboCup HV-adjustment formula rounds the duty down to a whole percent (`int(...)`): 333 ns steps at 30 kHz,
     ~40x coarser than the PIO. Dropping the `int()` gives full resolution;
  2. a new duty lands on the next 25 ms segment, i.e. 25-50 ms after it is computed (the RoboCup PWM peripheral took
     one period). Shorter segments (e.g. 5 ms) would cut that, at some main-loop cost;
  3. the two extra duty caps in `kicker.py` (hold-power cap: ~14 % max at full voltage; 200 us per-period on-time cap:
     20 % max at 1 kHz). Recommendation: remove both.

## Decisions waiting for Henry

| Item | Where |
|---|---|
| Bench charge ceiling / `safe_chg` (blocks the bench script) | charge review element 9 |
| Remove the two extra damping duty caps (hold-power cap, 200 us on-time cap) | "Tabled for later" above |
| Damp PWM precision: drop the whole-% rounding? shorter PWM segments (faster duty updates)? | "Tabled for later" above |
| Wait for Bat bypass for USB testing: (a), (b) or (c) above | this document |
| Small chart fixes: "5s?" label, leftover `chg_disable_chip_level == 0` label, legend (`chg_stop`, add `chg_hold`); charge chart optional labels | mode review |

## For the team (whenever someone talks to them)

* T-1 CAN IDs don't clash; T-2 reject messages on the bus or not; T-3 command sequence numbers / ack; T-4 Pi-side
  protocol changes; T-5 does the 2 s arm timeout fit how the AI sends AUTOKICK (it should repeat AUTOKICK while it
  wants a kick); R-1 Pi heartbeat at 5 Hz. Details: mode review, "Changes needed outside the board".
* Point Akhil, Steven and Matthew at `docs/CHANGES-v2.md`.
