# Page 5: Charge chart changes

Changes to `flowcharts/chicker-charge-state-machine-v2.drawio`. Everything not listed stays as drawn.

## Legend box

- [ ] `chg_hold_mode_ctrl` stays as drawn, now written by the mode machine only (Autokick Hold, Damp Hold and the two damp
  Pass boxes): 1 = stop charging but keep the caps charged. Ignored while stopped.
- [ ] `chg_stop_mode_ctrl` (mode machine) now means: 1 = stop charging and dump, set in Idle Mode (the Pi asked),
  Not Ready and Abort Kicker (the supervisor's safety stop, passed down by the mode machine).
- [ ] No input from the supervisor: only the mode machine talks to the charge machine.
- [ ] "hold" below = `chg_hold_mode_ctrl == 1`.

## Labels to change

| Done | Arrow | New label |
|---|---|---|
| [ ] | ANY STATE → Not Charging | `chg_stop_mode_ctrl == 0 && hold` |
| [ ] | Inhibited → Not Charging | `chg_stop_mode_ctrl == 0` |
| [ ] | Wait for Bat → Startup | `chg_stop_mode_ctrl == 0` |
| [ ] | ANY STATE (overvoltage) → … | `HV >= 225` for 3 readings in a row (`OVERVOLT_V`, `OVERVOLT_SAMPLES`) |
| [ ] | ANY STATE box texts | "(not Disabled, not a fault state, or current state)" |

`chg_ok == 1` is dropped from these labels: `chg_stop_mode_ctrl == 0` already means a battery (no battery → the
supervisor's Wait for Bat → the mode machine's Abort Kicker, `chg_stop_mode_ctrl = 1`, in the same pass). The ANY
STATE `chg_ok == 0` → Wait for Bat and ANY STATE `chg_stop_mode_ctrl == 1` → Inhibited arrows stay as drawn.

## Boxes to add (in the code already)

| Done | Box | Comes from | Goes to | On entry |
|---|---|---|---|---|
| [ ] | Fault Overvoltage | ANY STATE, `HV >= 225` × 3 | Disabled | fault reason = overvoltage |
| [ ] | Safe Charge Test Done | Charged to ~50V, wait 5 s | Disabled | fault reason = safe charge test (in place of the arrow to "Too slow to charge") |

The fault boxes (Fault Overvoltage, Charging Disabled UVLO / thermal, Charging Disabled Too slow, Safe Charge Test
Done) each store their reason, then go to Disabled with no condition. Nothing pulls the machine out of them.
