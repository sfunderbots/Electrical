# Kick speed table per bottom half, from five robots passing in a pentagram

Goal: every bottom half gets its own kick calibration, measured by five robots passing to each other; the sixth
gets their average. The Pi uses it in place of today's quadratic. Two runs: **damp passes** (ball at rest) give the
speed → PW table, **one-touch passes** (ball moving) give the rebound on top of it.

Status: **design, nothing built.** It changes the pass loop in `README.md`: five robots in a pentagram, a damp run
and a one-touch run, instead of fetched passes between two robots.

## Order

1. Run 1, damp passes (0.75 s and 1.25 s flights): the speed → PW table per bottom half.
2. Run 2, one-touch passes (0.75 s and 1.25 s flights): `k` per bottom half.
3. The ball model, from two robots passing slowly (`BALL-MODEL.md`). It fits its own launch speeds, so it can also
   run before runs 1 and 2. Then runs 1 and 2 are refitted on their saved logs with the model fixed. No new driving.
4. The check run: a slower, wider pentagram. Nothing is fitted; the tables and the model predict every pass, and the
   fit prints how far off they are.

## Where the calibration lives

* The **AI computer** runs the test and the fit, and saves one calibration file per bottom half, named by the
  number on its chassis (`body_3`).
* Each Pi's config holds the number of the bottom half it sits on. On boot it loads that file and turns the AI's
  speed into a PW with it, as it does today with the quadratic (`kick_speed_to_pulse_width_us`,
  `PW = 47.96·v² + 85.596·v + 583.45 µs`, one curve for every robot).
* The **chicker doesn't change**: KICK still carries a PW.

Moving a Pi to another bottom half: change its number.

## One-touch passes: the rebound

A moving ball comes off the plunger faster than a resting one at the same PW: part of its incoming speed bounces
back.

    launch speed = (kick from rest at this PW) + k × incoming speed × cos(turn)

* `k` is measured per bottom half, not worked out: where in its stroke the plunger meets the ball changes the
  collision.
* cos(turn): only the part of the incoming speed along the new direction comes back.
* One-touches repeat: the same PW and incoming speed give about the same launch. Last year's one-touch test
  (the same kick speed commanded every pass) showed that; run 2's leftover errors check it.

Today's quadratic came from kicks of a resting ball (`test kick speed robocup.xlsx`), so one-touch passes with it
come out too fast. If kicks of a stopped ball are too fast as well, something else is off too (another robot's or
chicker's data, the HV, the old firmware's PW).

## The ball's slow-down

The flight time over a pass gives the ball's average speed, not its launch speed. So the launch speed comes from
fitting every vision frame of the pass's track (`BALL-CALIBRATION-FIT-PLAN.md`, TIGERs' method), with the AI's own
ball model (Matt's, Rustware `world/src/ball.rs`): sliding, then rolling once the ball is down to 0.685 of its launch
speed. The same fit refits the sliding and rolling slow-downs and the 0.685 (today −2.646 and −0.3022 m/s²,
`crates/perception/config/common.toml`), starting from Matt's numbers. Pentagram passes mostly slide, so they pin the
sliding best. The new numbers are a first pass: `BALL-MODEL.md` sets the final numbers (step 3 of the order). The
flight time stays as the check ("Timing a pass").

## The test

Five robots pass in a pentagram (below), in two runs: damp passes, then one-touch passes. In each run, R changes every few laps,
from 0.35 m to 3.0 m; at each R, each sender kicks the two speeds that cover the pass (1.90R) in about 0.75 s and
about 1.25 s, PW from today's curve, speeds over 6 m/s skipped. The Pi timestamps every `EV_KICK_FIRED` when it
arrives: `a` = PW fired, `b` = HV before, `c` = HV after. A pass that stops short or misses is logged as a miss; we
place the ball in front of the robot it was meant for, which kicks it on from rest, and the loop carries on.

### Flight times: about 0.75 s and 1.25 s

* About the same time in the air for every pass keeps the one-frame timing error the same share (2 % or less) for
  every kick: slow kicks go close, fast kicks far.
* Two times, not one: each speed is kicked over two distances. The track fit doesn't need it, but the flight-time
  check does: it is what separates the slow-down from the kick strength there and checks the timing. With one
  time, a timing error looks like every kick being a bit weaker.
* Top speed 6 m/s: the limit is 6.5 m/s, and 6 is a high target we can easily hit.
* Pass length for each (Matt's model, today's numbers):

| Kick speed | 1 | 2 | 3 | 4 | 5 | 6 m/s |
|---|---|---|---|---|---|---|
| ~0.75 s | 0.47 | 1.06 | 1.69 | 2.34 | 3.03 | 3.76 m |
| ~1.25 s | 0.68 | 1.63 | 2.62 | 3.63 | 4.69 | 5.77 m |

* At 6 m/s the 1.25 s pass is 5.8 m: the pentagram is then about 5.8 × 5.5 m, at the edge of the 9 × 6 m field's
  lines.
* The pentagram can't go below a 0.67 m pass, so the slowest kicks fly a little longer than 0.75 s. Fine: a longer
  flight makes the frame error smaller.
* 1.5 s isn't used: a 6 m/s kick would need a 6.75 m pass, wider than the field.

### Run 1: damp passes → the speed → PW table

* The receiver damps: the held-out plunger catches the ball and stops it.
* The AI sees the ball in the robot and sends the AUTOKICK. The damp page then stops the hold, waits for the coil,
  arms, and the robot drives the ball into the beam: a kick from rest.
* **The robot's own speed** when it drives the ball into the beam adds to the launch: keep that drive slow, and log the
  robot's speed from vision so the fit can take it out.
* The charger tops up while the kick waits, so the kick fires at whatever HV it reached (logged in `b`). A spread of
  30 V or more also gives the HV gains for `to-test/kick-hv-compensation`.
* The robot holds the ball and turns 36° with it to face the next robot.

### Run 2: one-touch passes → k

* Every receiver stands facing the next robot with AUTOKICK armed, PW from today's curve as in run 1. **The
  receiver doesn't damp**: the ball breaks the beam and is kicked straight on, turned 36°.
* Launches come out faster than run 1's at the same PW, so the flights run a little under 0.75 s and 1.25 s.
* Incoming speed: the incoming pass's fitted track at the arrival; the slope of the arrival line (the ball's last
  5 frames, "Timing a pass") is the check.
* One-touch kicks get their own kick offset, averaged apart from run 1's: a moving ball may start differently.
* The receiver's `EV_KICK_FIRED` marks the ball breaking the beam: a cross-check on the arrival from vision.
* The fit holds run 1's table fixed and fits only `k`.
* **Check:** fit run 2 alone, with the from-rest part free. Its from-rest curve should land on run 1's table. If
  not, the leftover errors show how the collision really behaves.
* Fast incoming balls (3 m/s and up) may miss the beam. They're scheduled anyway; the fit prints the miss rate per
  incoming speed, for the AI.
* Every turn here is 36°. If `k` comes out large, a facing pair (0°) and a triangle of three (60°) check cos(turn)
  before it's trusted at other turns.

### The check run: tables and model together

Step 4 of the order, after the ball model and the refit of runs 1 and 2.

* The same pentagram, slower and wider: R from 1.0 to 3.0 m (1.9 to 5.7 m passes), each kick's speed set so the ball
  arrives at about 0.5 m/s and rolls most of the way (1.6 to 2.6 m/s by Matt's model, unproven).
* Damp receives only: a slow ball barely rebounds, so one-touches would check little; run 2's leftover errors
  already check `k`.
* PW from each bottom half's table, as the Pi will use it in games.
* Nothing is fitted. For every pass the table and the model predict the flight time; the fit prints measured minus
  predicted, by distance and by speed.
* An error the same at every distance is the kick; one that grows with distance is the model.

### Timing a pass

The launch speed comes from the track fit (`BALL-CALIBRATION-FIT-PLAN.md`). Everything below is its starting guess
and the check printed beside it; the check run still measures flight times this way.

Every time is put on vision's clock. Vision frames carry the camera's capture time (SSL-Vision `t_capture`), not
the time the AI received them. Each Pi's stamps go onto vision's clock with its `vision_time_offset`.

**The fire time.** The chicker sends `EV_KICK_FIRED` PW/1000 + 25 ms after the fire, once it has read the HV after
the kick (`KICK_HV_SETTLE_MS`). That wait is a firmware constant, so it is taken off exactly:

    fire time = the Pi's stamp − (PW/1000 + 25 ms)

Nothing is taken off for the mechanics: how long the ball takes to start moving after the fire isn't known, so it
is measured, below.

**The kick offset, measured from every kick.** Vision and the chicker both see each kick:

1. The ball's start point: the sender's pose at the fire time + `BALL_START_OFFSET_M` along its heading.
2. The ball's track after the kick: the first 5 frames once vision sees it clear of the robot.
3. A straight line through distance-from-the-start-point against capture time. Where it crosses zero is when
   vision says the ball started moving (`t_start`).
4. Kick offset = `t_start` − fire time.

With the track fit, the offset is the fitted launch time − fire time; the line above is its starting guess and
the check.

The offset holds the plunger getting the ball moving, what the clock sync leaves over, and the CAN and Pi delay.
The ball's speed drops out: the line is run back to the start point, so it doesn't matter how far out the ball first
shows. It is averaged over every kick of the session; if it changes with PW, it is kept per PW band, as a small
table.

**Each pass:**

* Departure = fire time + the kick offset.
* Arrival: the receiver's front point (its pose + `BALL_ARRIVE_OFFSET_M`) and the ball's last 5 frames before it
  gets there. The same straight line, run forward to that point.
* Flight time = arrival − departure.

Both ends are measured the same way (a line through the track, run to a known point), so any error in vision's
timing is in both and cancels. The beam can't time the arrival: the held-out plunger blocks it during the hold
(DMP-5).

**Checks the fit prints:** the kick offset's spread over the session, how it changes with PW, and the fit's own
timing bias, which should come out near zero.

**Later: the ball leaving the beam.** A pin interrupt on the beam stores the time the ball clears it after the fire
(`README.md`, "The chicker alone"). The departure then comes from the chicker to the µs, and the kick offset only
holds the clock and vision. First, record every beam edge for 50 ms after kicks at three PWs: the plunger may block
the beam (DMP-5). Sending it needs its own field (`EV_KICK_FIRED` c is the HV after): a chart change.

### How the Pi uses the results

    ball at rest:   PW = table(speed)
    one-touch:      PW = table(speed − k × incoming speed × cos(turn))

The AI sends the incoming speed and the turn with a one-touch kick, from its ball track and the robot's aim.

The table:

* Points of (speed, PW) at a full bank (210 V, `HV_REF_V` in the fit), from 1.0 to 6.0 m/s ("PW for each launch
  speed").
* Between points: a straight line. Below the first speed: the first PW. Above the last: the last PW, so it never asks
  for more than the test measured.
* Before a bottom half is calibrated: today's curve, and k = 0.
* A kick from a lower bank is the chicker's job: `to-test/kick-hv-compensation` (PW × gain(HV), when switched on).

## The layout: five robots in a pentagram

Robots 0–4 evenly round a circle of radius R, each passing to the one two places round: 0 → 2 → 4 → 1 → 3 → 0.

```
            0
     4             1           every pass 1.90R, every turn 36°

        3       2
```

* The **turn** at a robot is the angle between where its ball comes from and where it sends it (0° = straight
  back). In run 1 the receiver catches facing the sender, then turns 36° with the held ball to face the next robot;
  in run 2 it stands facing the next robot and kicks the ball straight on.
* One ball, all five robots in one chain; it goes round for as long as no pass misses.
* Every pass in a lap is the same length, so R sets it: from 0.35 m (0.67 m passes; any closer and neighbours,
  1.18R apart, get too tight) to 3.0 m (5.7 m passes).
* Each robot kicks once every five passes, so its bank has the whole lap to recharge. Except in a damp pass: the
  damp starts at 180 V or more (DAMP_MIN_HV) and can draw the bank down to 30 V (DAMP_MIN_HOLD_HV); the kick after
  it fires once HV is back to 100 V (KICK_MIN_HV), not full. Damp-pass kicks land anywhere from 100 V to about
  210 V (logged in b).
* Possible, not decided: a test setting that waits after a damp before the robot lines up its kick, either a fixed
  wait (about 1 s; how long a top-up takes is unproven) or until the bank is full. Every kick then fires near 210 V,
  but the HV spread for `to-test/kick-hv-compensation` is lost, so the setting is off when that spread is wanted.
  Off by default: with no dribbler, a kick from rest in a game nearly always follows a damp, so the 100–210 V kick
  after a damp is what games see.
* The sixth bottom half isn't run: it gets the average of the five tables and k. The robots are near enough the
  same, and a second session would double the test time.

Other layouts, not used:

| Layout | Why not |
|---|---|
| Six robots in a star (0 → 3 → 1 → 4 → 2 → 5 → 0) | Made for one-touch (30° and 60° turns); 60° is a lot to turn with a held ball |
| A ring of five (each to its neighbour) | 108° turns with a held ball, which can roll off |
| Two lines of three, zig-zag | The ends pass straight back, so it runs back and forth instead of round |
| Three facing pairs, straight back and forth | Three balls on the field at once; the AI's ball tracking expects one |
| Two triangles (each robot passes two places round) | 60° at every robot, and two separate chains |

## What changes where

**Chicker:** nothing. The HV gain is the separate `to-test/kick-hv-compensation`.

**PC / AI computer (this folder):**

1. `pass_loop.py`: the five-robot pentagram, runs 1 and 2 (`receive_mode` damp / one-touch) and the check run, R steps from 0.35 to 3.0 m with two speeds per R
   (about 0.75 s and 1.25 s flights, top 6 m/s), after a miss, waits for the ball to be placed in front of the robot it was meant for.
2. `kick_calibration_fit.py`: any number of robots. The track fit per kick and pooled
   (`BALL-CALIBRATION-FIT-PLAN.md`), beside today's endpoint fit. Timing as in "Timing a pass" (fire time, kick offset,
   departures and arrivals from the ball's track) as its starting guess and check, the robot's own speed at the kick, the slow-down refit, the
   table's points from 1.0 to 6.0 m/s. Run 2: incoming speed from the arrival line, its own kick offset, `k` with
   run 1's table fixed (incoming speed from the incoming pass's fitted track), and the check with the from-rest
   part free. Each bottom half's table and `k` written as a
   file named by its number, and the average of the five as the sixth's file. The check run: predicted against
   measured flight times, no fit.

**Rustware, in place of `README.md`'s list 1–4:**

3. Robot Pi reads `EV_KICK_FIRED` (0x2A9) from `can0` and timestamps it on arrival (README item 1, without the beam
   flag).
4. Common clock: as README item 2.
5. The AI logs every vision frame during the test (ball and robot positions, `t_capture`) to a track file beside
   the pass log.
6. Each Pi's config holds its bottom half's number; on boot it loads that number's table and `k`, and turns speed
   into PW with them, a one-touch with the rebound taken off first (replaces item 3). The kick message carries the
   incoming speed and turn for a one-touch. No file for that number: today's curve and k = 0
   (`kick_speed_to_pulse_width_us`).
7. After a calibration, the AI computer copies every bottom half's file to every Pi, so a Pi moved to another
   bottom half only needs its number changed.
8. The calibration widget runs every run, `BALL-MODEL.md`'s included (replaces item 4).
9. `BALL-MODEL.md`'s numbers go into `crates/perception/config/common.toml`.
