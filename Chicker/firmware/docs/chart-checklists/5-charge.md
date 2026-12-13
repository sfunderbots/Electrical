# Page 5: Charge chart changes

Changes to `flowcharts/chicker-charge-state-machine-v2.drawio`. Everything not listed stays as drawn. The diagram and
the outputs table below show the **whole** machine after the changes (as built in `state_machines/charge_sm.py`), so
you can redraw from them. Run order each pass: supervisor → mode → kick → damp → **charge**.

**How to read this page (same rules as pages 2–4):** every state lists every output, held for as long as the machine
is in that state; arrows are checked in the numbered order, the ANY STATE boxes first.

## Diagram (after the changes)

```
ANY STATE 1 (except Disabled, the 4 fault states) ──── HV >= 225 V for 3 readings in a row ──▶ Fault Overvoltage
ANY STATE 2 (except Wait for Bat, Disabled, faults) ── battery_ok == 0 ──────────────────────▶ Wait for Bat
ANY STATE 3 (except Inhibited, Wait for Bat, ...) ──── chg_stop_mode_ctrl == 1 ──────────────▶ Inhibited
ANY STATE 4 (except Not Charging, Disabled, faults) ── chg_stop_mode_ctrl == 0 && hold ──────▶ Not Charging

Battery start-up path
  Wait for Bat ── chg_stop_mode_ctrl == 0 ──▶ Startup (reset vars) ── (next pass) ──▶ New Charge from Bat
  New Charge from Bat ── 2 s in the state ──▶ Charge Toggle Reset from Bat
  Charge Toggle Reset from Bat ── GUARD: first cycle || time since last chg >= 500 ms ──▶ Charge Toggle Wait

Mode-machine path (stopped or held, then charging again)
  Inhibited ── chg_stop_mode_ctrl == 0 ──▶ Not Charging ── hold == 0 ──▶ New Charge
  New Charge ── 50 ms in the state ──▶ Charge Toggle Reset
  Charge Toggle Reset ── GUARD: first cycle || time since last chg >= 500 ms ──▶ Charge Toggle Wait

Charge cycle
  Charge Toggle Wait ── CHARGE high for 50 ms ──▶ ◇ done latched? ◇ ── 1 ──▶ Charge Started
                                                                  └── 0 ──▶ Charging Disabled UVLO/thermal
  Charge Started ── safe_chg == 0 && time since last chg >= 4500 ms ──▶ ◇ done? ◇ ── 0 ──▶ Assuming Charged
                                                                                └── 1 ──▶ Charging Disabled Too slow
  Charge Started ── safe_chg == 1 && time since last chg >= 236 ms ──▶ Charged to ~50V
  Charged to ~50V ── 5 s in the state ──▶ Safe Charge Test Done
  Assuming Charged ── time since last chg >= 5000 ms ──▶ Charge Toggle ── 50 ms in the state ──▶ Charge Toggle Wait

Faults (one pass each, nothing pulls the machine out)
  Fault Overvoltage / Charging Disabled UVLO/thermal / Charging Disabled Too slow / Safe Charge Test Done
      ── (next pass) ──▶ Disabled (never left until reboot)
```

- "hold" = `chg_hold_mode_ctrl == 1`. "time since last chg" counts from the moment the CHARGE pin really goes high
  (the power stage can hold it back for its 50 ms dead time). "first cycle" = no cycle since Startup.
- Every charge decision uses timers and the DONE pin, never the HV reading. The one exception is the overvoltage
  ANY STATE, a safety net.

## States and their outputs (the drawing has no output blocks yet: add these)

| Done | State | `CHARGE` | dump | `charger_disabled` | `fault` | Also does | Lasts |
|---|---|---|---|---|---|---|---|
| [ ] | Wait for Bat (start) | low | on | 0 | — | — | until a battery and no stop |
| [ ] | Startup (reset vars) | low | off | 0 | — | forget the last cycle (first cycle again) | one pass |
| [ ] | New Charge from Bat | low | off | 0 | — | — | 2 s (battery settles) |
| [ ] | Charge Toggle Reset from Bat | low | off | 0 | — | — | until the GUARD |
| [ ] | Inhibited | low | on | 0 | — | — | until the stop ends |
| [ ] | Not Charging | low | off | 0 | — | — | until the hold ends |
| [ ] | New Charge | low | off | 0 | — | — | 50 ms (a cycle needs a rising edge) |
| [ ] | Charge Toggle Reset | low | off | 0 | — | — | until the GUARD |
| [ ] | Charge Toggle Wait | high | off | 0 | — | — | 50 ms |
| [ ] | Charge Started | high | off | 0 | — | — | until 4500 ms (236 ms bench) |
| [ ] | Charged to ~50V | low | off | 0 | — | — | 5 s (time to measure) |
| [ ] | Assuming Charged | high | off | 0 | — | count the cycle (telemetry only) | until 5000 ms (top-off) |
| [ ] | Charge Toggle | low | off | 0 | — | — | 50 ms |
| [ ] | Fault Overvoltage | low | on | 0 | overvoltage | — | one pass |
| [ ] | Charging Disabled UVLO/thermal | low | on | 0 | UVLO | — | one pass |
| [ ] | Charging Disabled Too slow | low | on | 0 | too slow | — | one pass |
| [ ] | Safe Charge Test Done | low | on | 0 | safe charge test | — | one pass |
| [ ] | Disabled | low | on | 1 | kept | event `EV_FAULT` (fault, HV) | forever (Open 1) |

- `CHARGE` and dump go to the power stage, which never lets both be on together (its own 50 ms dead time).
- CHARGE stays high through Charge Started and Assuming Charged: the LT3750 stops by itself at its target, and the
  next cycle starts with Charge Toggle (CHARGE low 50 ms, then high again).
- `charger_disabled = 1` makes the supervisor's `ready = 0`, so the mode machine goes to Not Ready (page 1, 2).

## Legend box

- [ ] `chg_hold_mode_ctrl` stays as drawn, now written by the mode machine only (it copies Kick's or Damp's hold request in
  Autokick Mode / Damp Mode): 1 = stop charging but keep the caps charged. Ignored while stopped.
- [ ] `chg_stop_mode_ctrl` (mode machine) now means: 1 = stop charging and dump, set in Idle Mode (the Pi asked),
  Not Ready (the supervisor's safety stop, passed down by the mode machine).
- [ ] No input from the supervisor: only the mode machine talks to the charge machine.
- [ ] "hold" below = `chg_hold_mode_ctrl == 1`.
- [ ] Renamed 2026-12-12, wherever they appear on this chart: `chg_ok` → `battery_ok`, `chg_disable_chip_level` →
  `charger_disabled`.

## Labels to change

| Done | Arrow | New label |
|---|---|---|
| [ ] | ANY STATE → Not Charging | `chg_stop_mode_ctrl == 0 && hold` |
| [ ] | Inhibited → Not Charging | `chg_stop_mode_ctrl == 0` |
| [ ] | Wait for Bat → Startup | `chg_stop_mode_ctrl == 0` |
| [ ] | ANY STATE (overvoltage) → … | `HV >= 225` for 3 readings in a row (`OVERVOLT_V`, `OVERVOLT_SAMPLES`) |
| [ ] | ANY STATE box texts | "(not Disabled, not a fault state, or current state)" |
| [ ] | ANY STATE → Wait for Bat | `battery_ok == 0` (rename only) |
| [ ] | Disabled box text | "Disabled, set `charger_disabled = 1`" (rename only) |

`battery_ok == 1` is dropped from these labels: `chg_stop_mode_ctrl == 0` already means a battery (no battery → the
supervisor's `ready = 0` → the mode machine's Not Ready, `chg_stop_mode_ctrl = 1`, in the same pass). The ANY
STATE → Wait for Bat arrow (renamed only) and ANY STATE `chg_stop_mode_ctrl == 1` → Inhibited stay as drawn.

## Boxes to add (in the code already)

| Done | Box | Comes from | Goes to | Output (one pass) |
|---|---|---|---|---|
| [ ] | Fault Overvoltage | ANY STATE, `HV >= 225` × 3 | Disabled | fault reason = overvoltage |
| [ ] | Safe Charge Test Done | Charged to ~50V, wait 5 s | Disabled | fault reason = safe charge test (in place of the arrow to "Too slow to charge") |

The fault boxes (Fault Overvoltage, Charging Disabled UVLO / thermal, Charging Disabled Too slow, Safe Charge Test
Done) each store their reason, then go to Disabled with no condition. Nothing pulls the machine out of them.

## Also wrong on the current drawing

- [ ] "Charged to ~50V" is drawn as a rectangle: draw it as a state (ellipse), it waits 5 s.
- [ ] Several arrows around Charge Toggle Wait, Charge Started and Charged to ~50V are not glued to their boxes in
  the .drawio (they float). Glue both ends when you redraw, so the arrow check can read them.

## Open (decide before drawing)

**Open 1: Disabled sends `EV_FAULT` once, but Disabled is held forever.** With outputs held for the whole state, the
event would repeat every pass. Recommendation: send `EV_FAULT` from the four fault states (one pass each, they
already know the reason), so Disabled only holds its outputs.

**Open 2: Assuming Charged counts the cycle once, but lasts 5 s.** The counter is telemetry only, not on the chart.
Recommendation: leave it off the chart and note it in the code as code-only.
