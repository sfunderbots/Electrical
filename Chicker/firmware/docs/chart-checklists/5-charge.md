# Page 5: Charge chart changes

Changes to `flowcharts/chicker-charge-state-machine-v2.drawio`. Everything not listed stays as drawn.

## Legend box

- [ ] Replace `chg_hold_mode_ctrl` with `chg_hold_kick_ctrl` (kick machine) and `chg_hold_damp_ctrl` (damp machine):
  1 = stop charging but keep the caps charged. Ignored while stopped.
- [ ] Add `ready` (supervisor): 0 = stop charging and dump (battery, heartbeat, shell, Locked).
- [ ] `chg_stop_mode_ctrl` (boss) now means: 1 = the Pi asked for Idle (stop charging and dump).
- [ ] "hold" below = `chg_hold_kick_ctrl == 1 || chg_hold_damp_ctrl == 1`.

## Labels to change

| Done | Arrow | New label |
|---|---|---|
| [ ] | ANY STATE → Inhibited | `ready == 0 \|\| chg_stop_mode_ctrl == 1` |
| [ ] | ANY STATE → Not Charging | `chg_ok == 1 && ready == 1 && chg_stop_mode_ctrl == 0 && hold` |
| [ ] | Inhibited → Not Charging | `chg_ok == 1 && ready == 1 && chg_stop_mode_ctrl == 0` |
| [ ] | Not Charging → New Charge | `chg_hold_kick_ctrl == 0 && chg_hold_damp_ctrl == 0` |
| [ ] | Wait for Bat → Startup | `chg_ok == 1 && ready == 1 && chg_stop_mode_ctrl == 0` |
| [ ] | ANY STATE (overvoltage) → … | `HV >= 225` for 3 readings in a row (`OVERVOLT_V`, `OVERVOLT_SAMPLES`) |
| [ ] | ANY STATE box texts | "(not Disabled, not a fault state, or current state)" |

## Boxes to add (in the code already)

| Done | Box | Comes from | Goes to | On entry |
|---|---|---|---|---|
| [ ] | Fault Overvoltage | ANY STATE, `HV >= 225` × 3 | Disabled | fault reason = overvoltage |
| [ ] | Safe Charge Test Done | Charged to ~50V, wait 5 s | Disabled | fault reason = safe charge test (in place of the arrow to "Too slow to charge") |

The fault boxes (Fault Overvoltage, Charging Disabled UVLO / thermal, Charging Disabled Too slow, Safe Charge Test
Done) each store their reason, then go to Disabled with no condition. Nothing pulls the machine out of them.
