# Page 7: Hardware

The drivers the machines ask, and the board's last-resort safety. All of this already works in
`rp2040firmware/hardware/power_stage.py`, `hardware/kicker.py`, `app.py` and `main.py`; this page draws what they do.
New file, `flowcharts/hardware.drawio` (suggested name). The power stage state names are mine (the code has flags,
not states): rename them freely.

**How to read this page (same rules as pages 2–6):** outputs are held for as long as the machine is in that state,
0 / none unless listed; the ANY STATE box is checked first.

## State machine: Power Stage (every pass, after the charge machine)

```
ANY STATE ── a pin reads back wrong ──▶ Readback Fault

( start ) ──▶ Discharging ── discharge_req == 0 ──▶ Both Off
              ▱ ~DISCHARGE = 0 ▱                    ▱ ~DISCHARGE = 1 ▱
                   ▲                                  │            ▲
                   │ (1) discharge_req == 1 &&        │ (2) charge_req == 1 && discharge_req == 0 &&
                   │     time since CHARGE fell > 50 ms     time since ~DISCHARGE rose > 50 ms
                   └──────────────────────────────────┤            │ charge_req == 0 || discharge_req == 1
                                                      ▼            │
                                                   Charging ───────┘
                                                   ▱ CHARGE = 1, ~DISCHARGE = 1 ▱
```

| Done | State | CHARGE pin | ~DISCHARGE pin | `charge_on` | `discharging` | Lasts |
|---|---|---|---|---|---|---|
| [ ] | Discharging (start) | 0 | 0 (dump on) | 0 | 1 | until `discharge_req == 0` |
| [ ] | Both Off | 0 | 1 | 0 | 0 | until a request and its 50 ms dead time |
| [ ] | Charging | 1 | 1 | 1 | 0 | until `charge_req == 0` or `discharge_req == 1` |
| [ ] | Readback Fault | 0 | 0 | 0 | 1 | until reboot: raises `PowerStageError`, see Crash flowchart |

| Done | From | Label | To |
|---|---|---|---|
| [ ] | ANY STATE | a pin reads back different from what was written (checked after every write) | Readback Fault |
| [ ] | Discharging | `discharge_req == 0` | Both Off |
| [ ] | Both Off (1) | `discharge_req == 1 && time since CHARGE fell > 50 ms` | Discharging |
| [ ] | Both Off (2) | `charge_req == 1 && discharge_req == 0 && time since ~DISCHARGE rose > 50 ms` | Charging |
| [ ] | Charging | `charge_req == 0 \|\| discharge_req == 1` | Both Off |

- Inputs: `charge_req`, `discharge_req` (charge machine, page 5). Both at once: discharge wins.
- Outputs: the two pins; `charge_on` (to the charge machine: "time since last chg" starts at its rising edge; to the
  supervisor: `FL_CHARGING`); `discharging` (supervisor: `FL_DISCHARGING`); `readback_ok` (Watchdog below).
- 50 ms = `CHG_DISCHARGE_DEADTIME_MS`, in both directions. Strictly more than 50 ms: `ticks_ms` has 1 ms steps, so
  `>= 50` could pass after 49.x ms. Each time is taken when the pin is written, not at the start of the pass.
- Boot: `main.py` drives CHARGE and ~DISCHARGE low before anything else is imported (the RP2040's reset level), so
  the board starts dumping, which is Discharging.

## Kicker driver: actions (asked by Kick and Damp, pages 3–4)

The kick pin belongs to one PIO program from boot to shutdown. Each action is a command to it:

| Done | `kicker_action` | What the driver does | Can fail? → fault |
|---|---|---|---|
| [ ] | fire PW | queues one pulse of PW to the PIO | self-test failed → `F_KICKER_REFUSED` |
| [ ] | start PWM | starts a damping hold (freq, duty) that ends by itself after its duration | self-test failed → `F_KICKER_REFUSED` |
| [ ] | renew PWM | the running hold runs for its duration again from now | no hold running → `F_KICKER_REFUSED` (Open 2) |
| [ ] | set duty | the running hold uses the new duty from its next 25 ms segment | never (ignored with no hold) |
| [ ] | stop PWM | ends a running hold (an abort); a single kick pulse is left to finish | pin still high → `F_KICKER_READBACK` |
| [ ] | abort | pin LOW within one PIO cycle, everything queued dropped | pin still high → `F_KICKER_READBACK` |

- Outputs: `pwm_running` (a hold is running; only app.py's GC quiet check reads it, Mode keeps `damp_active`),
  `last pulse time` (Open 1), `ok` (self-test).
- Every pass, after the actions: **service** keeps the PIO fed during a hold, at most one 25 ms segment queued
  behind the running one (`DAMP_SEGMENT_MS`), and sets `pwm_running = 0` when the hold has run out.
- PW outside `KICK_MIN_US`–`KICK_MAX_US` stops the program (see Crash flowchart). The Kick and Damp GUARDs cap PW
  first, so this cannot happen from a command.

Safety, from the PIO program itself (no code needed):
- [ ] The pin is LOW except during the on-phase of a pulse, including while waiting for the next command.
- [ ] If the main loop hangs during a hold, the PIO runs out of segments and the pin is LOW within 2 segments (50 ms).
- [ ] At boot the driver checks the PIO really owns the pin and the pin is LOW (self-test). Failed → `ok = 0` and
  `EV_FAULT (F_KICKER_SELFTEST)`; every fire and PWM start is then refused.

## Flowchart: Run kicker actions (every pass, after Kick and Damp)

```
( Start ) ──▶ ◇ another kicker_action this pass? ◇ ── No ──▶ ▭ service the hold ▭ ──▶ ( End )
                         │ Yes                ▲
                         ▼                    │
              ▭ do the action ▭ ──▶ ◇ OK? ◇ ── Yes ┘
                                       │ No
                                       ▼
                     ◇ abort or stop PWM? ◇ ── Yes ──▶ ▱ EV_FAULT (F_KICKER_READBACK, action) ▱ ──┐
                                       │ No                                                       │
                                       ▼                                                          │
                          ▱ EV_FAULT (F_KICKER_REFUSED, action) ▱ ─────────────────────────────────┴──▶ (next action)
```

- [ ] Actions run in the order the machines asked for them this pass.
- [ ] A failed action sends `EV_FAULT` (a = the fault, b = which action); the supervisor keeps it in STATUS byte 3.

## Flowchart: Watchdog (every pass, last)

```
( Start ) ──▶ ◇ 3 s since boot? ◇ ── No ──▶ ( End )      (time to stop main.py from Thonny)
                    │ Yes
                    ▼
         ◇ HV read within 50 ms && readback_ok? ◇ ── Yes ──▶ ▭ feed the watchdog ▭ ──▶ ( End )
                    │ No
                    ▼
                 ( End )   (not fed: the RP2040 resets itself after 1 s)
```

- [ ] 3 s = `WATCHDOG_START_DELAY_MS`, 50 ms = `HV_STALE_MS`, 1 s = `WATCHDOG_MS` (0 switches it off).

## Flowchart: Crash (any error that stops the program, `main.py`)

```
( any error ) ──▶ ▭ CHARGE low, kick and chip pins LOW ▭ ──▶ ▭ wait 60 ms (dead time + 10) ▭ ──▶ ▭ dump (~DISCHARGE low) ▭
              ──▶ ▱ print the error (USB) ▱ ──▶ ( stopped ) ── watchdog started and not fed ──▶ ( reboot after 1 s )
```

- [ ] Covers `PowerStageError` (Readback Fault), a PW out of range, and any bug; also Thonny's Stop.
- [ ] The kick pin is handed back from the PIO to a plain output, LOW. The chip pin (chip IGBT, never fired) is
  held LOW too.
- [ ] Reboot only if the watchdog was already running (3 s after boot); before that the board stays stopped, safe.

## Open (to talk about, not decided)

**~~Open 1~~ Done 2026-12-14: `last pulse time`** is in `kicker.py` (`last_pulse_time_ms` / `_us`). Set by a fire,
every pass while a hold runs, and when a hold stops (stop, abort, or it runs out), so it covers the PWM. Boot counts
as a pulse. Kept in ms for the long waits and in µs for Wait for Settle (5 × PW) (`ticks_us` wraps after ~9 min).

**Open 2: renew PWM after the hold has run out is a fault.** The hold is started with the damp timeout as its
duration, and Damp's Wait leaves on `damp_timer >= timeout`. If a DAMP renew lands in the last pass, the hold may
already have ended, and the renew sends `EV_FAULT (F_KICKER_REFUSED)`. Recommendation: a renew with no hold running
is not a fault (nothing to renew; Damp Done follows). As built (2026-12-14) it can't happen: the hold runs for the
timeout + 50 ms (2 segments) from Start Damping PWM or the renew, and `damp_timer` restarts in the same pass (Start
Damping PWM, or the DAMP that renews), so Wait always times out first.

**~~Open 3~~ Done 2026-12-14: fire replacing PWM** is removed from `kicker.py`: every damp kick stops the PWM first in
its own state (page 4).
