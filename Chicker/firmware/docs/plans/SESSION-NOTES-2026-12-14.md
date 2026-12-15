# Session notes 2026-12-14 (where we left off)

Nothing here is committed. Branch `chicker-fw-v2-sim`. Follows `SESSION-NOTES-2026-12-13.md`.

## Built

Mode, Kick and Damp are built from pages 2–4, and Charge is brought in line with page 5. The bridge to the old mode
machine is gone. Pages 6 and 7 needed no drawing first: they describe drivers that already worked.

| Machine | Code |
|---|---|
| Mode (page 2) | `state_machines/mode_sm.py`, one file |
| Kick (page 3) | `state_machines/kick_sm/`: `kick_sm.py` (states, inputs, Renew Command, Assign Kick), next state logic, output logic |
| Damp (page 4) | `state_machines/damp_sm/`: same three files |
| Charge (page 5) | `state_machines/charge_sm/`: same three files |

- Outputs hold for the whole state: every machine's output logic runs every pass and sets every output of the state.
  A one-time action (fire, event) sits in a one-pass state, so it still happens once.
- Each machine has one `kicker_action` and one `event` output. app.py runs Kick's action, then Damp's (page 7's Run
  kicker actions), and queues the events in page order: sensors, kick, damp, charge.
- Kicker driver: `last pulse time` (ms and µs), `ACT_*` action names; `fire_replacing_pwm` removed.
- Charge: every page 5 "Code to do" is done (Startup, `first_cycle`, Charge Toggle Reset from Bat, the 50 ms toggle
  wait, `cycles` and `fault` gone; `EV_FAULT` from the fault states; `EV_SAFE_CHG_DONE`; `battery_ok` /
  `charger_disabled` named as on the chart; only Wait for Bat, Inhibited and Disabled dump).
- Protocol: `EV_ARM_EXPIRED` b (was armed), `EV_SAFE_CHG_DONE = 10`, `F_SAFE_CHARGE_TEST` removed (code 4 unused),
  `MODE_CHG` alias removed.
- Constants: `DAMP_MIN_HOLD_HV` (30 V), `DAMP_BEAM_BLANK_MS` (100 ms), `DAMP_LOW_HV_STOP_WAIT_MS` renamed
  `DAMP_COIL_OFF_WAIT_MS`; `DAMP_MAX_TOTAL_MS` and `CHARGE_TOGGLE_LOW_MS` removed.
- `EV_HEARTBEAT_LOST` is sent by app.py when `heartbeat_ok` goes 1 → 0 (page 6), not by the old mode machine.
- Checked by reading, and by a scratch script (not the simulator) that stubs the RP2040 and steps the real App
  through boot, charge, a kick, a timeout, a damp with a renew, a kick during the damp, Idle and a lost heartbeat.

**Files to delete** (left over; the delete was blocked by the permission check): `state_machines/mode_sm/` (folder),
`state_machines/kick_sm.py`, `state_machines/charge_sm.py`, `state_machines/damp_sm/damp_states.py`. Python loads
the `mode_sm/` folder before `mode_sm.py`, so **the board won't run until `mode_sm/` is deleted.**

## Found while building (not changed, for Henry)

1. ~~**`damp_timer` counts from the DAMP, so the wait before the damp eats its timeout.**~~ **Done:** Henry added
   "restart damp_timer" to Start Damping PWM on the chart; built. A DAMP that waits longer in
   Wait for Spacing and HV / Charge Hold than its timeout fires the Initial Kick, starts the PWM, and ends at once
   (2 ms held in the test: 300 ms timeout, 500 ms spacing wait). Recommendation: also restart `damp_timer` in Start
   Damping PWM (the old code did), so the timeout is how long the ball is held.
2. **A command in the pass `ready` rises is dropped without a reject.** CAN Receive sees `ready == 1` and hands it
   on, but the mode machine is still in Not Ready, which both ANY STATE boxes skip. Recommendation: ANY STATE 2
   becomes `ready == 1 && command`, with no exception (box 1 still goes first).
3. `hv_adjust_timer` is not restarted in Start Damping PWM (not on the chart), so the first HV Duty Adjustment comes
   one pass after the PWM starts. Harmless (same HV, same duty). Recommendation: leave it.
4. Page 5 Open 7 is still code-only: the ANY STATE boxes skip the fault states and Safe Charge Test Done.
5. Fault code 4 is left unused instead of renumbering 5–8, so the Pi's fault numbers don't move again.
6. STATUS byte 0 is the mode state, 0 Not Ready, 1 Idle, 2 Charge, 3 Autokick, 4 Damp. Decision 3 still open.
7. The fallback `4-damp-kick-now.md` and its `DAMP_KICK_WAITS_FOR_BEAM` switch are not built (the page is not
   synced with page 4).

## Compared with the legacy code and the old v2 charts / code (decided)

Checked against `legacy/main_robocup2026.py`, `docs/archive/flowcharts-v1/*-v2.drawio` and the v2 code at HEAD.

1. **Damp timeout from the PWM start:** both old versions did this. Done (item 1 above).
2. **Wait for Settle = 5 × Initial Kick PW, from the end of the pulse** (RoboCup did this; `DAMP_SETTLE_PW_MULTIPLE`
   replaces `DAMP_SETTLE_US`). The chart keeps "5 × PW = 4 ms" as the simple version; a placeholder for coarse tuning.
3. **Coil Off Wait (50 ms):** both old versions fired sooner (v2 replaced the PWM with the kick in one PIO step).
   Kept as drawn; the constant notes it may be cut to 0 or removed, since the ball isn't held during it.
4. **Kick at HV >= 100 V** (legacy 180 V): on purpose, the kick still reaches full power at 100 V.
5. On purpose, no change: `EV_DAMP_DONE` held time from the PWM start; Autokick Mode stays after a timeout; Disabled
   is one-way (legacy retried after 30 s); max hold removed (the timer covers it) and the 30 V floor ends a damp the
   plunger can't hold (tune if it causes false failures).
6. Legacy's "already full at 206 V" check is covered by the DONE interrupt latch (see page 5, review note N-0).

`sim/tests/test_l6_modes.py` still uses `DAMP_SETTLE_US` (the simulator is already out of date, plan step 5).

## Pi side (for Matthew)

STATUS byte 0 numbers (above), `EV_ARM_EXPIRED` b, `EV_SAFE_CHG_DONE = 10`, fault code 4 unused.

## Shell reed switch (bench, 2026-12-14)

- The old reed's glass was broken: on GPIO 9 (digital, no flywire yet) it read 1 with the magnet held. The new reed
  reads 0 held at the magnet and 1 away, read every 100 ms.
- The reed's resistor was ~500k, which put open at ~2.75 V, above `SHELL_DISCONNECTED_MIN_V` (2.5 V), so the shell
  would have read disconnected. Replaced with 100k: equal to R50, open at 1.65 V as `constants.py` expects.
- Shaken hard with the magnet held: stayed 0. The magnet was at the peak (x = 6.49 mm from the reed centre, 2026
  TDP 4.1); the reed closes from about 3 mm to 15 mm, so the ~3.5 mm margin covers how much the shell shifts when
  put on. The magnet is fixed in the shell, so the peak is the real position. The reed design works.
- Holder redesign (print without the supports, no stress on the glass): give the glass clearance, not a press fit,
  and hold the reed by its leads, clamped at least 2 mm from the glass.
- Flywire: SHELL_OFF net to GPIO 28 (`PIN_ADC_SHELL`), with 0.01 µF from GPIO 28 to ground at the pin. The divider is
  50k seen from the ADC (100k ∥ 100k), too high for the ADC to sample accurately on its own; the cap holds the level
  for each sample and filters HV switching noise. RC = 0.5 ms (1 ms disconnected), well under `SHELL_SAMPLE_MS`.

## Next

0. **Merge Mode, Kick and Damp into one machine** (`MODE-MERGE-PLAN.md`, agreed 2026-12-15): charts, then code,
   then the board scenarios, before the HV bring-up. **Charts and code done 2026-12-15** (`state_machines/mode_sm/`);
   **Open:** run `scenarios.run_all(False)` on the board, and `scenarios.run_real_shell()` with the real reed.
0b. **C version started 2026-12-15** (`rp2040firmware_c/`, see its README): mode and charge machines ported, 78 PC
   checks pass (`sh tests/run_tests.sh`). MicroPython stays the board firmware until the C one passes the same tests.
   Next: the supervisor, then the hardware layer with the Pico SDK (VS Code "Raspberry Pi Pico" extension).
1. Flywire the shell to GPIO 28 with the 0.01 µF cap, then check open ≈ 1.65 V, closed ≈ 0 V, unplugged ≈ 3.3 V
   at the ADC before tuning the `[BENCH]` shell thresholds. **Done 2026-12-15** (`firmware_testing/poll_reed_adc.py`):
   closed 0.01 V, open 1.66 V, unplugged 3.30 V, clean switching. The `[BENCH]` thresholds (0.3 / 1.2 / 2.5 V) fit with
   wide margins, no change. GPIO 9 is still on the net: its reset pull-down pulls open to ~0.5 V unless it is set to no
   pull (the firmware does, `board.py`; a bench script must too). No trace cut needed.
2. Delete the four leftovers above.
3. Decide item 2.
4. Simulator (plan step 5): new arrow tables and tests. Telemetry now prints `mode=` (every state name) and `mnum=`
   (STATUS byte 0); `bench/bring_up.py` already waits for `IdleMode`.
5. First board run done (65 checks, 0 failed from flash). Results, the video link and the open items are in
   `BOARD-TEST-PLAN.md`, "Board run results (2026-12-14)".
