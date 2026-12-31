# Chicker firmware v2: what changed and why

For: Akhil, Steven, Matthew, and anyone picking up the chicker firmware.
Branch: `chicker-fw-v2-sim`. Status (2026-12-15): every state machine is built from Henry's charts (Mode, Kick and Damp
merged into one machine on 2026-12-15), **not yet run on a real board**. The simulator is out of date (see Testing).

## In one paragraph

The firmware was rebuilt from the ground up from Henry's state-machine charts. Every box and arrow was agreed
before any code was written, and each chart page has a checklist the code was built from, box by box. The board
runs a short chain of small machines: a supervisor that decides whether the board is ready, a mode machine that
runs the Pi's mode, the kick and the damp (one machine, drawn on three sheets), and a charge machine. Below them sit a kicker driver that
can no longer glitch and a power stage that can never charge into the dump resistors. The board still runs
MicroPython.

## Where the specification lives

| Document | What it is |
|---|---|
| `flowcharts/fw-flowcharts/drawio/supervisor.drawio`, `mode-sm`, `kick-sheet`, `damp-sheet`, `charge-sm` (`.drawio` / `.png`) | Henry's charts, chart pages 1–5; mode, kick and damp are the three sheets of the one mode machine. Also `power-stage` (the safety driver for the four power pins) and `supervisor_tables` (STATUS, events, fault codes) |
| `docs/plans/BOARD-TEST-PLAN.md` | the board and bench test plan |
| `docs/reviews/` | the October element-by-element reviews of the first two charts: the background to most decisions ("element 17", "note KCK-2") |

The code comments point to the chart pages and box names, so any line of the state machines can be traced back to
the chart and to the decision behind it.

## What we started from

| Branch | Firmware |
|---|---|
| `main` | the older firmware: `main.py` (charging, kicking with the `PWM` peripheral, CAN on `0x2AA`) plus `pulses.py`, `dma_util.py`, `rp2_util.py`, `battery.py`, `high_voltage.py` |
| `robocup2026damping_henry` | the firmware that ran at RoboCup 2026: one `main.py` with charging, auto-kick and active damping (initial kick + PWM hold with HV adjustment). Merged into this branch; kept unchanged as `legacy/main_robocup2026.py` |

Known problems in those versions that v2 fixes:

* **The PWM / PIO glitch on high-power kicks.** The KICK pin was switched between the `PWM` peripheral, a PIO program
  and plain GPIO. Stopping a PWM slice or a PIO state machine freezes the pin at its current level (possibly high),
  and PWM duty writes only take effect at the next counter wrap.
* **The smoking dump resistors.** `~DISCHARGE` was a new pin and the code never drove it while charging, so the bank
  charged straight into the dump resistors. (Fixed on the RoboCup branch by `18b0320`; v2 makes it impossible, below.)
* **Charging decisions based on the HV reading** (e.g. `CHARGE_ALREADY_FULL_HV`), which went wrong on short DONE pulses.
* **Global flags shared by everything** (`chg_stop_mode_ctrl`, `not_dischg`, `charge_toggle_wait`, ...), written from
  several places, so one part of the code could undo another's decision.

## Folder layout

Everything that goes on the board is in `Chicker/firmware/rp2040firmware/`, grouped into `state_machines/`,
`hardware/` and `comms/` (see `README.MD`). Copy its contents, folders included, to the top level of the board.

| File | Job |
|---|---|
| `main.py` | drives the power pins safe before anything else, runs the loop, lands safe on any exception |
| `constants.py` | every constant, each tagged with where it came from (`[Henry]`, `[RC26]` RoboCup 2026, `[BENCH]` to measure, ...) |
| `loop.py` (was `loop.py`) | one loop pass, in this order: sensors, supervisor (Heartbeat and Shell, Ready line, CAN Receive), break-beam, mode, kicker action, charge, power pins, supervisor (CAN Send). The only place signals move between machines |
| `supervisor.py` | chart page 1: Heartbeat and Shell, the Ready line, CAN Receive, Send Reject Event, CAN Send |
| `state_machines/mode_sm/` | the mode machine (chart pages 2–4: Mode, Kick and Damp sheets, 26 states): `mode_sm.py` (states, inputs, Renew Command, Assign Kick), next state logic, output logic, each one switch over every state with a divider per sheet |
| `state_machines/charge_sm/` | the charge machine (chart page 5): `charge_sm.py` (states, inputs), next state logic, output logic |
| `state_machines/sm_base.py` | shared parts every machine uses: `_change_state`, the time since the state started, `capped` |
| `hardware/power_stage.py` | the only code that writes CHARGE and `~DISCHARGE` |
| `hardware/kicker.py` | the PIO program that owns the KICK pin from boot to shutdown, its actions, and the last pulse time |
| `comms/protocol.py` | the CAN protocol (shared with the simulator and the bench tools) |
| `hardware/board.py`, `hardware/sensors.py`, `comms/console.py` | pins / ADC / MCP2515 setup, ADC conversions, the battery / shell readings and the DONE latch, USB serial console |

Each machine is written the same way: next state logic and output logic in separate parts, one branch per chart box,
every output set in every state, one arrow per loop pass.

## How the machines work together

Signals go down one chain, and a machine writes only its own outputs (the "authorship rule"):

```
[Supervisor] ── ready, command ──▶ [Mode] ── chg_stop_mode_ctrl, chg_hold_mode_ctrl ──▶ [Charge] ──▶ {Power stage}
                                     │  Mode, Kick and Damp sheets
                                     └── kicker_action ──▶ {Kicker driver}
```

**Only the mode machine talks to Charge and the kicker.** One signal goes back up:

| Signal | Written by | Read by | Meaning |
|---|---|---|---|
| `charger_disabled` | charge | supervisor | 1 = charging disabled for good (a charger fault) → `ready = 0` |
| `power_disabled` | power stage | supervisor | 1 = a power-stage fault, all four pins held safe until a reboot → `ready = 0` |

The mode machine controls charging through exactly two flags:

| Signal | Meaning |
|---|---|
| `chg_stop_mode_ctrl` | 1 = stop charging **and dump** the caps (charge state Inhibited) |
| `chg_hold_mode_ctrl` | 1 = stop charging, **keep** the charge (charge state Not Charging). A veto: it can never start charging |

No combination of the two can ask for charging while dumping. Only the charge machine decides the pins, and the
power stage below it enforces the dead time on its own.

## Behaviour changes

### Supervisor (`supervisor.py`, chart page 1)

* **One Ready line** replaces the old Wait for Bat, Start BKBM, Heartbeat Lost, Shell Off and Locked states:
  `ready = battery_ok && heartbeat_ok && !shell_fault && !charger_disabled && !power_disabled` (`power_disabled`
  added 2026-12-20). Every fault does the same thing: the
  mode machine goes to Not Ready, which stops charging, dumps the caps, disarms the kick and stops the damping PWM,
  all in the same loop pass. A single kick pulse already in flight finishes (at most 5 ms).
* **Heartbeat:** any recognised frame from the Pi counts (not an invalid or unhandled one); **5 s** without one →
  `ready = 0` and one `EV_HEARTBEAT_LOST` event; when it comes back, one `EV_HEARTBEAT_ACQUIRED` with an
  `EV_SHELL_READING`. STATUS `FL_HEARTBEAT_OK` uses the same 5 s. The board doesn't act on
  commands until the first frame arrives.
* **Battery:** OK above **14.4 V** (up to 17.0 V); low again at **14.0 V** or below, or above **17.0 V**. The gap
  stops it flickering while a charge sags the pack.
* **Shell off** (average reed voltage 1.2 V or more), or not read yet → `ready = 0`, only while the shell monitor is on.
  A disconnected reed is not a shell fault: `ready` stays up and `EV_SHELL_FAILURE` is sent once each time the
  reading turns disconnected. The reed is read
  on GPIO28 (flywire from the SHELL_OFF net): 0 V = on, 1.65 V = off, 3.3 V = disconnected. Shorted reed wires also
  read 0 V, so they look like "on". A full dump still takes ~7 s.
* **Ignoring the shell:** `SHELL_MONITOR_ON_AT_BOOT = False` in `constants.py`, or the Pi sends `0x2A3 [0]` (taken
  even while the shell holds `ready = 0`, so the Pi can always get out). The Pi's choice lasts until the board
  reboots. The reading is still reported while it is ignored.
* **Shell bouncing:** the reed voltage is averaged, so a bouncing reed that is mostly closed still counts as on.
  `SHELL_FILTER_MS` sets how sensitive the filter is (higher ignores more bouncing, lower reacts faster). Every
  reading sets on, off or disconnected straight from the average (below 1.2 V = on), with no wait.
* **When `ready` comes back**, the board goes to Idle (caps dumped), so nothing charges until the Pi asks.
* **Commands:** only good frames (known ID, right length) are acted on. An unknown ID inside the chicker block
  `0x2A0`–`0x2AF` is rejected (`UNKNOWN_ID`); outside it the frame is another board's and is ignored. A command while
  `ready == 0` is rejected (always `NOT_READY`), not saved for later. Commands wait in the supervisor in
  the order they arrived, one handed to the mode machine per loop pass (up to 8 waiting; more are rejected). The same
  reject (CAN id and reason) is sent at most once a second. A bad frame changes nothing.

### Mode (`mode_sm/`, Mode sheet, chart page 2)

* **One machine, three sheets.** The Mode sheet has Not Ready, Idle Mode and Charge Mode; the Kick and Damp sheets are
  the same machine (merged 2026-12-15), since the kick and the damp never run at once. STATUS
  byte 0 reports the sheet: 0 Not Ready, 1 Idle, 2 Charge, 3 Kick sheet (Autokick), 4 Damp sheet.
* **Idle:** stop charging and dump. **Charge:** charge and keep the caps full, nothing armed. Not Ready, Idle and
  Charge also stop the damping PWM, so leaving a damp always stops it; a single kick pulse in flight finishes.
* **Only a different mode switches.** A command for the mode the machine is already in is a renew: it never restarts
  the kick or the damp, it only updates the timer and settings.
* **An AUTOKICK once the damp has started** (Initial Kick on, `damp_active`) stays on the Damp sheet: the damp
  takes the kick (below). From the damp's
  Stop PWM on, the machine counts as Autokick, so after a kick during a damp STATUS byte 0 reads 3; the next DAMP
  starts a new damp.
* The mode stays where the Pi put it after a kick, a timeout or the end of a damp, until a different command arrives.

### Kick (`mode_sm/`, Kick sheet, chart page 3)

* **AUTOKICK** → wait until the last pulse (any kind, kick or damp) was ≥ **500 ms** ago → arm → when the ball breaks
  the beam and HV ≥ **100 V**: hold the charge (no dump), wait for DONE low → kick → recharge. 100 V is on purpose:
  the kick still reaches full power there.
* **One kick per AUTOKICK.** A ball already in the beam when the kick is armed is kicked straight away (the beam is
  also checked once per loop pass, not only by its interrupt).
* **No ball within 2 s → the kick is de-armed** (as at RoboCup), and the Pi gets `EV_ARM_EXPIRED`.
* **Repeating AUTOKICK renews it** (newest PW, 2 s restarts) without de-arming or touching charging, so the Pi keeps a
  kick armed by repeating AUTOKICK and it dies ~2 s after the Pi stops asking. An AUTOKICK after the fire starts a
  new arm, never a second fire from the same one.
* The PW is capped to **100–5000 µs**, not rejected: an AUTOKICK outside it still fires, at the nearest limit.

### Damp (`mode_sm/`, Damp sheet, chart page 4)

* **DAMP** → once the last pulse was ≥ 500 ms ago and HV ≥ **180 V**: hold the charge → wait for DONE low → Initial
  Kick (from the command, default 800 µs) → **5 × PW** from its start (4 ms at 800 µs, a placeholder to tune) → PWM
  hold with the RoboCup HV adjustment every **25 ms**.
* **The damp ends three ways (2026-12-30), each with its own event:**
  * **Damp Timeout:** its timeout (from the command, default 3 s, counted from the PWM start or the last DAMP) or HV
    at **30 V** (the plunger can't hold the ball below that; to tune if it causes false failures) →
    `EV_DAMP_TIMEOUT` (a = 1 timeout, 2 HV floor, 3 both; b = HV before the Initial Kick, c = HV now). Charging
    comes back on.
  * **Ball Caught:** the ball pushes the plunger home onto Break2 (below) → `EV_BALL_CAUGHT` (a = hold ms) → Damp
    Ready, which holds the ball until the AI's AUTOKICK. Charging comes back on.
  * **Damp Done:** an AUTOKICK (below) → `EV_DAMP_DONE` (a = hold ms).
* **Break2, plunger back (2026-12-30):** a switch to GND on GPIO13 (`BKBM2_PIN`, header J5 pin 8, pull-up, so
  unplugged reads "clear"). Initial Kick must read the plunger back (`plunger_back_start`), Start Damping PWM must
  read it clear: both right → `break2_ok = 1`. Otherwise Break2 Stuck sends `EV_BREAK2_FAILURE` (a = 1 stuck clear,
  2 stuck back, 3 both wrong; b = HV) and the damp runs on, but only the timeout or a kick can end it. The BKBM2
  interrupt (either edge, and once per pass) runs Assign Catch, which latches `plunger_returned`, so a plunger that
  touches home and bounces out before the next pass still counts; Start Damping PWM clears it. Kicks don't check
  Break2 (a fire-time "stuck clear" could be false: the plunger may not be home yet).
* **Renew:** a DAMP while damping restarts the timeout (its new timeout and duty are used; the running PWM keeps its
  frequency). No new Initial Kick.
* **Kick during a damp:** an AUTOKICK from Initial Kick on means "the ball is caught, kick it". Wait's next pass
  stops the PWM in Damp Done (`EV_DAMP_DONE`; the 100 ms blank was removed 2026-12-30) → wait
  **50 ms** for the solenoid current to die down (pending tuning) → the Kick sheet's Wait for Kick arms, with the
  charger free to top up → the robot drives the ball into the beam → kick (`EV_KICK_FIRED`) with no coil wait in
  between. The beam can't see the ball while the plunger is held out (mode review DMP-5), so the hold stops before the
  beam is used; nothing is armed during the hold, Damp Done or Coil Off Wait. No ball within 2 s of the AUTOKICK →
  Timeout (`EV_ARM_EXPIRED`). Wait checks the AUTOKICK before the catch and the timeout, so a kick as the damp ends
  is never dropped. An AUTOKICK before Initial Kick goes to Autokick Mode instead.
* **A DAMP cancels a waiting kick (2026-12-20):** Renew Command's DAMP also clears `new_kick_request`, so the latest
  command wins. Before, a DAMP sent after an AUTOKICK while still on the Damp sheet only renewed the damp, and the kick
  still fired once the 100 ms blank had passed. From Damp Done on the machine is Autokick, so a DAMP there is a switch
  and De-arm Damp already cancelled it. A cancelled kick sends no `EV_ARM_EXPIRED`, the same as one cancelled by IDLE
  or CHARGE.
* Settings are capped, not rejected: 1–40 kHz, 0.5–95 % duty, timeout up to 5 s, Initial Kick PW 100–1000 µs
  (`DAMP_INITIAL_KICK_MAX_US`).

### Charging (`charge_sm/`, chart page 5)

* Every decision is made on **timers and the DONE pin**, never on the HV reading (review note N-0).
* **DONE rising edge is latched** by a pin interrupt: 50 ms after CHARGE rises, "the charger started" means "DONE rose
  at any point", so a short top-off pulse that is already over still counts. No edge → fault (UVLO / thermal).
* At **4500 ms** after the toggle: DONE low → Assuming Charged; DONE still high → fault (too slow).
* Top-off every **5 s** (Charge Toggle: CHARGE low for one loop pass, then a new cycle), as at RoboCup.
* New cycles never start closer than **500 ms** apart, measured from the real CHARGE edge (the power stage's
  `time_since_last_chg`).
* **2 s** wait after the battery appears before the first charge; **50 ms** with CHARGE low before a new charge.
* **Overvoltage:** HV ≥ **225 V** on 3 readings in a row → fault. This is the only HV-based rule.
* **Every fault ends in Disabled, which is one-way** (until a power cycle): CHARGE low, caps dumped, `EV_FAULT` with
  the reason, `charger_disabled = 1` (so `ready = 0`). RoboCup retried after 30 s; v2 doesn't, on purpose.
* `safe_chg` bench test (charge to ~50 V once, then Disabled) kept behind `SAFE_CHARGE = 0`. Its end is
  `EV_SAFE_CHG_DONE`, not a fault.
* Removed: `CHARGE_ALREADY_FULL_HV`, the HV-based "no progress" / "not regulating" / "early DONE" faults, the
  "pack dropped" retry (the board is powered by the battery, so a dropped pack turns it off anyway).

### Kicker (`kicker.py`)

* **One PIO state machine owns the KICK pin from boot to shutdown** and drives it on every instruction, so it is low
  everywhere except the on-time, including while it waits. Kicks and the damping PWM are the same PIO program.
  This removes the PWM / PIO glitch: the pin never changes function.
* A damping hold is a stream of 25 ms segments: duty changes land on period boundaries, and if the main loop ever
  stalls the pin goes low by itself within 50 ms. A hold runs for its timeout + 50 ms and then stops by itself.
* Abort forces the pin low within one PIO cycle. Boot self-test checks the PIO program before anything can fire.
* No machine sends an abort action, so `ACT_ABORT` is removed. `abort()` stays: stop PWM uses it.
* A renew PWM with no hold running does nothing. It can't happen as built: the hold runs for the timeout + 50 ms
  and `damp_timer` restarts in the same pass, so Wait always times out first.
* **Last pulse time:** the driver remembers when the last pulse went out (a kick, or each pass of a damping hold).
  The mode machine times its waits from it (500 ms spacing, the settle after the Initial Kick, the 50 ms coil wait).
* The mode machine only asks for actions (fire, start / renew / stop PWM, set duty); the power stage checks each
  one and hands it to the driver's `run()`.
* **Pin checks (2026-12-18):** the driver has no edge interrupt any more; the power stage reads the pin itself
  (below). `driver_idle()` is no hold and nothing in the PIO.
* **Lockout:** after `shutdown()` every call (fire, start, renew, set duty, stop, service) does nothing, whoever
  calls; only a reboot clears it.
* **The chipper** is a second `Kicker` on CHIP, PIO0 state machine 1, with its own self-test. Nothing asks it for a
  pulse yet; the power stage runs its checks every pass with `chipper_action = none`.

### Power stage (`power_stage.py`, review X-5)

* Built from `flowcharts/fw-flowcharts/pngs/power-stage.png` (2026-12-16): Kick/Chip Action for the kicker then the
  chipper, Pins after the charge machine. Every rule is on the chart.
* **The dump must be off for > 50 ms before CHARGE may go high**, and CHARGE must be low for > 50 ms before the dump
  turns on. If the charge machine asks too early, the pin simply waits. The 50 ms is measured from the real pin edges.
* **CHARGE also waits while the kicker or chipper is busy**, and a fire or PWM start while CHARGE is high is a fault
  (`F_FIRE_WHILE_CHARGING`), not fired.
* **Pin checks on KICK / CHIP:** 10 ms after a fire the pin must have risen and fallen, 10 ms after a stop PWM no
  pulse and the pin low, and whenever the driver is idle the pin low. Only the first stop after a start PWM is
  checked (`pwm_started`): Idle, Charge Mode and Not Ready stop every pass, which kept restarting the check. The boot self-test is checked every pass.
* The pin checks (2026-12-18) read the RP2040's own edge latches (IO_BANK0 raw interrupt bits, `board.py`
  `PinEdges`), no interrupt handler: `pulse_rise_seen` / `pulse_fall_seen` / `pin_high`. The latches are reset just
  before a fire or start PWM, and after the first stop.
* Every CHARGE / ~DISCHARGE write is read back. Asking for CHARGE and the discharge at once is a fault.
* **Every fault** sets the EV_FAULT (b = HV, c = driver or pin), forces all four outputs safe (drivers shut down,
  CHARGE low, discharge on) and latches `power_disabled` until a reboot. **The firmware no longer crashes
  (2026-12-20):** both charts force safe again every pass while `power_disabled`, and the loop keeps running, so
  STATUS (fault in byte 3), the heartbeat and rejects keep going and the LED blinks the code with the lit pause.
  `power_disabled` drops `ready` (supervisor), so the mode machine sits in Not Ready (stop PWM, stop charging every
  pass) and the Pi's commands get `REJ_NOT_READY`. Without it the charge machine would keep asking for CHARGE and
  fault `F_CHG_NOT_GRANTED`, and byte 3 (the latest fault) would hide the power-stage code. The Crash Check and
  `PowerStageError` are gone.
* The C port has the same power stage behind `hal.h`, tested on the PC (`tests/test_power_stage.c`).

### Break-beam

* The pin interrupt assigns an armed kick itself, as at RoboCup, in Kick and in Damp (no debounce, so a flicker can
  fire an armed kick: check on the bench). "ON" = ball present; which pin level that is lives in `constants.py`
  (`BEAM_ACTIVE_LOW`), to be confirmed on the bench.
* Break2 (the plunger, above) has its own interrupt, which only latches the catch; it never fires anything.

## CAN protocol (what the Pi side must know)

Block `0x2A0`–`0x2AF` (to confirm with the team that nothing else uses it, T-1). Little-endian. Every table (events,
STATUS bytes, flags, fault codes) is in `comms/protocol.py` and `flowcharts/fw-flowcharts/pngs/supervisor_tables.png`.

| ID | Direction | Payload | Chart mode |
|---|---|---|---|
| `0x2A0` MODE | Pi → board | `[mode]` 0 = idle, 1 = charge | MODE_IDLE, MODE_CHARGE |
| `0x2A1` KICK | Pi → board | `[width_us u16, arm_ms u16]` (100–5000 µs, capped; `arm_ms` ignored) | MODE_AUTOKICK |
| `0x2A2` DAMP | Pi → board | `[freq_hz u16, duty u16 (0.01 %), timeout_ms u16, initial_kick_us u16]` (0 = default) | MODE_DAMP |
| `0x2A3` SHELL_MONITOR | Pi → board | `[monitor_on]` 1 = monitor the shell switch, 0 = ignore it. Answered with EVENT SHELL_READING when it changes | — |
| `0x2A4` HEARTBEAT | Pi → board | `[seq]` at **5 Hz** | — |
| `0x2A8` STATUS | board → Pi | `[mode_state, flags, hv (1 V), fault]` every 50 ms, or within 5 ms of a change to bytes 0, 1 or 3. `mode_state`: 0 Not Ready, 1 Idle, 2 Charge, 3 Autokick, 4 Damp | — |
| `0x2A9` EVENT | board → Pi | `[code, a u16, b u16, c u16]`: boot, fault (+ reason, HV), safe charge test done, command rejected (once per 1 s for the same CAN id and reason), heartbeat lost, heartbeat acquired, kick fired, arm expired, damp done, ball caught, damp timeout, Break2 failure, shell failure (reed disconnected), shell reading | — |
| `0x2AA` LEGACY | Pi → board | the old `[mode, value, duty]` frame, still accepted | mapped onto the above |

Changes for the Pi (mode review T-4):
* send a heartbeat at 5 Hz (R-1); the board needs one before it acts on any command, and commands before it is ready
  are rejected;
* the KICK frame is AUTOKICK only (kick when the ball breaks the beam, as at RoboCup; there is no immediate kick). The
  trigger byte was removed (2026-12-16), so the width is bytes 0–1 and `arm_ms` bytes 2–3; an armed kick still expires after 2 s without a ball (fixed, `arm_ms` is ignored); one kick per
  AUTOKICK;
* STATUS (2026-12-12/14): byte 0 is the mode state 0–4 above (whether it should show the running kick / damp state
  instead is still open); every flag in byte 1 moved; HV is one byte in 1 V steps; the charge state, battery voltage
  and sequence numbers were removed;
* fault codes renumbered (1–8, code 4 unused); `EV_ARM_EXPIRED` c = 1 armed with no ball, 0 asked but never armed;
  new `EV_SAFE_CHG_DONE` (11);
* new events (2026-12-16, supervisor chart): `EV_HEARTBEAT_ACQUIRED` (8, b = HV), sent
  with `EV_SHELL_READING` when the heartbeat comes back; `EV_SHELL_FAILURE` (10, next to `EV_SHELL_READING`, same
  values: a = 2 reed disconnected, b = shell dV, c = monitor on) when the reed is disconnected. `EV_SAFE_CHG_DONE`
  moved from 10 to 11;
* event values (2026-12-16): HV (dV) is always in b when an event carries it. `EV_BOOT` FW version moved to c;
  `EV_ARM_EXPIRED` HV added in b, armed moved to c; `EV_CMD_REJECTED` b = command kind, c = reason (were c and b);
  `EV_HEARTBEAT_LOST` a = heartbeat gaps so far, b = HV (was all 0); `EV_SAFE_CHG_DONE` HV moved from a to b;
* `EV_KICK_FIRED` (2026-12-16) now carries c = HV after the kick, so it is sent PW/1000 + 25 ms after the fire
  (`KICK_HV_SETTLE_MS`), not in the fire pass. The Kick sheet's EVERY PASS box sends it, so a mode change in that
  time doesn't lose it. `EV_DAMP_DONE` b is now the HV before the Initial Kick (was at the PWM start), so the drop
  covers the whole damp.
* **Events renumbered again (2026-12-30)**, grouped: 1 BOOT, 2 FAULT, 3 SAFE_CHG_DONE, 4 CMD_REJECTED,
  5 HEARTBEAT_LOST, 6 HEARTBEAT_ACQUIRED, 7 KICK_FIRED, 8 ARM_EXPIRED, 9 DAMP_DONE, 10 BALL_CAUGHT (new),
  11 DAMP_TIMEOUT (new), 12 BREAK2_FAILURE (new), 13 SHELL_FAILURE, 14 SHELL_READING. The numbers above for the
  older changes are the numbers of that day. A timeout or the 30 V floor is now `EV_DAMP_TIMEOUT`, not
  `EV_DAMP_DONE`, which only means "let go for a kick".
* **STATUS byte 1 (2026-12-30):** `FL_HV_ABOVE_DAMP_MIN` removed (the damp checks it itself, and the Pi has the HV
  in byte 2), `FL_ARMED` moved to 0x20 (was 0x40), new `FL_PLUNGER_BACK` at 0x40 (Break2 reads the plunger back).
* `F_CRASH = 6` (2026-12-16): any exception that reaches `main.py` makes the pins safe, sends one best-effort
  `EV_FAULT` (a = 6, b = the last HV), then stays crashed until a power cycle: it feeds the watchdog so the board
  never restarts and charges again, and blinks the code on the CAN LED (1 s dark, long 1.5 s blink = tens, short = units,
  then a 4 s dark pause). Ctrl-C still stops it for Thonny. STATUS stops for good, so the Pi's timeout fires.
* Charge faults (1–4) blink their code the same way once the charger is Disabled, and power-stage faults (11–19)
  once `power_disabled` (2026-12-20; they crashed before), but with a **lit** 4 s pause: the board is still running
  and STATUS keeps going. Lit pause = disabled, dark pause = crashed (only `F_CRASH` now). The LED stops showing
  the break-beam then (`loop.py` `_fault_led()`); not on a dry run, where the kicker's PIO owns the LED.
* Fault codes renumbered again (2026-12-16) so the blink tells the source: 1-3 charge, 4 `F_CAN_INIT` (was 8),
  5 `F_CRASH`, 6-10 unused, 11-19 the power stage in its chart's order (11 `F_DRIVER_SELFTEST`, was
  `F_KICKER_SELFTEST` = 5; 15 `F_STUCK_HIGH_AFTER_STOP`, was `F_KICKER_READBACK` = 6); `F_KICKER_REFUSED` (7)
  removed. Every power-stage code blinks one long (1.5 s) blink first. Then 1-4 charge (`F_OVERVOLT` renamed
  `F_CHG_OVERVOLT`, `F_CHG_NOT_GRANTED` = 4 new), 5 `F_CAN_INIT`, 6 `F_CRASH`, 7-10 unused.
* Supervisor (2026-12-18): a command refused while not ready is always `REJ_NOT_READY` (`REJ_FAULTED` is no longer
  sent); an unknown ID inside `0x2A0`–`0x2AF` gets `REJ_UNKNOWN_ID`, outside it nothing; a disconnected reed sends
  `EV_SHELL_FAILURE` once and no longer drops `ready`.
* Charge Toggle Wait (2026-12-16) waits for the power stage's `charge_on` (the charge machine's `charge_pin` input
  renamed): it leaves on `time since last chg >= 50 && charge_on == 1`, so a CHARGE held back waits instead of a
  false UVLO/thermal fault. If CHARGE is not granted within 1 s (`CHARGE_GRANT_TIMEOUT_MS`), the new Charge not
  granted fault sends `EV_FAULT (F_CHG_NOT_GRANTED)` and goes to Disabled. Python and C port, with C tests.

Still to decide with the team: reject messages on the bus (T-2), command sequence numbers echoed in STATUS (T-3).

## Kept from before the review (not on the charts)

These parts of the code were written before the chart review and aren't on pages 1–5. Pages 6 and 7 describe them;
they are listed so they can be confirmed or removed:

| Item | Where | Status |
|---|---|---|
| Power-stage dead time + pin readback (X-5) | `power_stage.py` | **agreed** |
| Kicker boot self-test (failure: Pi told, every pulse refused) | `kicker.py`, `loop.py` | **agreed** |
| Battery window with hysteresis (on above 14.4 V, off at 14.0 V or below, off above 17.0 V) | `sensors.py` | **agreed** |
| Hardware watchdog, 1 s, started 3 s after boot (window to stop `main.py` from Thonny), fed only while the loop is healthy | `loop.py` | from the earlier design (Henry: run it all the time) |
| USB serial console (`charge`, `kick 1000`, `damp 30000 12`, `hb`, `status`, ...) through the same decoder as CAN | `console.py` | from the earlier design (no USB-CAN adapter on the bench) |
| Bench "dry fire" (fire the kicker with the bank empty); since 2026-12-16 through the power stage's checks | `loop.py`, `console.py` | from the earlier design |
| USB event lines in words before the numbers (`E KICK_FIRED width=500us hv_before=208.5V \| code=2 a=500 ...`). The CAN frame is unchanged; the bench parses the numbers after the `\|` | `protocol.py` (`describe_event`), `supervisor.py` | **agreed** (2026-12-14) |
| Garbage collection only while no kick or damp is under way and no PWM runs, every `GC_QUIET_PERIOD_MS` (250 ms). MicroPython's own collection stays on as the floor. The ~19 ms pause can then only land in a hold if the hold outlasts the free heap | `loop.py`, `constants.py` | **agreed** (2026-12-14) |
| MCP2515 SPI driver: no 50 µs wait at each chip-select edge (the chip needs 50 ns), and one reused buffer each way instead of new objects per byte | `comms/canbus/internal/spi/spi.py`, `internal/can/mcp2515.py` | **agreed** (2026-12-14) |
| STATUS change check compares mode, flags and fault one by one, no tuple per pass | `supervisor.py` | **agreed** (2026-12-14) |
| CPU at 200 MHz (`CPU_FREQ_HZ`, rated by Raspberry Pi), set in `Board.__init__` after the power-stage pins and before the PIO kicker and CAN read the clock: ~1.6x faster loop and garbage collection | `constants.py`, `board.py` | **agreed** (2026-12-14). **Open:** KICK pulse widths on the scope (plan step 6); MicroPython may not raise the core voltage as the SDK does, so watch for lock-ups |
| CAN receive skips the SPI read while the MCP2515's INT pin (GPIO 20) is high. Used only once the boot loopback self-test sees INT go low for its frame, else the SPI read every pass as before. `info` shows `int=` | `board.py`, `loop.py` | **agreed** (2026-12-14). **Open:** `int=True` on the board, then frames from the Pi |
| MCP2515 INT now only for received frames: ERRIF and MERRF taken off it. Nothing cleared them, so after the first unACKed send INT stayed low. The INT LED (D9) lights while INT is high (idle), so it now stays lit and goes out only while a received frame waits | `internal/can/mcp2515.py` | **agreed** (2026-12-14) |
| Hot loop functions compiled to native code (`@micropython.native`): **tried and taken back out** (2026-12-14). Only ~150 µs a pass (~7 %): MicroPython still looks up every attribute at run time. It cost ~15 KB of RAM, a ~1 ms longer garbage collection, error line numbers, and the board's own compiler refuses long functions (the damp's 19-state switches) that mpy-cross passes | – | **removed** (2026-12-14) |
| HV scale worked out once (`HV_VOLTS_PER_COUNT`): one multiply a pass instead of four | `constants.py`, `sensors.py` | **agreed** (2026-12-14) |
| MCP2515 boot loopback self-test and hardware ID filter | `board.py` | from the earlier design |
| Legacy `0x2AA` frame | `protocol.py` | from the earlier design |
| Damping duty caps besides the 95 % maximum: predicted hold-power cap (`DAMP_MAX_HOLD_POWER_W`, placeholder) and per-period on-time cap (`DAMP_MAX_ON_US`) | `kicker.py` | **to confirm**: both rest on the solenoid model, which isn't trustworthy |

## Testing

```
python -m sim.run_tests --fast      # ~2 minutes, everything except the slow tests
python -m sim.run_tests             # ~13 minutes, everything (includes the every-event-in-every-state matrix)
```

The simulator replaces `machine`, `rp2`, `utime` and `canbus`, emulates the PIO program cycle by cycle, and models the
LT3750, the bank, the dump resistors and the battery. Commands go in as real CAN frames. A monitor checks safety rules
on every pin change (never charging while dumping, the 50 ms dead time both ways, never kicking while charging,
pulse length, no kick while idle, ...).

* **The simulator is out of date.** Its last full run (2026-10-26, 90 tests passed, `sim/results/test-run-2026-10-26.txt`)
  was on the October two-machine design. Its arrow tables and tests are rewritten for the new machines next.
* The December code was checked against the chart checklists by reading, and with a short script that steps the real
  `loop.py` on a stubbed board: boot, charge, a kick, a 2 s timeout, a damp with a renew, a kick during a damp, Idle
  and a lost heartbeat.
* Bugs the simulator found during the October rebuild: the 500 ms GUARD was timed from the request instead of the
  real CHARGE edge; the power-stage dead time could come out at 49.99 ms; a damp kept running after the charge machine
  disabled itself (now `ready = 0` stops everything).
* **Limit:** the solenoid model is not trustworthy (its inductance really changes with plunger position and air gap).
  The simulator checks the logic; kick strength, damping force and how fast a hold drains the bank come from the bench.

## Not done yet

* The simulator, for the new machines (above), and for the power stage: it models the KICK / CHIP edge latches
  (2026-12-18), but `test_l4_power_stage.py` uses the old interlock.
* A board import and a bench run of the new power stage (the edge latches and the chipper's PIO).
* `bench/bring_up.py` (the staged hardware bring-up) still uses the old charge ceiling, an immediate-kick option from
  an early protocol draft and the old mode names (telemetry now prints `mode=IdleMode`); its tests are skipped. It is
  rewritten once the bench charge ceiling / `safe_chg` question is decided (charge review element 9).
* Bench measurements: break-beam polarity, DONE pulse on a full bank (charge N-2), dump curve (~7 s for a full dump),
  damping duty and drain, full-charge time (tighten the 4500 ms check if a charge always takes < 3 s), kick spacing,
  the settle after the Initial Kick, the 50 ms coil wait during a damp, the 30 V damp floor, Break2 (back at
  Initial Kick, clear at Start Damping PWM, home on a catch).
* Team items T-1 to T-4 and the Pi heartbeat (R-1); STATUS byte 0 (above).
* Ball detection during a damp (mode review DMP-5): solved by stopping the hold on the AUTOKICK; bench-check that
  the beam is clear once Coil Off Wait ends.

## History

An earlier v2 (October 2026, commit `52fbe01`) had two machines built from the first two charts: a 30-state mode
machine with Locked and Start BKBM states, and the charge machine. It only ran in the simulator. The mode machine was
then split into the supervisor, mode, kick and damp machines (December 2026), and on 2026-12-15
Kick and Damp were merged back into the mode machine as two more sheets: the split machines
spent most of their signals telling each other what was happening. Nothing from these ran on a board, so this is
still v2.

## Background facts kept from the earlier notes

* Dump resistors R44 / R48 are 2 kΩ each **in parallel** (1 kΩ); Henry measured a full dump at ~7 s.
* Full bank reads 206–212 V; the caps are rated 250 V.
* The board boots with every power pin at its reset-safe level (CHARGE low, dump on, KICK low) before anything
  else is imported, and any exception or Ctrl-C lands in the same safe state.
