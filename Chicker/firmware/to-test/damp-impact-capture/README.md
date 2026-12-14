# Seeing the ball hit the plunger, recorded during a real damp

Goal: find out offline whether a ball hitting the held-out plunger can be seen in the bank voltage (HV) during a damp.
Only once the recordings show it clearly does a detector go into the firmware (a chart change).

The first version (`bench_impact_capture.py`, now in this folder) drives the kicker directly (manual charge to
60–205 V, constant duty). `damp_impact_capture.py` runs **the real firmware** (supervisor, mode, damp and charge machines, exactly
as in a match) and only stands in for the Pi, so the recording shows a real damp: Charge Hold, the Initial Kick, the
5 × PW settle, the PWM start and the duty changing with HV every 25 ms. How the signal is expected to look, the sense
chain and the detector are explained in `HOW-IT-WORKS.md`.

Status: **test code, not part of the firmware.** Not run on a board yet.

## Files

| File | Runs on | What it does |
|---|---|---|
| `damp_impact_capture.py` | board | runs the firmware, sends heartbeats, CHARGE, a DAMP, records HV during the damp, sends IDLE (dump), prints the recording |
| `hv_dma_capture.py` | board | records HV fast: ADC free-running, DMA into a buffer (needs MicroPython 1.22+, `rp2.DMA`) |
| `host_analyse.py` | PC | reads saved recordings: noise, hold current, what the firmware did and when, impacts the detector finds; `--plot` |
| `impact_detector.py` | PC | the step detector `host_analyse.py` runs on the recording |
| `bench_impact_capture.py` | board | the first version: manual charge to 60–205 V, constant duty, no state machines. For the first hits at a low voltage (`HOW-IT-WORKS.md`, "Low-voltage runs") |
| `test_impact_detector.py` | PC | checks the detector on synthetic traces: `python test_impact_detector.py` |
| `HOW-IT-WORKS.md` | – | the sense chain, why the detector looks for a step, its synthetic results, what to try if the signal is too small |

`host_analyse.py` reads recordings from both capture scripts.

## Running it

**Safety:** high voltage. Solenoid clamped, kicker face clear. The firmware only damps a full bank (≥ 180 V, charges
to ~210 V), so there is no low-voltage start here: for the first hits use `bench_impact_capture.py` at 60 V.

1. Copy the firmware (`rp2040firmware/` contents + `canbus/`), `hv_dma_capture.py` and `damp_impact_capture.py` to the
   board. Stop `main.py` within 3 s of boot (Ctrl-C / Thonny Stop) or rename it. Check `import sys; sys.version` is
   1.22 or newer.
2. Run one damp and save what it prints:
   `mpremote exec "import damp_impact_capture as d; d.run()" > damp_ball1.txt`
   It waits for the battery, charges to 180 V, counts down, and sends the DAMP at **GO**: roll the ball in then (a
   ramp at a fixed height gives repeatable speeds and arrival times). The bank is dumped at the end, also after an
   error or Ctrl-C.
3. `python host_analyse.py damp_ball1.txt --plot`

`run()` settings:

| Setting | Default | Note |
|---|---|---|
| `hold_ms` | 3000 | the DAMP's timeout (match default); keep it about as long as `capture_s` |
| `rate_hz`, `capture_s` | 12 500, 3.0 | the recording starts at the damp's Charge Hold. `rate_hz × capture_s × 2` bytes must fit in RAM next to the firmware (~80 KB): 25 kS/s × 1.6 s is the same size, less time, less noise after averaging |
| `comp_mode` | as `constants.py` | 0 = constant duty (no HV adjustment), to compare against a hold where the duty steps every 25 ms |
| `countdown_s` | 3 | seconds before GO |
| `ignore_shell` | True | turns the shell monitor off, as the Pi can (0x2A3): no shell on the bench |
| `freq_hz`, `duty_pct`, `initial_kick_us` | 30 kHz, 12 %, 800 µs | the DAMP command's settings |

## What it changes for the run (test script only, no firmware file changes)

* **Watchdog off** (`WATCHDOG_MS = 0`): printing the recording takes seconds without a loop pass.
* **Shared ADC:** the RP2040 has one ADC. While the DMA records HV, the firmware's own HV reading comes from the
  newest recorded samples (averaged as `board.hv_raw` does), and the battery, shell and 5 V readings keep their last
  value (a 3 s recording is shorter than the battery's 3-reading debounce). Everything is put back when the recording ends.
* USB telemetry off, so the bench messages stay readable.

## What a recording holds

`BEGIN_CAPTURE`, a `META` line (rate, sample count, damp settings, HV before / after), `EVENT` lines, the samples
(12-bit ADC counts), `END_CAPTURE`. Each `EVENT` is `sample HV text`: every damp state change, every kicker action
(fire, start / renew / stop PWM, set duty) and every charge state change during the recording.
`host_analyse.py` prints them with their times, says how long after the last duty change each impact came, and
draws them as vertical lines (duty changes faint).

## Test plan

1. **Damp, no ball** (several runs): what a real damp looks like, the hold current, and whether the duty changes
   alone trigger the detector.
2. The same with `comp_mode=0`: a hold with no duty steps, for comparison.
3. **Damp + ball**: several speeds, several runs each. Do the hits stand out from the duty steps? Which sign? How big?
4. **Bounces and misses**: a ball that bounces off, one that glances, the robot bumped without a ball.

Then, as in `HOW-IT-WORKS.md` ("Then"): a clear signal → a live detector and a chart change; too small →
a current-sense resistor on the coil, or a plunger position sensor.
