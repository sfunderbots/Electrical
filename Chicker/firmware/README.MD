# Chicker Firmware (Main Publication is Solenoid Active Damping)

This firmware is to go hand in hand with the Chicker Board, designed in KiCad. It charges the HV capacitor bank with an
LT3750 flyback, kicks, and holds the plunger out for solenoid active damping. Version 2 (branch `chicker-fw-v2-sim`)
is a rewrite in MicroPython with a simulator that runs the real firmware before it ever touches a board.

## Folder layout

Everything that goes on the board is in `rp2040firmware/`. Everything else is a PC-side folder next to it.

**On the board (`rp2040firmware/`):**

| File | What |
|---|---|
| `main.py` | entry point: drives the power pins safe, runs the loop, safe state on any error (must sit at the board's top level) |
| `constants.py` | every constant (pins, timings, thresholds, limits) - nothing else |
| `app.py` | wires everything together once per loop: sensors -> supervisor (ready, CAN Receive) -> break-beam -> mode -> kick -> damp -> kicker actions -> charge -> power pins -> supervisor (CAN Send) |
| `supervisor.py` | chart page 1: the Ready line, CAN Receive, Send Reject Event, CAN Send (EVENT / STATUS frames) |
| `state_machines/mode_sm.py` | chart page 2, mode machine: 5 states, the only machine that talks to Charge, Kick and Damp |
| `state_machines/kick_sm/` | chart page 3, kick machine: `kick_sm.py` (states, inputs, Renew Command, Assign Kick), `kick_next_state_logic.py`, `kick_output_logic.py` |
| `state_machines/damp_sm/` | chart page 4, damp machine: `damp_sm.py` (states, inputs, Renew Command, Assign Kick), `damp_next_state_logic.py`, `damp_output_logic.py` |
| `state_machines/charge_sm/` | chart page 5, charge machine: `charge_sm.py` (states, inputs), `charge_next_state_logic.py`, `charge_output_logic.py` |
| `state_machines/sm_base.py` | shared state-machine parts (`_change_state`, the time since the state started, `capped`); each machine is a switch (state) per chart state |
| `hardware/board.py` | pins, ADCs, PIO, MCP2515 setup and self-tests |
| `hardware/power_stage.py` | the only code that writes CHARGE and ~DISCHARGE (50 ms dead time both ways, readback) |
| `hardware/kicker.py` | the RP2040 PIO program (`@rp2.asm_pio`) that owns the KICK pin, its actions (`ACT_*`), the last pulse time, plus its pure maths |
| `hardware/sensors.py` | ADC conversions, battery window |
| `comms/protocol.py` | CAN protocol (shared with the simulator and bench tools) |
| `comms/console.py` | USB serial commands (same decoder as CAN) |
| `comms/canbus/` | MCP2515 driver (unchanged) |

**Not on the board:**

| Folder | What |
|---|---|
| `sim/` | simulator + test suite (fake `machine`/`rp2`/`utime`/`canbus`, PIO emulator, board physics) |
| `bench/` | hardware bring-up sweep over USB serial (rehearsable on the simulator) |
| `flowcharts/` | Henry's current `*-v2` charts (the originals are in `docs/archive/flowcharts-v1/`) |
| `docs/` | start at `docs/README.md`: `CHANGES-v2.md` (what changed and why), `reviews/` (the spec the code is written from), `plans/` (the mode machine split, the board test plan), `chart-checklists/` (what to draw), `archive/` (no longer current) |
| `legacy/` | the RoboCup 2026 firmware, kept for reference |
| `to-test/` | ideas not in the firmware yet (HV current sensing) |

## Run the simulator tests

From this folder (plain Python 3, no extra packages):

```
python -m sim.run_tests --fast      # everything except the long soak / bench rehearsal
python -m sim.run_tests             # everything
```

## Bench bring-up (real board)

```
pip install pyserial
python -m bench.bring_up --sim                      # rehearse first (simulator out of date)
python -m bench.bring_up --port COM5                # stages 1-3; charging stages wait for the ceiling decision
```

Close Thonny first (it holds the serial port). See the docstring in `bench/bring_up.py` for the stages.

## Deploy

Copy the CONTENTS of `rp2040firmware/` to the top level of the board, keeping the folders (`main.py` must be at the
top, that is the file MicroPython runs on boot). With Thonny, upload the four files and three folders; with mpremote,
from inside `rp2040firmware/`:

```
mpremote cp -r main.py app.py supervisor.py constants.py state_machines hardware comms :
```

Skip any `__pycache__` folders (the simulator makes them; the board doesn't need them). The board boots into Wait for Bat with the bank dumped, waits for
the battery and the first heartbeat from the Pi, then idles until a command arrives over CAN or the USB console.

## License
This firmware is licensed under the open-sourced MIT License - see the [LICENSE](LICENSE) file for details.
