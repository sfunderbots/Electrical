# Ball model: rolling, from two robots passing slowly

Goal: the AI's ball model (Matt's, Rustware `world/src/ball.rs`) gets the field's real slow-down. It plans every
pass with it: sliding, then rolling once the ball is down to 0.685 of its launch speed, slowing at −2.646 and
−0.3022 m/s² (`crates/perception/config/common.toml`).

Status: **design, nothing built.** Step 3 of the order in `KICK-SPEED-TABLE.md`. It fits each launch speed from
its own track (`BALL-CALIBRATION-FIT-PLAN.md`), so it doesn't need runs 1 and 2's kick tables first; when they exist,
they are its starting guess.

## Why its own test

* A kick error is the same at every distance; a model error grows with distance. A model that slows the ball too
  much makes the AI ask for too much launch speed, and passes arrive too fast. No kick table can fix that.
* The kick test's passes are fast and mostly sliding. Rolling shows best in slow, long passes.
* Every launch speed is fitted from its own track, so the kick tables are only the starting guess.
* The slow-down belongs to the carpet, not the robot. On a new field, this test and the check run are run again; the
  kick tables stay.

## The test

* Two robots face each other `d` apart and pass back and forth, damp receives and kicks from rest, as in the kick
  test's run 1.
* Launch speeds 1.0 to 2.5 m/s, PW from each bottom half's table. Distances set so the ball arrives at about
  0.5 m/s: it rolls most of the way. Slow arrivals are easy to damp.
* Pass length for each (Matt's model, today's numbers, unproven):

| Launch speed | 1.0 | 1.5 | 2.0 | 2.5 m/s |
|---|---|---|---|---|
| Distance to arrive at ~0.5 m/s | 0.47 | 1.56 | 3.09 | 5.07 m |

* A pass that stops short is kept: its whole roll to a stop is the best rolling data. We place the ball in front of
  the receiver, and the loop carries on.
* Also, as TIGERs do, long kicks diagonally over the whole field into a backstop: the longest roll for each kick.
  Speeds so the ball stops before the far corner by Matt's model (unproven).
* The AI logs every vision frame (`t_capture`) to the track file, as in the kick test.

## The fit

* Launch speed: fitted per kick from its own track (`BALL-CALIBRATION-FIT-PLAN.md`), starting from the table's
  speed for the PW fired; the line through the first 5 frames ("Timing a pass" in `KICK-SPEED-TABLE.md`) is printed
  beside it.
* Sliding, rolling and the 0.685 shared by every kick (the pooled fit), against every pass's whole track (every
  frame from departure to arrival or stop). The switch from sliding to rolling shows in the track as a change in
  slow-down. A kick that never reaches rolling doesn't count for rolling or the 0.685.
* Prints how far the track is from the model, by distance, with Matt's numbers and with the refitted ones, and the
  pooled numbers next to the per-kick average.

## After the fit

1. The new numbers go into `common.toml`.
2. Runs 1 and 2 are refitted on their saved logs with these numbers fixed, so the tables and the model match. No
   new driving.
3. The check run (`KICK-SPEED-TABLE.md`) tests the tables and the model together.
