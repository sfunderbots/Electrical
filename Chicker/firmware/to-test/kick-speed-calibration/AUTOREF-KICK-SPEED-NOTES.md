# Notes: the autoref's kick speed (decided: not used)

**Decided 2026-12-20: the autoref's speed is not used for the calibration.** Andre (TIGERs, Discord, 2026-12-19):
the TIGERs autoref fits the same two-phase model to the ball's track, but with the sliding and rolling slow-downs
fixed at the values SSL-Vision broadcasts, refining `vel` as more frames come in. Calibration needs those slow-downs
free, so its `vel` can't calibrate them, and it comes from the same vision frames our own track fit uses
(`BALL-CALIBRATION-FIT-PLAN.md`). The referee's too-fast call still comes from the autoref with vision's numbers;
the table's 6 m/s top leaves room for that.

Written 2026-12-18 for Henry to look at later; kept for the record. Nothing in `KICK-SPEED-TABLE.md`,
`BALL-MODEL.md` or `AI-SIDE-CHART-PLAN.md` was changed for it. Every point below was a proposal.

## What the autoref gives

The autorefs (TIGERs, ER-Force) publish a tracker feed (`TrackedFrame`, Rustware
`crates/ssl_vision_proto/proto/messages_robocup_ssl_detection_tracked.proto`). When a ball is kicked, the frame
carries a `KickedBall`:

| Field | What |
|---|---|
| `vel` | the kick's initial velocity [m/s] |
| `start_timestamp` | when the kick was performed (unix time [s]) |
| `robot_id` | the robot that kicked it (optional) |
| `pos` | where it was kicked from |
| `stop_timestamp`, `stop_pos` | its prediction of when and where the ball stops (optional) |

Rustware already has the proto and a tracked-vision node (`crates/ssl_vision/src/node_ssl_vision_tracked.rs`), but
nothing reads `kicked_ball` yet. The game controller's `BotKickedBallTooFast` carries a speed too, but only for kicks
over 6.5 m/s.

## Henry's point: the autoref is the master

In games the autoref decides whether a kick was too fast, so its speed is the one that counts. Proposal: use it to
pin each kick's launch speed directly from the PW fired.

* Pair every `EV_KICK_FIRED` (a = PW, b = HV) with the `KickedBall` from the same robot whose `start_timestamp` is
  closest to the fire time (both on vision's clock).
* That gives (PW, HV, launch speed) per kick straight away: no flight time, no ball model needed for the launch
  speed.
* A one-touch's `vel` is its outgoing speed directly, so `k` comes from it the same way.

## How it fits the current plan

* **The top of the table:** every kick the autoref reads at 6.5 m/s or more is too fast in a game. The table's top
  speed is set so the autoref reads under 6.5.
* **A check on the fit:** the fit prints its launch speed next to the autoref's for every kick. Agreement means
  both are right; a steady gap means one of them is off.
* **Whether it replaces the fit's launch speed:** not decided. The AI plans passes with its own ball model, so the
  table must also match that model at every distance. The flight-time fit and the check run stay for that.

## Unproven

* How accurate the autoref's `vel` is, especially for slow and short kicks: it comes from the autoref's own filter
  and ball model.
* Which autoref runs in our lab, and whether it gives `robot_id` on every kick.
* `start_timestamp` is unix time: it has to go onto vision's clock like everything else.
* On a practice field or in the lab there is no match, so we run our own copy of the autoref; it only needs
  SSL-Vision's feed. Check once that it publishes the tracker feed with no match running.
* Our copy must be the same version and settings as the competition's, so its speeds match the referee's.

## What would change if agreed

* `AI-SIDE-CHART-PLAN.md`: a row in "During the test" (every `KickedBall` → the track file); on page 1, pair each
  kick with its `KickedBall`; on pages 3 and 4, print the autoref's speed next to the fit's.
* `KICK-SPEED-TABLE.md`: the top speed set by the autoref's reading; Rustware item 5 also logs the tracker feed.
* The autoref runs during every segment of the test.
