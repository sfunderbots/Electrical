# AI side of the kick calibration: the fit

Plan for a chart not drawn yet: what the AI computer measures during the tests of `KICK-SPEED-TABLE.md` and
`BALL-MODEL.md`, and what the fit does once each part is finished. The robots' side is Matt's test script
(pentagram, damp and one-touch), so it isn't drawn here. Once the chart has it, delete this file.

Legend: `[machine]`, `{hardware}`, a box name = one state.

## During the test: what is measured, and when

Matt's script runs the robots; the AI writes the track file and one log row per pass as it goes.

| When | What | From | Into |
|---|---|---|---|
| every vision frame | ball and robot positions, `t_capture` | {vision} | the track file |
| every `EV_KICK_FIRED` | the Pi's arrival stamp, a = PW fired, b = HV before, c = HV after | the sender's chicker, CAN 0x2A9 → its Pi | the log row |
| the same moment | the Pi's `vision_time_offset` | the sender's Pi, `RobotStatus` | the log row |
| the same moment | the sender's pose and speed | {vision} | the log row |
| the pass ends | the receiver's pose, miss or not | {vision}, the test script | the log row |

Times are logged raw; the fit puts them on vision's clock.

### Each row of the log

`pass_id, segment (run 1 / run 2 / ball model / check), sender, receiver, R or d, receive_mode (damp / one-touch /
placed), flight_set, PW_us (a), HV_before_V (b), HV_after_V (c), t_kick_s (the Pi's stamp), vision_time_offset_s,
sender_x, sender_y, sender_heading, sender_speed_m_s, receiver_x, receiver_y, receiver_heading, miss`

## After each segment: the fit

Runs on the saved log and track file once a segment is finished, not during it. Pages 1 and 2 for every segment,
then page 3 after run 1, 4 after run 2, 5 after the ball model test, 6 after the check run, 7 at the end.

1. **Prepare a pass** (every segment, every row):

```
Load Row             the row and its stretch of the track file
   │
To Vision Clock      the Pi's stamp → vision time with vision_time_offset
   │
Fire Time            stamp − (PW/1000 + 25 ms)
   │
Departure Line       first 5 frames clear of the sender: distance from the start point
   │                 (sender pose + BALL_START_OFFSET_M) against t_capture → t_start
Arrival Line         last 5 frames before the receiver's front (pose + BALL_ARRIVE_OFFSET_M)
   │                 → arrival time, incoming speed (its slope)
Check Pass           miss, under 5 frames at either end, ball near a third robot ──▶ Drop Pass
   │ ok
Fit Track            every frame from the departure until the ball stops or is touched: launch point, time,
   │                 velocity, sliding, rolling, k_switch (BALL-CALIBRATION-FIT-PLAN.md). The two lines above are
   │                 its starting guess. Not converged, or too far off ──▶ Drop Pass (with the reason)
Pass Record          distance, fire time, t_start, fitted launch time and speed, arrival, incoming speed (the
                     fitted track's speed at the arrival), PW, HV, sender speed
```

2. **Kick offset** (once a segment's passes are prepared):

```
Offsets              every kick: fitted launch time − fire time (t_start − fire time printed beside it)
   │
Group                kicks from rest (damp, placed) and one-touches apart
   │
Average              per group; per PW band if it changes with PW
   │
Flight Times         every pass: departure = fire time + its group's offset; flight = arrival − departure
                     (the check beside the track fit, and the check run's measure)
```

   Prints: the offset's spread and how it changes with PW.

3. **After run 1** (damp passes):

```
Fit Run 1            every kick from rest at once: launch(PW, HV) + sender speed along its heading, against
   │                 its fitted launch speed. Unknowns: each bottom half's launch curve and HV gain
Pooled Model         sliding, rolling, k_switch shared by every kick of the run, each kick's launch its own;
   │                 slide-only kicks don't count for rolling or k_switch. A first pass: page 5 sets them
Print Checks         pooled against the per-kick average; the flight-time fit beside it (launch through the
   │                 model → flight time; timing bias near 0, leftover errors growing with distance = the model)
Make Tables          each bottom half: PW at 1.0, 1.5 … 6.0 m/s at 210 V
   │
Sixth Table          the five tables' PW averaged at each speed
```

4. **After run 2** (one-touches):

```
Fit k                run 1's tables and the model fixed: fitted launch = table speed(PW, HV) + k × incoming speed ×
   │                 cos(turn) + sender speed; one k per bottom half. Turn: this pass's departure line against
   │                 the last pass's arrival line
Check Fit            run 2 alone, from-rest part free: its curve against run 1's table
   │
Print Checks         leftover spread (do one-touches repeat?), miss rate per incoming speed
   │
Sixth k              the five k averaged
```

5. **After the ball model test** (`BALL-MODEL.md`):

```
Launch Speeds        every kick: fitted from its own track (page 1); the table speed for its PW and HV is the
   │                 starting guess, the departure line the check
Fit Model            the pooled track fit: sliding, rolling and k_switch shared by every kick, against every
   │                 frame of every pass's track (departure to arrival or stop); slide-only kicks left out
Print Checks         track error by distance, Matt's numbers against the refit; pooled against the per-kick
   │                 average; k_switch pinned down or unsure
   │
Refit Runs 1 and 2   pages 3 and 4 again on their saved logs, model fixed; sixth table and k again
```

6. **After the check run:**

```
Predict              every pass: table speed(PW, HV) + sender speed → model → flight time; nothing fitted
   │
Compare              measured − predicted, by distance and by speed
   │ within the limit                    │ not
   ▼                                     ▼
Write Files                              Find Cause    the same at every distance = the kick (redo run 1);
                                                       grows with distance = the model (redo BALL-MODEL.md)
```

7. **Write Files:** each bottom half's table and k to a file named by its number, the sixth's average, the
   model's numbers for `common.toml`; copy every file to every Pi.

## Not decided yet

1. **How the AI asks for a PW.** Today the AI sends a speed and the Pi turns it into a PW with the quadratic. Once
   a table is loaded, that round trip gives a different PW. Recommend: a raw-PW field in the kick message, used
   only by the calibration widget.
2. **The check run's limit.** Recommend: the mean error within 2 % of the flight time at every distance, the share
   one frame of timing error gives.
3. **The shape of each launch curve.** Recommend: PW as a quadratic in speed, as `kick_calibration_fit.py` and
   today's curve already do; the table is read off it.
