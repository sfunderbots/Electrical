# Supervisor: what still changes on the chart

Checked against `flowcharts/supervisor.png` and `supervisor_tables.png` (2026-12-16). The heartbeat and the shell
fault belong to the supervisor: it restarts the heartbeat timer, and only it gets the Pi's `shell_monitor_on`.
`{sensors}` only reads the shell (`docs/plans/SENSORS-PLAN.md`).

The Heartbeat and Shell chart and the SHELL_MONITOR box are drawn (2026-12-16). Code: `loop.py` does them today
(step 2 and `_forward_events`) without EV_HEARTBEAT_ACQUIRED, EV_SHELL_FAILURE and the disconnected rule; it moves
into `supervisor.py` with them.

## S1. INPUTS

```
before:  heartbeat_ok      - steady CAN frames between the Pi and the chicker (5s timer)
         shell_fault       - shell detection system (shell is not on, and the PI has the shell monitor on (not ignored))
after:   shell_reading     - on / off / reed disconnected / not read yet, with its mV (from {sensors})
```

`shell_reading` moves up from "CAN Send: events".

## S2. Heartbeat and Shell: the disconnected branch

```
before:  shell_reading? --"disconnected"--> Request Send EV_SHELL_FAILURE --> heartbeat_ok && !last_heartbeat_ok?

after:   shell_reading? --"disconnected"--> (shell_fault = 0)
                                              |
                                              v
                                    <shell_reading != last_shell_reading?> --True--> Request Send EV_SHELL_FAILURE --+
                                              | False                                                                |
                                              +<---------------------------------------------------------------------+
                                              v
                                    heartbeat_ok && !last_heartbeat_ok?
```

At the end of the chart, after the "changed since last pass?" diamond:

```
(last_shell_reading = shell_reading, last_shell_monitor_on = shell_monitor_on)
```

Start value under the chart: `last_shell_reading = not read yet`.

* `shell_fault = 0`: disconnected is not a fault. With the reed unplugged there is no information, so the board keeps
  charging, and EV_SHELL_FAILURE and EV_SHELL_READING tell the Pi. Without it, `shell_fault` keeps its last value, so
  a shell that was off when the reed came out would hold `ready = 0` until the reed is plugged back in.
* EV_SHELL_FAILURE once: the chart runs every pass (about 1 kHz), so without the diamond it is requested every pass
  while the reed is out and floods CAN. It goes again only after the reed comes back and drops out again.
* `last_shell_reading` is also what "shell_reading changed since last pass?" compares against, so the two diamonds
  share it.
* Code that changes with it: `loop.py:150-151` (faults on anything but on, disconnected included), the
  FL_SHELL_FAULT comment in `protocol.py`, CHANGES-v2 "Shell off", and the sim test
  `test_shell_disconnected_dumps_and_says_so` (`sim/tests/test_l6_modes.py:434`), which expects the dump.

## S4. CAN Receive: start value

Under the chart: `shell_monitor_on = 1 at boot` (`SHELL_MONITOR_ON_AT_BOOT`).

## S6. CAN Receive: the Valid ID diamond

```
before:  Valid ID, length?
after:   Valid ID, length, option byte?
```

Under the chart:

```
option byte = a byte that picks one of a fixed set: MODE mode (0 or 1), SHELL_MONITOR monitor_on (0 or 1),
              LEGACY mode (0-3). Any other value is rejected (BAD_VALUE).
              Numbers (kick width, damp settings) are never rejected here: [mode-sm] caps them.
```

Code: already checked in `protocol.decode()`.

## S7. CAN Receive: new first diamond, the chicker block

```
before:  Frame Arrives → <Valid ID, length, option byte?>
after:   Frame Arrives → <ID in the chicker block 0x2A0–0x2AF?> --No--> Frame Processed
                                                                --Yes--> <Valid ID, length, option byte?>
```

* An unknown ID inside the block (0x2A5–0x2A7, 0x2AB–0x2AF, 0x2AA with `LEGACY_PROTOCOL_ENABLED` off) gets the
  reject event, as drawn today: only the Pi sends there, so it is a Pi bug worth reporting.
* Outside the block is another board's frame (the Tinymovrs), ignored with no event. The MCP2515 filter already
  drops these; the diamond keeps it so with `CAN_HW_FILTER = False`, where hundreds of motor IDs would otherwise
  each send a reject event.
* Code: `supervisor.py:89` drops the event for every unknown ID today; it changes to this diamond once drawn.
