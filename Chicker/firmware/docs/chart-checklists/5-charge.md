# Page 5: Charge chart changes

Changes to `flowcharts/chicker-charge-state-machine-v2.drawio`. Everything not listed stays as drawn.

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

| Done | Box | Comes from | Goes to | On entry |
|---|---|---|---|---|
| [ ] | Fault Overvoltage | ANY STATE, `HV >= 225` × 3 | Disabled | fault reason = overvoltage |
| [ ] | Safe Charge Test Done | Charged to ~50V, wait 5 s | Disabled | fault reason = safe charge test (in place of the arrow to "Too slow to charge") |

The fault boxes (Fault Overvoltage, Charging Disabled UVLO / thermal, Charging Disabled Too slow, Safe Charge Test
Done) each store their reason, then go to Disabled with no condition. Nothing pulls the machine out of them.
