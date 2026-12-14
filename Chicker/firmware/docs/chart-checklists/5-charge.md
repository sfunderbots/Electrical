# Page 5: Charge chart changes

Code: `rp2040firmware/state_machines/charge_sm/` (brought in line 2026-12-14).

`flowcharts/charge-sm.drawio`. This page holds only what is on the drawing and what has been
decided. Everything else is in **Open** at the bottom, to talk about before it goes on the chart or stays in the
code. Run order each pass: supervisor → mode → kick → damp → **charge**.

**How to read this page (same rules as pages 2–4):** outputs are held for as long as the machine is in that state;
the ANY STATE boxes are checked first.

## Diagram

```
ANY STATE (not disabled or current state) ── battery_ok == 0 ──▶ Wait for Bat
ANY STATE (not disabled or current state) ── chg_stop_mode_ctrl == 1 ──▶ Inhibited
ANY STATE (not disabled or current state) ── battery_ok == 1 && chg_stop_mode_ctrl == 0 && chg_hold_mode_ctrl == 1 ──▶ Not Charging
ANY STATE (except disabled) ── HV >= 225 for 3 readings in a row ──▶ overvoltage fault

Battery start-up path
  Wait for Bat ── battery_ok == 1 && chg_stop_mode_ctrl == 0 ──▶ New Charge from Bat
  New Charge from Bat ── Wait for 2s ──▶ Charge Toggle Reset

Mode-machine path
  Inhibited ── battery_ok == 1 && chg_stop_mode_ctrl == 0 ──▶ Not Charging ── chg_hold_mode_ctrl == 0 ──▶ New Charge
  New Charge ── Wait for 50ms ──▶ Charge Toggle Reset
  Charge Toggle Reset ── time since last chg >= 500ms ──▶ Charge Toggle Wait

Charge cycle
  Charge Toggle Wait ── wait for 50ms ──▶ ◇ ── done == 1, latched ──▶ Charge Started
                                          └── done == 0, latched ──▶ UVLO/thermal fault
  Charge Started ── safe_chg == 0 && time since last chg >= 4500ms ──▶ ◇ ── done == 0 ──▶ Assuming Charged
                                                                     └── done == 1 ──▶ Too slow to charge fault
  Charge Started ── safe_chg == 1 && time since last chg >= 236ms ──▶ Charged to ~50V
  Charged to ~50V ── wait 5s ──▶ Safe Charge Test Done ──▶ Disabled
  Assuming Charged ── time since last chg >= 5000ms ──▶ Charge Toggle ──▶ Charge Toggle Wait

Faults
  UVLO/thermal fault / Too slow to charge fault / overvoltage fault ──▶ Disabled
```

Decided 2026-12-13:
- Startup removed: the 500 ms GUARD always passed on the battery path anyway. Done in code 2026-12-14: remove Startup and
  `first_cycle`.
- Charge Toggle Reset from Bat removed: New Charge from Bat goes to Charge Toggle Reset (it was a copy). Done in code 2026-12-14:
  remove `CHARGE_TOGGLE_RESET_FROM_BAT`.
- The battery path stays separate from the mode-machine path. Its 2 s wait before charging is a safety feature, not
  the battery debounce. Charge reads `battery_ok`, not the supervisor's `ready`.
- `battery_ok == 1` stays on the arrows into New Charge from Bat and Not Charging, as a fallback (the mode machine's
  stop covers it too). Done in code 2026-12-14: check `battery_ok` there as drawn.
- Charge Toggle and New Charge stay separate: New Charge is the wait after a hold ends; Charge Toggle is the
  top-off toggle. Charge Toggle → Charge Toggle Wait has no label, so CHARGE is low for one pass (the LT3750 needs
  20 µs), as in the old firmware. Done in code 2026-12-14: remove the 50 ms `CHARGE_TOGGLE_LOW_MS` wait (code only, not in the
  old firmware).
- Stop or hold during the 2 s battery wait is not handled: not a realistic case (the machine charges
  through the mode-machine path then).
- Overvoltage: `HV >= 225` for 3 readings in a row, so one noisy reading cannot lock the board out (as in the code).
- No charge events, no cycle counter: STATUS already shows each toggle (`FL_CHARGING` changes send an extra STATUS
  within 5 ms). Done in code 2026-12-14: remove `cycles` from `charge_sm.py`; the simulator test counts trips to Assuming
  Charged itself.

## Legend box

- [x] Inputs: `chg_stop_mode_ctrl`, `chg_hold_mode_ctrl`, `battery_ok`, `HV`, `done` (and "latched"), `safe_chg`
- [x] Outputs: `charger_disabled`, `event`, `charge_req`, `discharge_req`; 0 / none unless listed. No `fault`
  output and no `(fault)` variable (decided 2026-12-13): the supervisor keeps the fault from `EV_FAULT` (page 1).
- [x] `charge_req` / `discharge_req` are requests (renamed 2026-12-13): the power stage drives CHARGE and
  ~DISCHARGE, with its own 50 ms dead time between them.

## States and their outputs (add an output block to each state)

| Done | State | `charge_req` | `discharge_req` | `charger_disabled` | `event` |
|---|---|---|---|---|---|
| [x] | Wait for Bat (start) | 0 | 1 | 0 | none |
| [x] | New Charge from Bat | 0 | 0 | 0 | none |
| [x] | Inhibited | 0 | 1 | 0 | none |
| [x] | Not Charging | 0 | 0 | 0 | none |
| [x] | New Charge | 0 | 0 | 0 | none |
| [x] | Charge Toggle Reset | 0 | 0 | 0 | none |
| [x] | Charge Toggle Wait | 1 | 0 | 0 | none |
| [x] | Charge Started | 1 | 0 | 0 | none |
| [x] | Charged to ~50V | 0 | 0 | 0 | none |
| [x] | Assuming Charged | 1 | 0 | 0 | none |
| [x] | Charge Toggle | 0 | 0 | 0 | none |
| [x] | UVLO/thermal fault | 0 | 0 | 0 | `EV_FAULT` (UVLO, HV) |
| [x] | Too slow to charge fault | 0 | 0 | 0 | `EV_FAULT` (too slow, HV) |
| [x] | overvoltage fault | 0 | 0 | 0 | `EV_FAULT` (overvoltage, HV) |
| [x] | Safe Charge Test Done | 0 | 0 | 0 | `EV_SAFE_CHG_DONE` (HV) |
| [x] | Disabled | 0 | 1 | 1 | none |

- Only Wait for Bat, Inhibited and Disabled discharge (decided 2026-12-13). The fault states and Safe Charge Test
  Done last one pass, and the power stage's 50 ms dead time comes first anyway, so Disabled dumps just as soon.
- `EV_FAULT` (decided 2026-12-13) is sent from the three fault states: each lasts one pass, so it goes once. Its
  fields: a = which fault, b = HV. The supervisor keeps a in STATUS byte 3 until reboot. Done in code 2026-12-14: send it from
  the fault states, not from Disabled; remove `self.fault` from `charge_sm.py`.
- Safe Charge Test Done (decided 2026-12-13): the end of a bench test is not a fault. It sends `EV_SAFE_CHG_DONE`
  (a = HV) once, then goes to Disabled so it cannot charge again until a power cycle. Done in code 2026-12-14: add
  `EV_SAFE_CHG_DONE = 10` to `comms/protocol.py`, remove `F_SAFE_CHARGE_TEST`.

## Also on the drawing

- [x] All 29 arrows are glued in the .drawio (checked 2026-12-13), so the arrow check can read them.
- [x] `{Power Stage}` in braces: hardware (diagram bracket style). Battery legend 14.4 / 14.0 V.

## Open (to talk about, not decided)

**Open 7: ANY STATE can pull a fault state away from Disabled.** The fault states and Safe Charge Test Done last one
pass, but the ANY STATE boxes are checked first. If `battery_ok == 0` (or a stop) on that pass, the machine goes to
Wait for Bat (or Inhibited) instead of Disabled, and later charges again after a fault. Recommendation: the three
"(not disabled or current state)" boxes also skip the fault states and Safe Charge Test Done; number the boxes in
checking order (1 overvoltage, 2 `battery_ok == 0`, 3 stop, 4 hold).
