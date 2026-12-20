# Ball calibration fit and automation plan

## Scope

Implement the missing fit and automatic quality-control stages for ball-model calibration. This plan assumes the
existing simulator and vision-track logging can provide ball trajectories, robot kick points, and kick events.
It does not propose rebuilding those systems or editing the existing plans.

The target is a field-specific flat-ball model whose parameters are inferred from observed trajectories, then used
to infer each kick's actual initial velocity for the per-robot kick-speed calibration.

## TIGERs 2026 method

The 2026 TIGERs TDP fits the full SSL-Vision trajectory for each kick. Its optimizer estimates the kick location,
initial velocity, and ball-model parameters by minimizing the error between predicted and observed ball positions.
It then sanity-checks and selects samples before aggregating their parameters. Its sample selection is described as
semi-automated; the automated version here should make that selection measurable, repeatable, and safe to reject.

The TDP's flat-ball model has two phases:

1. Sliding, with a constant deceleration magnitude `a_slide`.
2. Rolling, starting when speed reaches `q * launch_speed`, with constant deceleration magnitude `a_roll`.

Both acceleration parameters must be free in the fit. Do not lock them to the AI's current configuration values:
those values are only initial guesses and later comparison points. Fit the switch ratio `q` as well when the data
supports it; report when it is too uncertain to distinguish from the decelerations.

Reference: [TIGERs Mannheim 2026 ETDP](https://download.tigers-mannheim.de/tdps/soccer_smallsize__2026__TIGERs_Mannheim__0.pdf),
section 2.3.

## Inputs and time/position semantics

For each kick, consume:

* The ball's 2D vision positions and their SSL-Vision capture timestamps, `t_capture`. These are the trajectory
  observations; do not substitute packet receive times.
* The robot-provided kick point, converted to the ball-centre position in field coordinates. Treat it as a
  measured anchor with uncertainty, not an infallible fixed point.
* The robot's kick event and timestamp for associating the kick with its track and initializing launch time.
  Convert the Pi timestamp to vision time and correct the known event-reporting delay. The corrected event time is
  still only a prior: ball motion may begin after the electrical event.
* Robot identity and the actual PW/HV values for later fitting the robot's kick-speed curve.

The timestamp of every ball-position residual remains `t_capture`. Keep clock conversion and event-delay handling
at the kick-association boundary so Pi timing offsets do not accidentally become ball-model parameters.

## Trajectory fit

For each kick, fit a piecewise 2D trajectory to all usable vision samples from launch until the ball stops, leaves
the tracked region, or touches a robot/obstacle. Use the robot kick point to constrain the fitted launch position.
Estimate a per-kick launch time and 2D initial velocity; do not use a finite-difference velocity or autoref velocity
as the fit's target. They may be used as initial guesses or logged for comparison.

Fit the ball parameters from the trajectory, with `a_slide` and `a_roll` free and physically bounded. Use the
current AI values as starting guesses only. Fit `q` as a free parameter when identifiable; also run a fixed-`q`
comparison to detect weak identifiability rather than silently treating the current ratio as truth.

Minimize position residuals in field coordinates, with robust loss and per-observation weights if vision
uncertainty is available. Include a weighted residual for the robot kick point. Do not hard-lock the trajectory to
that point: robot pose, ball-centre offset, heading, and timing can all carry error.

### Fit and aggregation strategy

1. Implement a per-kick fitter, following the TDP, with launch point, launch time, initial velocity, `a_slide`,
   `a_roll`, and (when enabled) `q` as optimizer parameters.
2. Record convergence, residuals, parameter uncertainty, and whether the observed track covers both sliding and
   rolling. A kick that never reaches rolling cannot independently identify `a_roll`.
3. Implement a pooled fit across kicks as a cross-check: per-kick launch point/time/velocity remain distinct,
   while `a_slide`, `a_roll`, and `q` are shared and free across the session.
4. Compare the pooled estimate with a robust aggregation of valid per-kick estimates. Prefer the pooled result
   only when simulator and held-out-track tests show it is stable; otherwise use the per-kick aggregation and
   report its spread.

Use the robot event time as a launch-time initialization or uncertainty-weighted prior, not an exact timestamp.
Likewise, initialize launch position from the robot kick point but allow the vision fit to refine it within its
measurement uncertainty.

## Automatic sample selection and session result

Automatically mark a kick invalid, with a reason, when its track has insufficient usable samples or travel,
tracking gaps, an apparent collision, a failed optimizer, implausible parameters, or excessive trajectory
residuals. Use robust fitting and parameter-spread checks to prevent a few bad tracks from dominating; do not
silently delete data or apply an arbitrary two-standard-deviation rule without validating it against the simulator.

A session can produce a calibration candidate only when:

* Enough accepted tracks cover the sliding and rolling phases.
* Free acceleration estimates are stable across kicks and the pooled/per-kick comparisons are consistent.
* The switch ratio is either sufficiently identified or explicitly marked uncertain.
* Held-out trajectories meet a prediction-error threshold established from simulator recovery and real vision
  noise.

If these conditions fail, report why and request more or better samples instead of publishing a success-shaped
calibration. Save the candidate parameters, units, accepted/rejected kick IDs and reasons, residual summaries,
uncertainties, and software/model version together.

## Simulator-first implementation and validation

Use the existing simulator as the fit's first test oracle: its true trajectory, launch point, launch time, initial
velocity, and ball parameters are known. Check recovery of both free accelerations—not just initial velocity—and
exercise:

* Different launch speeds and directions, with enough tracks reaching the rolling phase.
* Vision-position noise, missing frames, isolated outliers, and short tracks.
* Kick-point and event-time offsets, including the known event-reporting delay.
* Tracks with collisions or incomplete trajectories, which should be rejected or diagnosed.
* Free-`q` recovery and the fixed-`q` comparison when the data cannot reliably distinguish the switch ratio.

Then run the same fitter on recorded field tracks, inspect per-kick diagnostics, and validate predictions on
held-out kicks. Compare fitted launch velocities to the autoref as a diagnostic only; disagreement is evidence to
investigate, not an instruction to force the fit to match it.

## Feed into kick-speed calibration

After the ball model passes its validation gates, use each accepted kick's fitted initial speed, robot identity,
actual PW, and HV as a calibration observation. Fit each robot's PW/HV-to-launch-speed relationship from kicks at
rest; fit one-touch/rebound behavior separately so incoming-ball effects do not bias the from-rest curve.

The pentagram can then select safe pass distances and speeds to cover the required kick range. A fixed 0.75 s
transit is not required for the trajectory fit: the full track supplies the motion information. Keep timing
diversity where it helps validate event timing, but choose routes based on track quality, model coverage, and field
safety rather than preserving the endpoint-only fit's timing schedule.

## Existing files intentionally left unchanged

This is a new fit-focused plan. The earlier documents remain as-is:

* `BALL-MODEL.md` — current ball-model test proposal.
* `KICK-SPEED-TABLE.md` — current kick-speed test proposal.
* `kick_calibration_fit.py` — current endpoint-timing fitter.
