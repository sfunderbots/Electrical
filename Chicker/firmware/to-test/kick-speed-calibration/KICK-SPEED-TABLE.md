# Kick speed table per robot, from six robots passing in a star

Goal: every robot gets its own kick calibration, measured by all six robots passing to each other. The Pi uses it
in place of today's quadratic. Two runs of the same test: **damp passes** (ball at rest) give the speed → PW table,
**one-touch passes** (ball moving) give the rebound on top of it.

Status: **design, nothing built.** It changes the pass loop in `README.md`: six robots in a star, two runs, instead
of fetched passes between two robots.

## Where the calibration lives

* The **AI computer** runs the test and the fit, and sends each robot its result.
* The **Pi** stores it in its config and turns the AI's speed into a PW with it, as it does today with the
  quadratic (`kick_speed_to_pulse_width_us`, `PW = 47.96·v² + 85.596·v + 583.45 µs`, one curve for every robot).
* The **chicker doesn't change**: KICK still carries a PW.

The coil and plunger stay with the robot, but the chicker board moves between robots, so the calibration belongs to
the robot's Pi.

## Ball at rest vs one-touch: two calibrations

A moving ball comes off the plunger faster than a resting one at the same PW: part of its incoming speed bounces back.
Treating the plunger and ball as a simple collision:

```
launch speed = (kick from rest at this PW) + k × incoming speed × cos(turn)

k = (e·M − m) / (M + m)       e = bounciness of the ball on the plunger, M = plunger mass, m = ball (46 g)
```

* `k` is usually positive. Example: a 100 g plunger and e = 0.75 give k ≈ 0.2, so a ball arriving at 4 m/s leaves
  ~0.8 m/s faster.
* cos(turn): only the part of the incoming speed along the new direction comes back (the turn, see the layout).
* The real collision isn't that simple: a moving ball meets the plunger at another point of its stroke, so at
  another plunger speed. `k` is measured, not worked out.

So a table measured one way is wrong for the other:

| Measured with | Used for | Result |
|---|---|---|
| ball at rest | one-touch | **too fast** |
| one-touch | ball at rest | too slow |

Today's quadratic came from kicks of a resting ball (`test kick speed robocup.xlsx`), so one-touch passes with it come
out too fast. If kicks of a stopped ball are too fast as well, something else is off too (another robot's or
chicker's data, the HV, the old firmware's PW).

A one-touch run alone can't give the from-rest table reliably. Its incoming speeds are varied (each sender's PW and
pass length), but they run from ~1 to 6 m/s, so the value at 0 m/s is an extrapolation that rests on the straight-line
`k` model. That is why run 1 measures the ball at rest directly.

## The test: two runs

Both runs use the same star layout (below) and schedule: the sender's PWs and the circle radius vary, so the pass
lengths and incoming speeds vary too. In both, the Pi timestamps every `EV_KICK_FIRED` when it arrives: `a` = PW
fired, `b` = HV before, `c` = HV after. A pass that stops short or misses is logged as a miss; the AI fetches the
ball and starts again from rest. Short PWs only go with short distances in the schedule.

### Run 1: damp passes (ball at rest) → the speed → PW table

* The receiver damps: the held-out plunger catches the ball and stops it.
* The AI sees the ball in the robot and sends the AUTOKICK. The damp page then stops the hold, waits for the coil,
  arms, and the robot drives the ball into the beam: a kick from rest.
* **Arrival time = the first vision frame in which the AI sees the ball in the robot − a fitted delay**
  (`damp_delay` in the fit). The delay is the vision latency and the frame the ball needs to be seen inside; it is
  about the same every pass. The beam can't be used: the held-out plunger blocks it during the hold (DMP-5).
* Log the **frame time**, not the time the command is sent: it is on the AI's clock already and leaves out the AI
  loop's jitter. What is left (about one frame, 16 ms) is random and averages out over the passes. Interpolating the
  ball's track to the robot's front does better than one frame.
* The delay and the ball's speed separate because the pass lengths differ: a fixed delay moves every pass by the same
  time, the flight time grows with distance. The star gives three lengths every lap.
* **The robot's own speed** when it drives the ball into the beam adds to the launch: keep that drive slow, and log the
  robot's speed from vision so the fit can take it out.
* The charger tops up while the kick waits, so the kick fires at whatever HV it reached (logged in `b`). A spread of
  30 V or more also gives the HV gains for `to-test/kick-hv-compensation`.
* The robot holds the ball and turns with it, so the turn doesn't matter in this run.

### Run 2: one-touch passes (ball moving) → k

* Every receiver stands aimed at the next robot with AUTOKICK armed. The ball breaks the beam and is kicked straight
  on. **The receiver doesn't damp.**
* One `EV_KICK_FIRED` is both the end of one pass and the start of the next.
  **Arrival time = the receiver's EV_KICK_FIRED time − the beam-to-fire delay** (fitted, as the timing bias the fit
  already has).
* The fit takes run 1's table as known and only fits `k`. Fit it per turn (30° and 60°): if the two differ beyond
  cos(turn), the turn changes the collision too.
* **Check:** fit run 2 alone, with the from-rest part free. Its from-rest curve should land on run 1's table. If it
  does, the rebound model holds; if not, the residuals show how the collision really behaves.

### How the Pi uses the results

```
ball at rest (dribbled, damped):   PW = table(speed)
one-touch:                         PW = table(speed − k × incoming speed × cos(turn))
```

The incoming speed and the turn come from the AI's ball track and the robot's aim.

The table:

* Points of (speed, PW) at a full bank (210 V, `HV_REF_V` in the fit). The fit already prints them for 1.0–6.5 m/s
  ("PW for each launch speed").
* Between points: a straight line. Below the first speed: the first PW. Above the last: the last PW, so it never asks
  for more than the test measured.
* Before a robot is calibrated: today's quadratic, and k = 0.
* A kick from a lower bank is the chicker's job: `to-test/kick-hv-compensation` (PW × gain(HV), when switched on).

## The layout: a star, robots in a circle passing across

The kicker and the beam are at the front of the robot. For a one-touch, the robot has to face the incoming ball
**and** the next robot at once, so the ball can only be turned a little: about 20–45°. Beyond that, the ball's own
speed carries it off sideways. The **turn** at a robot is the angle between where its ball comes from and where it
sends it (0° = straight back).

A plain ring (each robot passes to its neighbour) doesn't work for one-touch: in a hexagon the turn is 120°. Facing the
next robot, the ball hits the robot's side and misses the beam; facing the ball, it kicks it back to the sender.
Turning the robot can't fix it.

Passing **across** the circle fixes it: the turn is half the arc between the sender and the receiver.

**Six robots (recommended): 0 → 3 → 1 → 4 → 2 → 5 → 0**, robots 0–5 evenly round a circle of radius R.

```
               0
         5           1
                                   0 → 3   across          2R      turn at 3: 30°
                                   3 → 1   two round       1.73R   turn at 1: 30°
         4           2             1 → 4   across          2R      turn at 4: 30°
               3                   4 → 2   two round       1.73R   turn at 2: 30°
                                   2 → 5   across          2R      turn at 5: 60°
                                   5 → 0   neighbour       R       turn at 0: 60°
```

* One ball, all six robots in one chain; it goes round for as long as no pass misses.
* Four robots turn the ball 30°, two turn it 60°. Six robots can't all have the same small turn: that needs an odd
  number of robots.
* Three pass lengths in every lap (R, 1.73R, 2R), so one run already covers several distances. Change `R` between
  runs for more (passes from 0.75 to 3 m, as now: R = 0.75 m to 1.5 m).
* Each robot kicks once every six passes, so its bank has the whole lap to recharge.
* **Check first:** a few 60° one-touches between three robots. If our robots can't hit the next robot reliably at
  60°, use the pentagram for run 2.
* Run 1 doesn't need the star (the robot turns with the ball), but uses it so both runs are set up the same.

**Five robots (if 60° is too much): a pentagram**, each robot passes to the one two places round: 0 → 2 → 4 → 1 → 3
→ 0. Every turn is 36°, every pass is 1.90R. The sixth robot swaps in between runs. Seven robots would give 26°.

Other layouts, not used:

| Layout | Why not |
|---|---|
| Two lines of three, zig-zag | One-touch with 9–23° turns, but the ends pass straight back, so it runs back and forth instead of round |
| Three facing pairs, straight back and forth | No turn, but three balls on the field at once; the AI's ball tracking expects one |
| Two triangles (each robot passes two places round) | 60° at every robot, and two separate chains |

## What changes where

**Chicker:** nothing. The HV gain is the separate `to-test/kick-hv-compensation`.

**PC / AI computer (this folder):**

1. `pass_loop.py`: the star (six robots, or the five-robot pentagram), both runs (`receive_mode` damp / one-touch),
   the schedule per robot, the circle radius per run, misses restart from rest.
2. `kick_calibration_fit.py`: any number of robots. Run 1: arrival from the "ball in robot" frame − `damp_delay`,
   the robot's own speed at the kick, the table. Run 2: arrival from the receiver's EV_KICK_FIRED, `k` per turn with
   run 1's table fixed, and the check with the from-rest part free. Each robot's table and `k` written as a file for
   its Pi.

**Rustware, in place of `README.md`'s list 1–4:**

3. Robot Pi reads `EV_KICK_FIRED` (0x2A9) from `can0` and timestamps it on arrival (README item 1, without the beam
   flag).
4. Common clock: as README item 2.
5. The AI logs the vision frame time when it first sees the ball in a damping robot, and the robot's speed at each
   kick.
6. Each robot's config holds its table and `k` in place of the quadratic; the Pi turns speed into PW with them, a
   one-touch with the incoming speed and turn taken off first (replaces item 3).
7. The AI computer sends each robot its table and `k` after a calibration (a new message to the Pi).
8. The calibration widget runs both runs (replaces item 4).
