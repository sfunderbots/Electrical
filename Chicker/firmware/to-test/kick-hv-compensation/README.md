# Kick pulse width scaled for the bank voltage

Goal: a kick fired from a low bank gets a slightly longer pulse, so it comes out closer to a full-bank kick. The HV
is read **once, at the fire**, and that one pulse is scaled. Nothing adjusts during the pulse.

Status: **staged, not applied.** Ready to go into the firmware when we get to it. It goes in switched off, so applying
it changes nothing until a switch is turned on.

## Why

Both pages fire a kick at any HV ≥ 100 V (`KICK_MIN_HV`):

| Page | HV at the fire | Needs it? |
|---|---|---|
| Kick (autokick) | 206–210 V, the bank sits full between kicks | rarely, gain ≈ 1.0 there |
| Damp, Kick with PW Assigned | anywhere 100–210 V: the hold drains the bank and Coil Off Wait fires straight away at ≥ 100 V | **yes**, this is the one we can't predict |

The damp's Initial Kick is left out: Charge Hold makes it wait for HV ≥ 180 V (`DAMP_MIN_HV`), so it always fires from a near-full bank.

How much weaker is a low-bank kick? The bank holds ½CV², so at 100 V it has 23 % of the energy it has at 210 V. How the
kick itself changes with HV is not that simple: the coil current ramps up during the pulse and the plunger moves. That
curve has to be **measured**, which is what the table is for.

## How it works

```
fired_PW = kick_PW x gain(HV)          gain from KICK_COMP_TABLE, straight lines between points
                                        capped at KICK_MAX_US (5000 us), the GUARD's cap
```

`KICK_COMP_TABLE` is (HV, gain) points, measured on the bench. The table is used rather than a formula so each bench
result goes straight in, with no fitting. A full bank is gain 1.0. Below the first point or above the last, the end
gain holds. The gains go up as HV goes down and are kept small on purpose (the placeholder top is 1.30 = +30 %), so
it is never excessive.

Placeholder table, from (210/HV)^0.5 capped at 1.3, **until the bench numbers replace it**:

| HV | 100 | 130 | 160 | 190 | 210 |
|---|---|---|---|---|---|
| gain | 1.30 | 1.27 | 1.15 | 1.05 | 1.00 |

EV_KICK_FIRED `a` reports the PW **really fired** (the scaled one), `b` the HV it was read at. The Pi knows what it
asked for, so the event tells it what actually happened.

## Measuring how the kick changes between 100 and 210 V

The damp is the test rig: the hold drains the bank, the kick after it fires at whatever is left, and EV_KICK_FIRED
`b` logs that HV. A longer hold (or a higher duty) lands the kick at a lower HV. Keep both switches **off** while
measuring, so `a` is the PW asked for.

Kick strength = ball speed: film at 240 fps (phone slow-mo) past two tape marks 0.5 m apart, count the frames,
speed = 0.5 m / (frames / 240). `to-test/kick-speed-calibration` has ways to measure it without the camera.

1. **Sweep 1, PW at a full bank.** Autokick at ~208 V, PW = 0.8, 1.0, 1.15, 1.3, 1.5 × your normal PW, 3 kicks each:
   speed against PW.
2. **Sweep 2, HV at your normal PW.** Damp kicks with holds that land the kick near 190, 160, 130 and 100 V,
   3 kicks each: speed against HV.
3. **The table.** At each HV point, sweep 2 gives the speed as a fraction of full-bank speed, say 0.8 at 130 V.
   Sweep 1 gives the PW that is 1 / 0.8 = 1.25 × faster than normal at a full bank, say 1.3 × normal PW. That 1.3 is
   the gain at 130 V. Write the gains in, cap them where they get excessive.
4. **Check.** Turn `KICK_COMP_ON` on, repeat two or three points of sweep 2: the speeds should be close to
   the full-bank speed.

Step 3 assumes HV and PW act separately on the kick. Step 4 is what checks that.

**Open:** sweep 2 needs damp kicks at chosen HVs. The hold time sets that only roughly; bins of ±10 V are fine.

## Applying it (edits for later, each its own C#)

**A1. `constants.py`**, Kick section, after `BEAM_ACTIVE_LOW`, append:

```python
# /* NEW ========================== */
# Kick PW scaled for HV, read once at the fire. (HV, gain) points, straight lines between.
# Placeholders from (210/HV)^0.5 capped at 1.3: replace with the bench sweeps (to-test/kick-hv-compensation)
KICK_COMP_TABLE = ((100.0, 1.30), (130.0, 1.27), (160.0, 1.15), (190.0, 1.05), (210.0, 1.00))
# one switch: the damp's kick fires from the Kick sheet too; at 206-210 V the gain is 1.00 anyway
KICK_COMP_ON = False             # [NEW] autokick and the kick after a hold (bank anywhere from 100 V)
# /* END ========================== */
```

**A2. `hardware/kicker.py`**, after `damp_duty`, append `kick_PW_for_HV` from `kick_pw_for_hv.py` (the NEW block only).

**A3. `state_machines/mode_sm/mode_output_logic.py`**

Import line, before:
```python
from hardware.kicker import (damp_duty, NO_KICKER_ACTION, ACT_FIRE_PW, ACT_START_PWM, ACT_RENEW_PWM, ACT_SET_DUTY,
                             ACT_STOP_PWM)
```
after:
```python
from hardware.kicker import (damp_duty, NO_KICKER_ACTION, ACT_FIRE_PW, ACT_START_PWM, ACT_RENEW_PWM, ACT_SET_DUTY,
                             ACT_STOP_PWM, kick_PW_for_HV)
```

`KICK_WITH_PW_ASSIGNED` in `_outputs_on_kick_sheet`, before:
```python
            self.kicker_action = (ACT_FIRE_PW, self.kick_PW)

            # voltages are sent in tenths of a volt
            HV_tenths = int(inputs.HV_voltage * 10)
            self.event = (P.EV_KICK_FIRED, self.kick_PW, HV_tenths, 0)
```
after:
```python
            # /* CHANGED: PW scaled for the HV read now, when switched on */
            fired_PW = self.kick_PW
            if self.constants.KICK_COMP_ON:
                fired_PW = kick_PW_for_HV(self.constants, self.kick_PW, inputs.HV_voltage)

            self.kicker_action = (ACT_FIRE_PW, fired_PW)

            # voltages are sent in tenths of a volt, a = the PW really fired
            HV_tenths = int(inputs.HV_voltage * 10)
            self.event = (P.EV_KICK_FIRED, fired_PW, HV_tenths, 0)
            # /* END ========================== */
```

**A4.** None: since the merge (2026-12-15) the damp's kick fires from the Kick sheet's Kick with PW Assigned, so A3
covers both.

**A5. Charts:** on kick-sheet, the "Kick with PW Assigned" box becomes "fire kick_PW x gain(HV), if on
(KICK_COMP_TABLE)".

**A6. Docs:** a row in `docs/CHANGES-v2.md`, and the sweeps above as a step in `docs/plans/BOARD-TEST-PLAN.md`.

With both switches off, the scenarios' "EV_KICK_FIRED with the PW" checks still pass unchanged.

## Files

| File | Runs on | What it does |
|---|---|---|
| `kick_pw_for_hv.py` | board (the NEW block) / PC (the check) | the helper for A2; `python kick_pw_for_hv.py` checks it |
| `README.md` | – | this |

## The damp duty's HV adjustment (tuning note)

The damp hold already adjusts its duty for HV every 25 ms (`DAMP_COMP_MODE`). Mode 2, the RoboCup formula in use now,
**barely moves**: with 12 % asked for, the duty is 12 % down to ~95 V and only 13 % below that, because of the
whole-% rounding and the 0.1 exponent. Mode 1 (hold force, D0 × V_start / V, capped at 2×) does what the name says:
12 → 14 → 17 → 22 % as the bank goes 200 → 170 → 140 → 110 V (the power limit still applies on top). Both are already
in the firmware, so on the bench switching is just changing `DAMP_COMP_MODE`. Whether the ball slips as the bank
drains is the test.
