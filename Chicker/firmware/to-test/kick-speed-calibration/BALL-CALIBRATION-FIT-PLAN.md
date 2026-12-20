# Fitting the whole track of every kick (the TIGERs 2026 method)

Goal: every kick's launch speed and the field's slow-down from one fit, using every vision frame of the pass, as
TIGERs do (ETDP 2026, section 2.3; `soccer_smallsize__2026__TIGERs_Mannheim__0.pdf` in this folder). It merges into
the plans in this folder; it doesn't replace them.

Status: **design, nothing built.** First drafted by GitHub Copilot on 2026-12-19 from the paper; checked against the
paper and Andre's answers on Discord (TIGERs, 2026-12-19), and merged into this folder's plans on 2026-12-20 ("What
changed where"). The fitter itself isn't written.

## What TIGERs do

* **The model** (2.1) is Matt's: sliding at `a_slide`, then rolling at `a_roll` once the ball is down to
  `k_switch` × its launch speed (Rustware: −2.646, −0.3022 m/s², 0.685).
* **Collecting** (2.3): two robots pass on an empty field, from varied places at varied speeds. Flat kicks go
  diagonally over the whole field, for the longest travel. The speeds are varied on purpose: the same kicks
  calibrate the robots' kick strength.
* **Recording:** every ball position with its SSL-Vision timestamp, from the kick until the ball stops, crosses a
  field line or touches a robot.
* **Fitting each kick:** a derivative-free global solver (CMA-ES) finds the kick location, the kick velocity and the
  model's numbers that best match every recorded point (least mean squared error). It starts from the play's kick
  location and the commanded speed. Andre (Discord, 2026-12-19) describes it slightly differently: the raw ball
  positions are differentiated into 1D speed samples, and the solver fits the two-phase model to those, giving the
  launch speed, both slow-downs and `k_switch`.
* **Selecting:** partly by hand. Short kicks and tracks with vision gaps are dropped; an automatic step drops every
  kick with any number outside 2 standard deviations of all kicks, and is run again until it stops dropping.
* **The result:** the average of the kicks left.
* **In matches** (2.4): every kick is fitted the same way, and the median of at least 31 kicks is kept. Less reliable:
  the ball rarely rolls to a stop, vision loses it behind robots, and dribbler spin changes `k_switch`.

Two more points from the paper:

* `k_switch` should be 1/(1 + β), between 0.60 (hollow sphere) and 0.71 (solid); others measured 0.58–0.60.
  Rustware's 0.685 is near the top of that range, so it is fitted, not kept fixed.
* Once calibrated, SSL-Vision can publish `a_slide` and `a_roll` (`SSL_GeometryModels`, `straight_two_phase`). Where
  the field's vision publishes them (competitions), they are a check on ours.
* **Not the autoref** (Andre): its `vel` comes from the same model with the slow-downs fixed at vision's broadcast
  numbers, so it can't calibrate them (`AUTOREF-KICK-SPEED-NOTES.md`, decided not used).

## What it changes: the launch speed comes from the track

`BALL-MODEL.md` already fits the slow-down to every frame of every pass, but takes each launch speed from the kick
tables. `KICK-SPEED-TABLE.md` gets the launch speed from the flight time, worked back through the model. The track
fit gets both from the same frames:

| | Now ("Timing a pass") | Track fit |
|---|---|---|
| Launch speed | flight time over the pass, worked back through the model | fitted to every frame of the track |
| Frames used | the first 5 and the last 5 | every frame until the ball stops or is touched |
| Needs the Pi's clock and the kick offset | yes | no: the launch time is fitted from vision; the Pi's stamp only pairs the kick with its PW and HV |
| Slow-down | fixed while fitting the kicks, refitted later | fitted with every kick |

* **Runs 1 and 2:** the track fit gives each kick's launch speed; the speed → PW table and `k` are fitted to those.
  "Timing a pass" stays as the starting guess and as a check printed beside it.
* **The kick offset** comes out better: fitted launch time − fire time, for every kick.
* **The schedule stays** (pentagram, R steps, about 0.75 s and 1.25 s flights). The two flight times are no longer
  needed to tell the kick from the slow-down, but the check run still uses them.
* **Rolling:** pentagram passes are short and mostly slide, so on their own they pin `a_slide`, not `a_roll` or
  `k_switch`. Those come from `BALL-MODEL.md`'s slow, long passes, plus TIGERs' long diagonal kicks. A kick that
  never reaches rolling isn't used for `a_roll` or `k_switch`.
* **The order loosens:** the ball model test no longer needs the kick tables first, since it fits each launch speed
  itself. The last step stays: runs 1 and 2 are refitted with the final model numbers fixed, so the tables and the
  model match.

## The fit

**Per kick.** Unknowns: launch point, launch time, launch velocity (2D), `a_slide`, `a_roll`, `k_switch`.

* Starting guess: the sender's pose + `BALL_START_OFFSET_M` along its heading; fire time + the kick offset; today's
  curve's speed for the PW fired; Matt's numbers for the model.
* Error: the distance between the model and every frame, each at its own `t_capture`, from the launch until the ball
  stops, crosses a field line or comes within reach of a robot. Positions, not speeds: differentiating the
  positions first (Andre's description of TIGERs) adds noise. The speed-sample fit runs on the simulator as a
  comparison. A robust loss, so one bad frame can't drag the fit.
* Two weighted terms from the robots, neither exact: the launch point is pulled towards the sender's pose +
  `BALL_START_OFFSET_M`, and the launch time towards the chicker's fire time + the kick offset. The fire time is
  what vision doesn't have: it pins the start of the track, which helps most on short tracks.
* Solver: `scipy.optimize.least_squares` with a robust loss, from the starting guess (the fit already uses scipy).
  The guess is close, so a global search like CMA-ES shouldn't be needed; the simulator test decides (unproven).

**Pooled, per segment.** Each kick keeps its own launch point, time and velocity; `a_slide`, `a_roll` and
`k_switch` are shared by every kick in the segment. Printed next to the per-kick average (TIGERs' result); the two
should agree.

**One-touches:** fitted with the model fixed. A ball one-touched off the plunger may leave spinning, which moves
`k_switch` (2.4). Kicks from rest have little spin (no dribbler), so only they fit the model.

## Dropping bad kicks

Automatic, every drop logged with its reason; nothing is deleted from the logs.

* Too few frames, or too little travel.
* A gap in vision's track.
* The ball comes within reach of a third robot (a touch).
* The solver didn't converge.
* A number outside its physical bounds.
* Leftover error too big.
* Then TIGERs' step: any kick with a number outside 2 standard deviations, repeated. Checked on the simulator before
  it is trusted.

## When a session counts

* Enough kept kicks reach rolling.
* The per-kick average and the pooled fit agree.
* `k_switch` is pinned down, or printed as unsure.
* Kicks held back from the fit are predicted within the check run's limit (`AI-SIDE-CHART-PLAN.md`, "Not decided
  yet" 2).

Otherwise the fit prints why and asks for more or longer kicks, instead of writing files.

## Simulator first

`test_kick_calibration.py`'s simulated pair knows the true launch points, times, speeds and model numbers. The track
fit must recover `a_slide`, `a_roll` and `k_switch`, not only the launch speed, with:

* different launch speeds and directions, enough of them reaching rolling;
* vision noise, missing frames, single bad frames, short tracks;
* errors in the start point and the fire time;
* touches and cut-off tracks, which must be dropped with the right reason;
* `k_switch` free, and fixed at 0.685 as a comparison;
* positions against speed samples (the derivative), with and without the fire-time term.

## What changed where (2026-12-20)

* `AI-SIDE-CHART-PLAN.md`: page 1 has "Fit Track" after Check Pass; Departure Line and Arrival Line are its starting
  guess and the check. Page 2's offset is the fitted launch time − fire time. Page 3 fits the table to the fitted
  launch speeds, with a pooled model; page 4 fits `k` to them. Page 5's Fit Model is the pooled fit. The track file
  already keeps every vision frame of the test.
* `KICK-SPEED-TABLE.md`: launch speed from the track fit; "Timing a pass" is its starting guess and the check; "The
  ball's slow-down" fits the 0.685 too; run 2's incoming speed from the incoming pass's fitted track; the ball model
  can run first.
* `BALL-MODEL.md`: launch speeds fitted per kick (the tables are the starting guess), so it doesn't wait for runs 1
  and 2; adds long diagonal kicks; the pooled fit.
* `AUTOREF-KICK-SPEED-NOTES.md`: decided, not used.
* Still to build: the track fitter in `kick_calibration_fit.py`, beside today's endpoint fit, and its simulator test
  in `test_kick_calibration.py`.

## Unproven

* Whether `least_squares` from the guess finds the same answer as a global search.
* How many kicks reach rolling in our lab: the field is smaller than a competition field.
* Whether our robots' kicks leave the ball with spin.
* Whether the lab's SSL-Vision publishes `SSL_GeometryModels`.
