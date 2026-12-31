# Manual walkthrough — plan (2026-12-31)

The hand checklist, kept as its own plan. The semi-automated suite comes first: `GUIDED-TEST-PLAN.md`.

Every arrow of mode-sm, kick, damp and charge, walked by hand on the board with both break-beams and the shell
reed (flywired to GPIO28) real (`bench/onboard/walkthrough.py`). No battery or power pillar: the battery, HV,
DONE and 5 V are faked (`fake_plant.py`), and the heartbeat is sent for you. The kicker drives the CAN LED;
the real KICK pin is held low.

**Start:** `python bench/upload.py --port COM7`, then in the Thonny shell
`import sys; sys.path.insert(0, '/onboard'); import walkthrough; walkthrough.run(True)` (walk speed) or
`run(False)` (real speed). Ctrl-C ends it with every pin safe. A run that ends in Disabled needs a restart.

**Pauses:** it runs by itself and prints every state change. It pauses on entry to every mode state that waits
on something, and lists that state's triggers (its arrows out), then the ANY STATE ones (idle, charge, bat off,
hb off, shell off). The one-pass states never pause, nor Idle, Charge, Kick Ready and Damp Ready (they wait for a
command anyway).

| Paused in | Its triggers |
|---|---|
| Wait for Spacing | the spacing passing (Enter); kick (renew), damp |
| Wait for Kick | ball in BKBM1; kick (renew, restarts the arm timeout); damp; hv under 100 V holds it; nothing = timeout |
| Kick Charge Hold | DONE low; kick (renew), damp |
| Wait for Spacing and HV | the spacing and hv 180 V; damp (renew), kick (kick sheet), hv |
| Damp Charge Hold | Break2 closed for a good damp, open for stuck clear (the Initial Kick reads it); damp (renew), kick (kick sheet) |
| Wait for Settle | Break2 open for a good damp, left for a stuck test; kick (the damp lets it go), damp (renew) |
| Wait (first entry only, not after each duty adjustment) | close Break2 (catch), tap it (bounce); kick (Damp Done); damp (renew); hv 25 (HV floor); nothing = timeout |
| Coil Off Wait | the coil wait passing (Enter); kick (renew), damp |

While paused the firmware's clock stands still, so no timer sees the pause. A pause during a pulse or a damp hold
waits for the kick pin to be low, then halts the kicker's PIO: the LED stays off, and on Enter the hold goes on
from where it stopped. The pin interrupts still run, so Assign Kick and Assign Catch latch as on the robot, and a
`P` line shows each change. Typed commands wait for the next pass, as a CAN frame would. Enter goes on; Enter
while running pauses at once. `pause off` runs straight through, `pause on` puts them back. In the rows below,
press Enter at every pause unless the row says what to do there.

**What it prints:**

* `S <ms> <machine> <from> -> <to> after <N> ms ...`: N is the time spent in `<from>`, the number to compare with
  the chart. The line ends with beam, plunger, returned, armed, assigned, done and hv at that pass.
* `-- paused: ...`: both machines' states and times, then beam, plunger, returned, armed, assigned, kick_req,
  damp_req, break2_ok, done, hv; then what to do.
* `P <ms> <pin> = <level>`: BKBM1 ball, BKBM2 back, CHARGE, ~DISCHARGE, and at walk speed the kick LED.
* `E ...`: each event to the Pi, in words, then the numbers. `W ...`: replies. `N <ms> <text>`: your `note`.
* At real speed Wait ↔ HV Duty Adjustment is only counted (40 a second): `(N duty adjustments in Wait)`.

**Commands:** the firmware's own (`charge`, `idle`, `kick <us>`, `damp <hz> <duty%> <timeout_ms>`, `shell 0|1`,
`can <id> <bytes>`, `status`), plus `pause on|off`, `bat on|off`, `hb on|off`, `hv <V>`,
`fault uvlo|slow|overvolt`, `note <text>`.

**Timings:**

| | Real (chart) | Walk speed |
|---|---|---|
| Kick pulse | 500 µs (`kick 500`) | 60 ms (`kick 60000`; the KICK frame and EV_KICK_FIRED carry it in 2 bytes, 65 ms at most) |
| Initial Kick | 800 µs | 0.5 s |
| Wait for Settle, 5 × Initial Kick PW | 4 ms | 2.5 s |
| Spacing after the last pulse | 500 ms | 3 s |
| Arm timeout, from the AUTOKICK | 2 s | 5 s |
| Coil Off Wait | 50 ms | 1 s |
| Damp PWM / HV Duty Adjustment | 30 kHz / every 25 ms | 2 Hz (LED 250 ms on, 250 off) / every 500 ms |
| Damp | `damp 30000 12 1000` | `damp 2 50 4000` |
| Fake full charge, empty to 210 V | 2.5 s | 4 s |
| Charge: 2 s bat settle, 500 ms spacing, 50 ms toggle check, 4500 ms check, 5 s top-off | as charted | as charted |

Paused time is never counted, so a time below is the time the board ran.

## Run 1: boot and sensors

| # | Do | Expect | Time | ✓ |
|---|---|---|---|---|
| B1 | `run(True)` | mode `NotReady -> IdleMode`; charge stays `WaitForBat` (Idle stops charging) | battery read + shell filter | [ ] |
| B2 | Block BKBM1, then clear it | `P BKBM1 ball = 1`, then `= 0`. **Reversed = `BEAM_ACTIVE_LOW` is wrong: stop here** | — | [ ] |
| B3 | Close Break2, then open it | `P BKBM2 back = 1`, then `= 0` | — | [ ] |

## Run 2: Mode sheet and charging

| # | Do | Expect | Time | ✓ |
|---|---|---|---|---|
| M1 | `charge` | `IdleMode -> ChargeMode`; charge `WaitForBat -> NewChargeFromBat` | next pass | [ ] |
| M2 | wait | `NewChargeFromBat -> ChargeToggleReset -> ChargeToggleWait`; `P ~DISCHARGE = 1` before `P CHARGE = 1` | NewChargeFromBat: 2000 ms | [ ] |
| M3 | wait | `ChargeToggleWait -> ChargeStarted` (DONE rose) | 50 ms | [ ] |
| M4 | wait | `ChargeStarted -> AssumingCharged`, hv ~210 | ~4450 ms (4500 from the CHARGE edge) | [ ] |
| M5 | wait | top-off: `AssumingCharged -> ChargeToggle -> ChargeToggleWait -> ChargeStarted`, CHARGE low one pass | ~500 ms (5000 from the edge); repeats every 5 s | [ ] |
| M6 | `idle` | `ChargeMode -> IdleMode`, charge `-> Inhibited`; `P CHARGE = 0`, then `P ~DISCHARGE = 0` more than 50 ms later; hv falls | next pass | [ ] |
| M7 | `charge` | charge `Inhibited -> NotCharging -> NewCharge -> ChargeToggleReset -> ChargeToggleWait`; `~DISCHARGE = 1` more than 50 ms before `CHARGE = 1` | NewCharge: 50 ms; ToggleReset until 500 ms since the last CHARGE edge | [ ] |
| M8 | `bat off` | mode `-> NotReady`, charge `-> WaitForBat`; CHARGE low, dump on | one battery read (500 ms) | [ ] |
| M9 | `bat on` | `NotReady -> IdleMode`; charge stays `WaitForBat` | one battery read | [ ] |
| M10 | `hb off` | `IdleMode -> NotReady`, `E HEARTBEAT_LOST` | 5000 ms after the last heartbeat | [ ] |
| M11 | `hb on` | `NotReady -> IdleMode`, `E HEARTBEAT_ACQUIRED`, `E SHELL_READING` | next heartbeat (200 ms) | [ ] |
| M12 | take the shell off | `IdleMode -> NotReady` | the shell filter (`SHELL_FILTER_MS`) | [ ] |
| M13 | `shell 0` | `NotReady -> IdleMode` (the Pi's override) | next pass | [ ] |
| M14 | `shell 1`, then put the shell back on | `-> NotReady`, then `-> IdleMode` | the shell filter each way | [ ] |
| M15 | unplug the reed's flywire | `E SHELL_FAILURE`; mode stays `IdleMode`. Then plug it back | — | [ ] |
| M16 | `can 2A0 07` | `E CMD_REJECTED` (bad value); no state change | — | [ ] |

## Run 3: Kick sheet (`charge` and wait for AssumingCharged first)

| # | Do | Expect | Time | ✓ |
|---|---|---|---|---|
| K1 | `kick 60000` | `ChargeMode -> DeArmKick -> KickReady -> WaitForSpacing` (pause) `-> ArmKick -> WaitForKick`, armed=1, pause | one pass each (no pulse in the last 3 s) | [ ] |
| K2 | paused: block BKBM1, Enter | `WaitForKick -> KickChargeHold` (assigned=1) `-> KickWithPWAssigned` (done=0), LED on 60 ms, `-> DeArmKick -> KickReady`; charge `-> NotCharging` and back; `E KICK_FIRED` | E: 85 ms after the fire | [ ] |
| K3 | clear BKBM1, `kick 60000` within 3 s of K2 | `KickReady -> WaitForSpacing`, waits, `-> ArmKick -> WaitForKick`, pause | WaitForSpacing: until 3000 ms after the K2 pulse | [ ] |
| K4 | paused: no ball, Enter | `WaitForKick -> Timeout -> DeArmKick -> KickReady`, `E ARM_EXPIRED` | 5000 ms from the `kick`, less the time paused | [ ] |
| K5 | `kick 60000`; paused: Enter; `kick 60000` again ~2 s later | stays `WaitForKick` (a renew); Timeout 5000 ms after the second | — | [ ] |
| K6 | `kick 60000`; paused: `hv 60`, block BKBM1, Enter | stays `WaitForKick` with assigned=1 (HV under 100 V, no timeout); `-> KickChargeHold` once a top-off brings hv to 100 | — | [ ] |
| K7 | `idle`, then `charge`, `kick 60000`; paused: block BKBM1, Enter | `KickChargeHold` waits with done=1, `-> KickWithPWAssigned` when DONE drops | KickChargeHold: until the fake charge ends (up to 4 s) | [ ] |
| K8 | `kick 60000`; paused: `idle`, Enter | `WaitForKick -> IdleMode`, no `E ARM_EXPIRED` | next pass | [ ] |
| K9 | `kick 60000`; paused: `damp 2 50 4000`, Enter | `WaitForKick -> DeArmDamp -> ...` (the damp runs), no `E ARM_EXPIRED` | next pass | [ ] |

## Run 4: Damp sheet (charged)

| # | Do | Expect | Time | ✓ |
|---|---|---|---|---|
| D1 | `damp 2 50 4000` | `-> DeArmDamp -> DampReady -> WaitForSpacingAndHV -> DampChargeHold`, **pause** | — | [ ] |
| D2 | paused: close Break2, Enter | `DampChargeHold -> InitialKick -> WaitForSettle`, LED on 0.5 s, **pause** | — | [ ] |
| D3 | paused: open Break2, Enter | `WaitForSettle -> StartDampingPWM -> Wait`, no `Break2Stuck`, pause (LED off) | WaitForSettle: ~2500 ms | [ ] |
| D4 | paused in Wait: Enter, leave it | LED blinks at 2 Hz; `Wait -> HVDutyAdjustment -> Wait` repeated, then `Wait -> DampTimeout -> DeArmDamp -> DampReady`, `E DAMP_TIMEOUT a=1` (timeout); LED stops; charge refills | adjustments every ~500 ms; DampTimeout line's ms − StartDampingPWM line's = 4000 | [ ] |
| D5 | D1–D3; paused in Wait: close Break2, Enter | `Wait -> BallCaught -> DeArmDamp -> DampReady`, returned=1, `E BALL_CAUGHT` (a = hold ms) | next pass | [ ] |
| D6 | D1–D3; paused in Wait: tap Break2 (close and open), Enter | `BallCaught` all the same: the latch keeps the bounce | next pass | [ ] |
| D6b | D1–D3; Enter in Wait, then close Break2 while the LED blinks | `BallCaught` the pass you close it (live, no pause) | — | [ ] |
| D7 | D1; paused: leave Break2 **open**, Enter; paused: Enter | `StartDampingPWM -> Break2Stuck -> Wait`, `E BREAK2_FAILURE a=1` (stuck clear); the PWM runs on. Close Break2 in Wait: **no** BallCaught; ends by DampTimeout | — | [ ] |
| D8 | D1, D2; paused: leave Break2 **closed**, Enter | `Break2Stuck`, `E BREAK2_FAILURE a=2` (stuck back); no catch, DampTimeout | — | [ ] |
| D9 | D1; paused: leave Break2 open, Enter; paused: close it, Enter | `Break2Stuck`, `E BREAK2_FAILURE a=3` (both wrong) | — | [ ] |
| D10 | D1–D3, Enter in Wait, then `damp 2 50 4000` ~2 s in (or press Enter to pause first) | `Wait -> RenewDamp -> Wait`; no new Initial Kick | DampTimeout line's ms − RenewDamp's = 4000 | [ ] |
| D11 | D1–D3; paused in Wait: `hv 25`, Enter | `Wait -> DampTimeout`, `E DAMP_TIMEOUT a=2` (HV floor) | next pass | [ ] |
| D12 | D1–D3; paused in Wait: `kick 60000`, Enter | `Wait -> DampDone` (`E DAMP_DONE`, a = hold ms), LED stops, `-> CoilOffWait` (pause) `-> WaitForKick` (armed=1), pause; charge held | CoilOffWait: 1000 ms | [ ] |
| D13 | paused: block BKBM1, Enter | `WaitForKick -> KickChargeHold -> KickWithPWAssigned` (LED 60 ms) `-> DeArmKick -> KickReady`, `E KICK_FIRED` | — | [ ] |
| D14 | D12; paused: no ball, Enter | `WaitForKick -> Timeout`, `E ARM_EXPIRED` | 5000 ms from the `kick`, less the time paused | [ ] |
| D15 | D12; paused: `hv 60`, block BKBM1, Enter | stays `WaitForKick` until hv reaches 100 V, then fires | — | [ ] |
| D16 | In DampReady (after any damp), `kick 60000` | `DampReady -> DeArmKick` (the kick sheet: no damp has started) | next pass | [ ] |
| D17 | `idle`, then `damp 2 50 4000` | `WaitForSpacingAndHV` waits for hv 180 V; then pause in `DampChargeHold`; after Enter it waits with done=1 until DONE drops | — | [ ] |
| D18 | After a BallCaught (D5), hand in BKBM1, `kick 60000` | `DampReady -> DeArmKick -> KickReady -> WaitForSpacing -> ArmKick -> WaitForKick` (pause; Enter) `-> KickChargeHold -> KickWithPWAssigned`: the ball already in the beam is assigned | WaitForSpacing: until 3000 ms after the last PWM pulse | [ ] |
| D19 | D1–D3, then `idle` / `charge` / `bat off` / `hb off` (one per damp) | `-> IdleMode` / `-> ChargeMode` / `-> NotReady` / `-> NotReady` (after 5 s); LED stops each time | — | [ ] |

## Run 5: charge faults (one run each, each ends in Disabled)

| # | Do | Expect | Time | ✓ |
|---|---|---|---|---|
| F1 | `charge`, `fault uvlo` | next cycle: `ChargeToggleWait -> FaultUVLOThermal -> Disabled`, `E FAULT` (UVLO/thermal); mode `-> NotReady` | ChargeToggleWait: 50 ms | [ ] |
| F2 | `charge`, `fault slow` | next cycle: `ChargeStarted -> FaultTooSlow -> Disabled`, `E FAULT` (too slow) | 4500 ms from the CHARGE edge | [ ] |
| F3 | `charge`, `fault overvolt` | next top-off: `-> FaultOvervoltage -> Disabled`, `E FAULT` (overvolt) | 3 readings at 225 V or more | [ ] |
| F4 | `run(True, True)` (safe_chg), `charge` | `ChargeStarted -> ChargedTo50V -> SafeChargeTestDone -> Disabled`, `E SAFE_CHG_DONE` | ChargeStarted: 236 ms; ChargedTo50V: 5000 ms | [ ] |

The fault code doesn't blink here: the kicker owns the CAN LED.

## Run 6: real speed (`run(False)`)

Repeat B1–B3, K1–K4, D1–D5, D7, D8, D10, D11 and D12–D14 with `kick 500` and `damp 30000 12 1000`. The pauses
work the same, so the Break2 steps are done by hand here too. Compare the times with the chart: spacing 500 ms,
arm timeout 2000 ms, settle 4 ms (5 × 800 µs), Coil Off Wait 50 ms, damp timeout 1000 ms. Wait's `after` counts
from its first entry, and the duty adjustment count should be ~40 for each second of Wait. D5 closes Break2 while
paused in Wait, so the 1 s damp needs no hurry; D6b (live) has the 1 s.

## Not walkable by hand (covered by `scenarios.py`)

`FaultNotGranted` (`scenario_charge_not_granted`), the power-stage faults 11–15, an AUTOKICK and the 30 V floor
in the same pass (`scenario_damp_kick_as_it_ends`).
