# AI side of the kick calibration: what to draw

Plan for a chart not drawn yet: what the AI computer does with everything coming in during the test of
`KICK-SPEED-TABLE.md`. Once the chart has it, delete this file.

Legend: `[machine]`, `{hardware}`, a box name = one state.

## What comes in

| In | From | Carried by | Used for |
|---|---|---|---|
| `EV_KICK_FIRED` a, b, c | a robot's chicker | CAN 0x2A9 → the Pi stamps arrival on its clock → `RobotStatus` up | `t_kick`, PW fired (a), HV before (b), HV after (c) |
| `vision_time_offset` | each Pi | `RobotStatus` | Pi time → vision time, before anything is logged |
| ball and robot positions + capture time (`t_capture`) | {vision} | every frame | the track file (every frame, incoming speeds for run 2), seeing the ball in the robot, misses |
| robot poses + speeds | {vision} | every frame | placed and settled, aim, pass lengths, the sender's own speed at the kick |
| start / stop | the calibration widget | buttons | which five robots, the R steps |

The STATUS beam flag is not used: the arrival is timed from vision.

## What goes out

| Out | To | For |
|---|---|---|
| Move (x, y, heading) | each robot | its spot on the circle, its aim |
| DAMP | receiver, run 1 | catch and hold the ball |
| AUTOKICK + PW | sender (run 1), next receiver before the ball arrives (run 2) | the kick |
| slow drive forward | sender, run 1 and after a miss | push the held or placed ball into the beam |
| STOP | every robot | stop button, a fault |
| one CSV row per pass | the log file | `kick_calibration_fit.py` |
| every vision frame | the track file | the fit's timing |

## Pages

1. **Run control:** Setup → Place Robots → Wait Settled → First Kick → Pass → (after a few laps: next R → Place Robots; after the last R of run 1: run 2 from the first R → Place Robots) → Done. Pass is the Damp Pass page in run 1 and the One-Touch Pass page in run 2. Stop from
   any state → STOP to every robot.
2. **Damp Pass (run 1):**

```
Damp Receiver        receiver ← DAMP, facing the sender
   │
Wait Ball In Robot   every frame: is the ball inside the receiver's front?
   │ yes                                   │ timeout, or ball stopped outside a robot
   ▼                                       ▼
Aim                  receiver turns 36°    [Miss Recovery]
   │                 to the next robot, holding the ball
   │                 (row of the last pass complete → write it)
   │
Kick From Rest       AUTOKICK(PW for this R and flight time), slow drive forward
   │
Wait Kick Fired      EV_KICK_FIRED from it
   │ yes                                   │ timeout
   ▼                                       ▼
Log Kick             t_kick, a, b, c,      [Kick Fault]
   │                 its speed from vision
   ▼
next robot in the chain = receiver ──▶ Damp Receiver
```

3. **One-Touch Pass (run 2):** every robot stands on its spot facing the next robot in the chain from Place Robots.

```
Arm Receiver         receiver ← AUTOKICK(PW for this R and flight time)
   │
Wait Kick Fired      EV_KICK_FIRED from the receiver
   │ yes                                   │ timeout, or ball stopped outside a robot
   ▼                                       ▼
Log Kick             t_kick, a, b, c       [Miss Recovery]
   │                 (row of the last pass complete → write it)
   ▼
next robot in the chain = receiver ──▶ Arm Receiver
```

4. **Miss Recovery:** log the miss; the robot the pass was meant for turns to face the next robot. We place the ball
   in front of it; once vision sees the ball still in front of it, Kick From Rest (logged as placed), then back into
   its run's pass page.
5. **After the runs:** close the CSV, run the fit, write each bottom half's table and k to a file named by its
   number, copy every file to every Pi.

## Each row of the log

`pass_id, sender, receiver, R, receive_mode (damp / one-touch / placed: how the sender got the ball), flight_set (0.75 / 1.25), PW_us (a), HV_before_V (b), HV_after_V (c), t_kick_s
(the Pi's stamp; the fit takes off PW/1000 + 25 ms), sender_x, sender_y, sender_heading, receiver_x, receiver_y, receiver_heading,
sender_speed_m_s, miss`

Times are logged raw (the Pi's stamp for t_kick_s, t_capture in the track file); the fit puts them all on vision's
clock, as in "Timing a pass".

## Not decided yet

1. **How the AI asks for a PW.** Today the AI sends a speed and the Pi turns it into a PW with the quadratic. Once
   a table is loaded, that round trip gives a different PW. Recommend: a raw-PW field in the kick message, used
   only by the calibration widget.
2. **How a miss is spotted.** Recommend: vision ends the pass early (ball under 0.1 m/s and not in a robot), and a
   timeout from the pass length catches the rest.
3. **A kick that never fires** (Kick Fault). Recommend: resend AUTOKICK once; if it still doesn't fire, stop the
   run and show the robot. That's a fault, not a miss.
