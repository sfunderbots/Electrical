# Chicker firmware in C (started 2026-12-15)

A C version of `../rp2040firmware/` (MicroPython), built from the same charts. The MicroPython firmware stays the
one that runs on the board until this one has passed the same tests there. **Not on the board yet.**

## Why C

- **No garbage collector.** Every float in MicroPython is a new heap object, so the loop fills the heap and the ~19 ms
  collection has to be timed around the kicks and holds (`GC_QUIET_PERIOD_MS`). In C everything has a fixed place.
- **Faster passes:** about 2 ms a pass now, tens of µs in C, so the beam-to-kick delay shrinks.
- **Fast tests on the PC:** the state machines are plain C with no hardware in them, so gcc builds and runs them on
  the PC in under a second (`tests/`).
- The code was already written as C-style switches, one case per chart box, so the charts carry over as they are.

Against it: a Pico SDK setup on the PC, flashing a `.uf2` instead of copying files in Thonny, and the
`bench/onboard` scenarios have to be redone in C before the board run.

## Status

| Part | Python file | C file | State |
|---|---|---|---|
| Mode machine (Mode, Kick, Damp sheets) | `state_machines/mode_sm/` | `src/state_machines/mode_sm/` | ported, PC tests pass |
| Charge machine | `state_machines/charge_sm/` | `src/state_machines/charge_sm/` | ported, PC tests pass |
| Shared parts | `state_machines/sm_base.py` | `src/state_machines/sm_base.h` | ported |
| Constants the machines read | `constants.py` | `src/constants.c` | ported (machines only) |
| Damping duty formula | `hardware/kicker.py` `damp_duty` | `src/hardware/damp_duty.c` | ported |
| Supervisor (Ready line, CAN Receive / Send) | `supervisor.py` | – | next |
| Sensors (HV, battery, shell, beam) | `hardware/sensors.py`, `board.py` | – | needs the Pico SDK |
| Kicker driver (PIO program) | `hardware/kicker.py` | – | needs the Pico SDK; the PIO program carries over |
| Power stage | `hardware/power_stage.py` | `src/hardware/power_stage.c` | ported behind `hal.h`, PC tests pass |
| CAN (MCP2515 over SPI), protocol encode / decode | `hardware/board.py`, `comms/` | – | needs the Pico SDK |
| USB console and telemetry | `comms/console.py`, `loop.py` | – | same telemetry lines, so `bench/link.py` and `bring_up.py` keep working |
| Main loop, watchdog, safe landing | `loop.py`, `main.py` | – | needs the Pico SDK |

Until the C version replaces the MicroPython one, **a change to a chart goes into both**; the constants are copied
by hand (`src/constants.c`, same names and source tags as `constants.py`).

## Layout

```
src/
  constants.h / .c        every constant the machines read (a struct, so tests can change timings)
  comms/
    protocol.h            MODE_, EV_, F_ codes, Command, Event
  hardware/
    kicker_action.h       what the mode machine asks the kicker driver for (kicker.py's ACT_ list)
    damp_duty.h / .c      the damping duty formula (kicker.py's damp_duty)
  state_machines/
    sm_base.h             time_since (wraps safely), capped_u32 / capped_float, NO_STATE_CHANGE
    mode_sm/
      mode_sm.h / .c            states, inputs, setup, update_state, Renew Command, Assign Kick, status_mode
      mode_next_state_logic.c   ANY STATE boxes, Which Mode?, one switch, a divider per sheet
      mode_output_logic.c       the 0 / none defaults, one switch, a divider per sheet
    charge_sm/
      charge_sm.h / .c, charge_next_state_logic.c, charge_output_logic.c
tests/                    PC only, never on the board
  run_tests.sh            builds with gcc (warnings are errors) and runs every test
  test_mode_sm.c, test_charge_sm.c, test_main.c, test_harness.h
```

Same rules as the Python: one case per chart box, the ANY STATE boxes first, one arrow per pass, outputs every pass,
`armed` written first in each state (the beam interrupt reads it), one exit per function.

## Running the tests (PC)

From `rp2040firmware_c`, in Git Bash:

```
sh tests/run_tests.sh
```

Needs only gcc (MSYS2's is on this PC). Prints PASS / FAIL per check and the count, like `scenarios.run_all`.

## Building for the board (later)

Install the **Raspberry Pi Pico** extension in VS Code: it installs the Pico SDK, the ARM compiler, CMake and Ninja.
A `CMakeLists.txt` comes with the hardware layer. The build makes a `.uf2`: hold BOOTSEL, plug in USB, drag it onto
the drive. The MicroPython `.uf2` puts MicroPython back the same way.
