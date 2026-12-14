# Kick speed calibration without the overhead camera

Goal: every robot's kick speed for every PW, measured automatically by two robots passing to each other, then fed
straight back into the AI. Today one quadratic for all robots turns the AI's speed into a PW
(`kick_speed_to_pulse_width_us`, `PW = 47.96·v² + 85.596·v + 583.45 µs`), fitted once from
`THE-BOTS-LOCAL/TDP Stuff/test kick speed robocup.xlsx`.

Status: **the loop is simulated, and the fit works on a simulated pair** (`python test_kick_calibration.py`: 13
checks, 0 failed). The AI side isn't built: Rustware hasn't been adapted for the new chicker yet. What it needs is
listed below.

## How it works

The AI places two robots facing each other `d` apart and passes the ball back and forth through a schedule of PWs and
distances. Every pass is logged:

| Logged | From |
|---|---|
| PW really fired, HV at the fire | the kicker's `EV_KICK_FIRED` (`a`, `b`) |
| t_kick | the kicker's Pi clock, when `EV_KICK_FIRED` arrives on CAN |
| t_arrive | the receiver's Pi clock, when its STATUS beam flag goes 0 → 1 |
| both poses | vision, averaged while the robots stand still |

**The receiver does not damp.** Its plunger stays back, so its beam times the arrival. The ball bounces off, the
receiver fetches it and kicks the next pass back. A damp would block the beam (DMP-5), and nothing else times the
arrival during a hold today. Once the HV hit detector works (`to-test/damp-impact-capture`), damp receives can be
added: the log has a `receive_mode` column, and the fit then fits the damp's fixed delay against the beam receives.

**The fit** (`kick_calibration_fit.py`) uses every pass at once and finds:

* each robot's launch speed against PW (and against HV, when the log covers 30 V or more of HV)
* the ball's slow-down, **in the AI's own model** (Rustware `world/src/ball.rs`: sliding, then rolling, switch ratio
  0.685 kept from `crates/perception/config/common.toml`)
* each Pi's clock offset and the event latencies, so the Pi clocks don't have to be perfect. Using several distances
  is what separates the ball's slow-down, the kick and the timing.

It prints the results in Rustware's terms:

```
crates/perception/config/common.toml (was -2.646, -0.3022):
  sliding_acceleration = -2.483
  rolling_acceleration = -0.3348
== B
  kick_speed_to_pulse_width_us, PW = a*v^2 + b*v + c (was 47.96, 85.596, 583.45):
    44.68 * speed.powf(2.0) + 169.096 * speed + 543.48
    good from 1.2 to 6.5 m/s, within 39 us of the measured curve
  PW: today's quadratic expects -> measured launch speed (full bank):
     1600 us: 3.80 m/s -> 3.26 m/s
```

(That output is from the simulated pair: its robot B kicks 10 % weaker, which a single quadratic for every robot
can't fix.) It also prints the PW table and, when HV varied, the HV gains for `to-test/kick-hv-compensation`.

**Why a PW sweep, not speeds:** the curve needs every PW. Asking for speeds through a wrong map can leave whole
stretches of PW never fired.

## What Rustware needs (not built)

Paths are from Rustware `master`, 2026-11-02 (`THE-BOTS/Rustware`).

1. **Robot Pi reads the chicker** (`crates/robot/main/src/lib.rs`). Today it only writes 0x2AA. It needs to read
   `EV_KICK_FIRED` (0x2A9) and STATUS (0x2A8, beam flag) from `can0`, timestamp each one with the Pi's clock on
   arrival, and send them up in `RobotStatus` (`crates/robot_protocol/src/messages.rs`). `breakbeam_triggered` is
   already there, but it carries no time.
2. **Common clock.** The robots already estimate their offset against vision (`vision_time_offset` in
   `RobotStatus`). Use it to put both robots' timestamps on vision time. The fit removes whatever is left.
3. **A PW per robot.** `kick_speed_to_pulse_width_us` is one hard-coded quadratic. Move the three numbers into each
   robot's config, so the fit's output for each robot can go straight in.
4. **The loop itself:** a "Kick calibration" widget in the GUI next to the existing ball model solver
   (`crates/gui/src/widget/ball_model.rs`), built from the actions field testing already uses (Move, Kick). It runs
   `pass_loop.py`'s schedule and writes its CSV. `pass_loop.py` is the reference: the same steps, the same columns.
   The AI kicks by speed, so the widget sends the speed today's quadratic maps to the sweep's PW. The Pi rounds it
   back to that PW.
5. Separate from calibration: moving the Pi from the old 0x2AA frame to the v2 frames (0x2A0–0x2A4) and the v2
   chicker's renew. Today the Pi sends Kick and AutoKick at most every 1.5 s (`apply_kicker_command`), both as
   AUTOKICK; the older code's comment says the throttle was for the old firmware's spam kicks. The calibration
   loop's passes are seconds apart, so the throttle doesn't get in its way.

## Running it

On the PC now, with no robots:

```
python test_kick_calibration.py                              # simulated pair, the fit must find the truth
python pass_loop.py --fake passes.csv                        # the simulated pair's log
python kick_calibration_fit.py passes.csv                    # the report
```

On the field, once 1–4 exist: the widget writes `passes.csv`, then `python kick_calibration_fit.py passes.csv`. The
schedule (`pass_loop.py`): 7 PWs × 4 distances (0.75–3 m) × 3 repeats = 84 passes. Short PWs over long distances
stop short and are logged as misses.

**Measure first** (`kick_calibration_fit.py`, marked `[MEASURE]`): `BALL_START_OFFSET_M` (robot centre to the ball
resting in the kicker) and `BALL_ARRIVE_OFFSET_M` (robot centre to the ball when it breaks the beam). A constant
error in these moves every distance by the same amount.

**Safety:** full-power kicks at a robot. Backstops behind both robots, and nobody in the line.

## Files

| File | Runs on | What it does |
|---|---|---|
| `pass_loop.py` | PC | the loop (`RealAI`: what the AI must provide, `FakeAI`: a simulated pair from the spreadsheet's curve) |
| `kick_calibration_fit.py` | PC | the fit and the report (numpy, scipy) |
| `test_kick_calibration.py` | PC | simulated pair → fit → checks against the truth |

## The chicker alone: timing the ball out of its own beam (later)

Without a second robot, the chicker can time its own kick: the ball sits in the beam, and after the pulse starts it
has to move about 20 mm before the beam clears (3–7 ms). A hard pin IRQ that only stores `ticks_us()` gives that to
the µs on every kick, matches included. It's a strength reading, not m/s: calibrate it once against the passes above,
and then every kick reports its own speed estimate. It goes in `EV_KICK_FIRED` `c` (0 today), which is a chart change.

**First, the plunger may block the beam** (DMP-5). Record every beam edge (µs) for 50 ms after kicks at 3 PWs:

| Pattern after the pulse | Means |
|---|---|
| one clear edge, earlier for longer PWs | the ball clears it: this works |
| clear, broken again, clear | the ball clears, then the plunger passes: use the first edge |
| never clears until the plunger retracts | the plunger blocks it: needs a second beam a few cm out (hardware) |

Also possible, not first: the bank voltage drop per kick (energy out is known, but only a few % reaches the ball), and
the plunger's speed from the HV during the pulse (needs the DMA recording from `to-test/damp-impact-capture`).
