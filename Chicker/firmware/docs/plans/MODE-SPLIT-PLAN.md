# Mode machine split: Supervisor, Mode, Kick, Damp

**Mode, Kick and Damp are being merged back into one machine: see `MODE-MERGE-PLAN.md` (2026-12-15).** The
supervisor and Charge stay as built here.

Status 2026-12-12: **design agreed with Henry. Not drawn, not built.** Charts come first (one page per machine in
the mode `.drawio`), then the code, reviewed element by element as before. **Draw from `../archive/chart-checklists/`**: every
box, output and arrow of every page. Where this plan and a checklist differ, the checklist is right.

## Why

The mode machine has about 30 states doing three jobs on one chart: keeping the board safe (battery, heartbeat,
shell, Locked), following the Pi's commands, and running each kick and damp. The split gives each job its own
machine and its own chart page, so each chart fits on a page and every state sets every output.

## What goes where

```
[ ] = state machine   text on an arrow = the signal

[Supervisor]      ready + CAN Receive / Send
     │
     │  ready, command
     ▼
  [Mode] ◀──────────────────────────────────────────────────────────────────────────────────┐
     │                                                                                      │
     ├── chg_stop_mode_ctrl, chg_hold_mode_ctrl ─────▶ [Charge]                             │
     │                                                                                      │
     ├── kick_enable, command ───────────────────────▶ [Kick] ── kick_wants_chg_hold ───────┤
     │                                                                                      │
     └── damp_enable, command ───────────────────────▶ [Damp] ── damp_wants_chg_hold ───────┘
```

Commands go down one chain: supervisor → mode → charge / kick / damp. **Only the mode machine talks to Charge, Kick
and Damp** (decided 2026-12-12). Kick and Damp ask the mode machine to hold the charger. Messages for the Pi go up
through the supervisor.

Cut down 2026-12-12, so each machine only does what needs a state machine:
- **The supervisor has no states.** Every fault does the same thing (stop, dump, de-arm), so `ready` is one line.
  The memory sits in three small sensor machines on their own page: Battery (OK / Low), Heartbeat (Waiting for Pi /
  OK / Lost), Shell (Not Read Yet / On / Off / Disconnected).
- **The mode machine has five states:** Not Ready, Idle, Charge, Autokick, Damp. It is the referee: which one of Kick
  / Damp runs, and the only owner of the charger flags.
- **Commands are passed straight down** to the running machine, which decides whether it is a renew. No request
  counters, no Pass boxes, no Hold states.
- **Kick and Damp** hold the real sequences.

| Machine | Owns | Does not own |
|---|---|---|
| **Supervisor** (no states) | Safety: battery, heartbeat, shell, Locked → `ready` (to the mode machine). The CAN link: every frame in, every message out. | Modes, kicks, damps, the charger |
| **Mode** | Which mode the Pi asked for. Which of Kick / Damp runs, and passing it the command. Whether charging is wanted (`chg_stop_mode_ctrl`). The charge hold (`chg_hold_mode_ctrl`), copied from Kick's or Damp's request. Passing the supervisor's stop down (Not Ready). | Deciding what is safe, CAN, the steps of a kick or damp |
| **Kick** | Every step of an AUTOKICK, when it needs a hold (`kick_wants_chg_hold`), its renews | Choosing the mode, the charger |
| **Damp** | Every step of a damp, the kick during a damp, when it needs a hold (`damp_wants_chg_hold`), its renews | Choosing the mode, the charger |
| **Charge** | The charger and the dump, as now | — |

Every machine sets **every one of its outputs in every state**, and writes only its own outputs.

**Run order:** every loop pass runs supervisor → mode → kick → damp → charge. A stop going down reaches every machine
in the same pass, so a battery-loss stop is as fast as now.

## Supervisor

**No states.** The Ready line and the CAN Receive and CAN Send flowcharts (CAN Send lists every STATUS byte and flag). The sensors (Battery, Heartbeat,
Shell machines, Shell filter, Break-beam) are on their own page: `../archive/chart-checklists/6-sensors.md`.

`ready = battery_ok && heartbeat_ok && !shell_fault && !charger_disabled`. The old chart's Wait for Bat, Start BKBM,
Heartbeat Lost, Shell Off and Locked each did the same stop, so they are one line now. The Pi sees which input
failed in STATUS (byte 0 Not Ready, `FL_HEARTBEAT_OK`, `FL_SHELL_FAULT`, the fault byte); the battery comes from the SIMOVRS.

### CAN Receive (a flowchart on the supervisor's page, not states)

Every frame from the Pi, heartbeat included, goes through this path. It runs to the end for each frame. Today it is
app.py's `_poll_can` / `inject_frame`.

```
CAN frame arrives (up to 8 per loop pass)
  └─ valid? (ID, length, PW in range: protocol.decode)
       ├─ no  → reject, tell the Pi (EV_CMD_REJECTED, once per 1 s per CAN id + reason), nothing is de-armed
       └─ yes → by kind; every recognised kind ends by restarting the heartbeat timer (not the else)
                   CMD_HEARTBEAT              → nothing more (the timer restart is all it does)
                   CMD_SHELL_MONITOR          → set shell_monitor_on (the shell page sends EV_SHELL_READING on a change)
                   CMD_MODE / AUTOKICK / DAMP → not ready → reject (NOT_READY, or FAULTED when charger_disabled),
                                                            same 1 s limit on the reject event
                                                ready     → hand to the mode machine (one per loop pass, in order)
                   anything else (else)       → reject (UNHANDLED: a firmware bug, should never happen)
```

| Frame | Goes to |
|---|---|
| `CMD_MODE` (MODE_IDLE, MODE_CHARGE) | Mode: the arrow into Idle Mode / Charge Mode |
| `CMD_AUTOKICK` (AUTOKICK + PW) | Mode: the arrow into Autokick Mode (from Autokick Mode too: a renew), or Damp Mode while the PWM runs |
| `CMD_DAMP` (DAMP + settings) | Mode: the arrow into Damp Mode (from Damp Mode too: a renew) |
| `CMD_HEARTBEAT` | Supervisor: restarts the heartbeat timer |
| `CMD_SHELL_MONITOR` | Supervisor: shell monitor on or off. Always accepted, so the Pi can always clear a shell fault |

A command rejected while not ready is not saved. When the board is ready again the mode machine starts in Idle Mode and the Pi
sends its mode again.

### Heartbeat

The heartbeat is an input to the mode machine, not one of its states. Any recognised frame restarts the timer (not invalid or unhandled ones); `heartbeat_ok` = a frame within
`HEARTBEAT_TIMEOUT_MS` (5 s). A heartbeat state would pull the board out of Autokick Mode five times a second.

- Heartbeat machine (sensors page): Waiting for Pi → Heartbeat OK → Heartbeat Lost (on entry `EV_HEARTBEAT_LOST`) →
  Heartbeat OK. `heartbeat_ok = 1` only in Heartbeat OK.

If the bus dies, a cable comes loose or the Pi crashes, no frames arrive, and after 5 s the board dumps.

### Shell

- Shell off → `shell_fault = 1` → `ready = 0` straight away, without the Pi, so the board dumps. Shell properly on
  again → `ready` back to 1.
- The Pi decides only **whether the shell monitor is on** (`CMD_SHELL_MONITOR`, e.g. off for testing).
  That choice lasts until the board reboots. A lost heartbeat does not undo it: the board dumps anyway, and when the Pi is back it is told the
  monitor is off (EV_SHELL_READING, c = 0). Built 2026-12-12 (app.py).
- The dump stays on the board because the heartbeat proves the Pi is alive, not that its code acts on a shell-off
  message, and one lost CAN frame would otherwise mean no dump.

### Break-beam

The sensors page reads the beam (the interrupt, `beam_on`, the LED): it is board status, like the shell. **Assign Kick
stays with the kick and damp machines**: the same beam interrupt runs it on both, and only the armed one sets `kick
assigned`. The kick is assigned inside the interrupt, as now. The beam is hardware that Kick and Damp read directly,
so the supervisor still sends them nothing. The interrupt starts at boot and is never stopped (decided 2026-12-12):
it can only assign a kick while `armed == 1`, so the old chart's Start BKBM interrupt is not needed.

### Messages to the Pi

There is one CAN transmitter. The supervisor's CAN code sends what the machines queued every loop pass, and STATUS
every 50 ms (`STATUS_PERIOD_MS`). Each machine decides its own messages:

| Machine | Message |
|---|---|
| Supervisor | break-beam: STATUS `FL_BALL_IN_BEAM` |
| Supervisor | shell: STATUS `FL_SHELL_FAULT`; `EV_SHELL_READING` on every change, when the monitor is turned on / off, and when the heartbeat returns |
| Supervisor | heartbeat: `EV_HEARTBEAT_LOST`; STATUS `FL_HEARTBEAT_OK` |
| Mode | which mode: the STATUS state byte |
| Kick | `EV_KICK_FIRED`, `EV_ARM_EXPIRED`; STATUS `FL_ARMED` |
| Damp | `EV_DAMP_DONE` |
| Charge | `EV_FAULT`; STATUS `FL_CHARGING`, `FL_DISCHARGING`, the fault byte |

## Mode

Five states. Each mode the Pi can send is a state, the mode machine stays in it until the Pi sends a different
one, and the commands are the arrows:

```
ANY STATE 1 (except Not Ready) ── ready == 0 ──▶ Not Ready ── ready == 1 ──▶ Idle Mode

ANY STATE 2 (except Not Ready) ── command ──▶ ◇ Which Mode? ◇
      ├── MODE_IDLE ─────▶ Idle Mode
      ├── MODE_CHARGE ───▶ Charge Mode
      ├── MODE_AUTOKICK ─▶ ◇ pwm_running? ◇ ── Yes ──▶ Damp Mode       (the kick during a damp)
      │                                    └── No ───▶ Autokick Mode   (also from itself: Kick decides a renew)
      ├── MODE_DAMP ─────▶ Damp Mode                                    (also from itself: Damp decides a renew)
      └── else ──────────▶ back to the state it came from (can't happen)
```

**Outputs, every state:**

| Mode state | `chg_stop_mode_ctrl` | `chg_hold_mode_ctrl` | `kick_enable` | `damp_enable` |
|---|---|---|---|---|
| Not Ready | 1 (stop + dump) | 0 | 0 | 0 |
| Idle Mode | 1 (stop + dump) | 0 | 0 | 0 |
| Charge Mode | 0 (charging wanted) | 0 | 0 | 0 |
| Autokick Mode | 0 | = `kick_wants_chg_hold` | 1 | 0 |
| Damp Mode | 0 | = `damp_wants_chg_hold` | 0 | 1 |

- `pwm_running` comes from the kicker driver and is only true while the damp machine holds the ball.
- Dumping because the Pi asked is Idle Mode, a state like the others.
- Not Ready stops and dumps the charger, in the same loop pass as the supervisor's stop.
- The mode machine gets no "done" back. It stays in Autokick Mode / Damp Mode until a different command arrives; the
  kick or damp machine going back to Ready means "nothing armed, charging".

## How the mode machine talks to Kick and Damp

Henry's requirements: **renews keep working**, and **after a kick the kick machine takes the next request at once
and never loses one.** A start / done handshake loses a request that arrives while the machine waits in Done, so it
is not used. Two signals are used instead:

- **Enable:** `kick_enable = 1` only in Autokick Mode; `damp_enable = 1` only in Damp Mode. Kick and Damp each have
  one ANY STATE box: `enable == 0` → **Abort Kick** / **Abort Damp** (pin low now, cutting a pulse in flight; wants hold
  = 0) → De-arm Kick / De-arm Damp, which wait for the enable. This covers IDLE / CHG commands, a switch to the other machine, and Not Ready.
- **Command:** a state output. Autokick Mode and Damp Mode pass the input `command` through (`command = command`),
  the other states output `none`. The supervisor gives one per pass, `none` otherwise, so each command reaches Kick /
  Damp once, with no extra states. Kick
  and Damp run after the mode machine, so they read it in the same pass, with the enables already set. Their Take in
  Command flowchart takes it only while enabled and latches it as `new_request` (like `kick_assigned`); it stays
  set until a box takes it, whatever state the machine is in.

Damp checks its requests **before** its own arrows. Kick only reads `new_request` in Ready (renews are done by its
Renew Command).

## Kick machine

**States:** Ready, Wait for Spacing, Arm Kick, Wait for Kick, Charge Hold, Kick with PW Assigned, Timeout, Abort Kick,
De-arm Kick. Full list: `../archive/chart-checklists/3-kick.md` (redrawn 2026-12-13 to follow the old chart).

| In state | AUTOKICK does | Goes to |
|---|---|---|
| Ready (nothing armed, e.g. just after a kick) | a new kick | Wait for Spacing → Arm Kick → Wait for Kick |
| Wait for Spacing, Arm Kick, Wait for Kick, Charge Hold | renew: newest PW, 2 s restarts, `kick_assigned` kept (element 23) | stays |

- Renew Command does the renew itself (PW, `kick_timeout`), so there is no Renew Kick state. `new_request` is only
  read by Ready and cleared where a kick ends.
- The 500 ms spacing counts from the last pulse of **any** machine; the kicker driver keeps that time.
- **After a kick:** Kick with PW Assigned → De-arm Kick → Ready. No Done state. The 500 ms spacing (`KICK_MIN_INTERVAL_MS`) gates
  the **arm**, so back-to-back requests never make an oversized kick (KCK-2).
- **A repeat AUTOKICK in the same pass as the fire** is a renew of that kick. Never a second kick.
- Wait for Kick → 2 s with no ball → Timeout (EV_ARM_EXPIRED) → De-arm Kick → Ready.

## Damp machine

**States:** Ready, Wait for Spacing and HV, Charge Hold, Initial Kick, Wait for Settle, Start Damping PWM, Wait,
HV Duty Adjustment, Renew Damp, Arm Kick, Kick with PW Assigned, Stop PWM, Coil Off Wait, Recharge for
Kick, Kick Charge Hold, Damp Done, Arm Expired, Abort Damp, De-arm Damp. One state per chart box. Full list:
`../archive/chart-checklists/4-damp.md`.

- A kick during a damp always stops the PWM first, for safety (Stop PWM → Coil Off Wait), at any HV; under 100 V it recharges
  first. Both share Kick Charge Hold → Kick with PW Assigned (fire PW), so there is no "fire PW replacing the PWM"
  (decided 2026-12-13).
- A kick during a damp waits for the beam. Arm Kick sets the latched `(kick_armed)` (Wait passes on the AUTOKICK's
  `new_kick_request`), De-arm Damp clears it; the loop states output `armed = kick_armed`. Assumption (DMP-5): the Pi sends that AUTOKICK only once the ball has pushed the plunger back in,
  so the beam works. The fire-when-asked fallback is `../archive/chart-checklists/4-damp-kick-now.md`; the constant
  `DAMP_KICK_WAITS_FOR_BEAM` (1 = beam, page 4) picks one.
- Damp arms the kick `DAMP_BEAM_BLANK_MS` after the AUTOKICK (`kick_blank_timer`, on Wait's arrow into Arm Kick),
  because the plunger can bounce and flicker the beam. Start at 100 ms, tune on the bench. An AUTOKICK whose damp ends
  inside that time gets EV_ARM_EXPIRED with c = 0 (never armed); c = 1 for an armed kick with no ball.

- DAMP while the PWM runs → Renew Damp → Wait (element 17).
- DAMP while in Ready (the last damp ended) → a full new damp with an Initial Kick.
- AUTOKICK while holding → Renew Command sets `new_kick_request` → Wait → Arm Kick (`armed = 1`); the beam assigns the
  kick, Wait → Stop PWM → Kick with PW Assigned →
  De-arm Damp
  (elements 18–20).
- Wait → timeout or HV <= 30 V (drained bank, stop pulsing the IGBT) → Damp Done (stop PWM, EV_DAMP_DONE) → Arm Expired if a kick was armed → De-arm Damp → Ready.
- Bank too low for the assigned kick: Stop PWM → 50 ms → Recharge for Kick → `HV >= 100` → Kick Charge Hold → Kick
  after Recharge → Ready.

## Who switches the charger

Only the mode machine talks to the charge machine, with two flags:

| Flag | Set to 1 by the mode state | Effect |
|---|---|---|
| `chg_stop_mode_ctrl` | Idle Mode (the Pi asked), Not Ready (the supervisor's safety stop) | 1 = stop and dump |
| `chg_hold_mode_ctrl` | Autokick Mode / Damp Mode, copied from `kick_wants_chg_hold` / `damp_wants_chg_hold` | 1 = stop, keep the caps charged |

- The charge machine charges only when `chg_stop_mode_ctrl == 0` and `chg_hold_mode_ctrl == 0`.
- The supervisor's safety stop (`ready == 0`) reaches the charge machine through the mode
  machine's Not Ready in the **same loop pass** (run order supervisor → mode → … → charge), so it is
  as fast as a direct line. Decided 2026-12-12: no supervisor line straight to Charge, Kick or Damp.
- A hold only stops the charger. It never starts charging and never dumps (the veto rule of `chg_hold_mode_ctrl`).
- Charging goes on and off inside a kick or damp. The kick / damp machine asks with `kick_wants_chg_hold` /
  `damp_wants_chg_hold`, set in each of its states; the mode machine copies it into `chg_hold_mode_ctrl`. Decided
  2026-12-12: Kick and Damp never write a charge flag, so only one machine controls charging.
- **Delay:** the mode machine runs before Kick and Damp, so it sees a request one loop pass late. Every fire waits only
  for `done == 0`, as the old code did, so a kick can fire in the pass the charger stops.
- A damp renew never drops the hold (Renew Damp asks for one). A kick renew never drops it either: Kick stays in
  Charge Hold.

**Damp:**

| Damp state | `damp_wants_chg_hold` |
|---|---|
| Ready, Wait for Spacing and HV, Recharge for Kick, Damp Done, Arm Expired, Abort Damp, De-arm Damp | 0: charging |
| Charge Hold, Initial Kick, Wait for Settle, Start Damping PWM, Wait, HV Duty Adjustment, Renew Damp, Arm Kick, Stop PWM, Coil Off Wait, Kick Charge Hold, Kick with PW Assigned | 1: hold |

**Kick:**

| Kick state | `kick_wants_chg_hold` |
|---|---|
| Ready, Wait for Spacing, Arm Kick, Wait for Kick, Timeout, Abort Kick, De-arm Kick | 0: charging |
| Charge Hold, Kick with PW Assigned | 1: hold |

**Charge chart changes:**
- the hold arrow keeps `chg_hold_mode_ctrl` (now written by the mode machine only);
- no new input: the Inhibited arrow stays `chg_stop_mode_ctrl == 1`. The charger can't start before the Pi is there,
  because the mode machine sits in Not Ready (`chg_stop_mode_ctrl = 1`) until then;
- `battery_ok == 1` is dropped from the start / restart labels, because `chg_stop_mode_ctrl == 0` already means a battery
  (details: `../archive/chart-checklists/5-charge.md`).

## Not decided yet (my recommendation for each)

1. **Cut the kick pulse or let it finish, when stopped. Decided 2026-12-12: no abort signal.** Faults (battery,
   shell, Locked) only set `ready = 0`. Every stop (IDLE / CHG, Not Ready) sets `enable = 0`, and Kick / Damp go to
   **Abort Kick** / **Abort Damp**: pin low now, so a pulse in flight is cut (rare: a pulse is at most 5 ms).
2. **The mode after the 2 s arm timeout.** Today it becomes MODE_CHARGE. **Recommendation:** the mode machine stays in Autokick
   Mode. The kick machine back in Ready already means "charging, nothing armed", EV_ARM_EXPIRED tells the Pi, and a
   kick machine changing the mode machine's mode would send a command up instead of down.
3. **The STATUS state byte** (STATUS is 4 bytes: state, flags, HV, fault). **Recommendation:** number every machine's
   states in its own range in one byte (mode 0–15, kick 32–63, damp 64–95) and report the active one: the running
   kick / damp state, else the mode machine's. The supervisor has no states; the Pi reads why the board is not ready
   from the STATUS flags. The Pi reads the range to know the machine. Needs a Pi-side change.
4. **A break-beam event (`EV_BEAM`) on every change.** **Recommendation:** no. The kick is assigned on the board, not
   by the Pi, so the STATUS flag is fast enough for the Pi's decisions (sent within 5 ms of a change), and a
   flickering beam would flood the bus with events, which have no rate limit.

## Order of work

1. **Charts:** one page per machine in the mode `.drawio` (Supervisor, Mode, Kick, Damp, then Sensors), using the
   existing boxes. Map the review docs' element numbers to the new boxes in a table here.
2. **Supervisor:** the `ready` line and the flowcharts replace the five ANY STATE paths, Heartbeat Lost, Shell Off
   and Locked. Built 2026-12-12 (`supervisor.py`): Ready, CAN Receive, Send Reject Event, CAN Send, the 4-byte
   STATUS. Until the mode machine is rebuilt from page 2, the old mode machine still takes the four inputs
   separately and keeps its own ANY STATE paths, and app.py still rejects a command the old machine refuses.
   The simulator (step 5) still uses the old protocol and names.
3. **Kick and Damp machines.**
4. **Charge chart and code:** the three layers above, and the three differences in the appendix.
5. **Simulator:** new arrow tables (`sim/chart_arrows.py`), the existing tests, and the renew / back-to-back /
   same-pass cases above.

## Appendix: old charts vs. code, 2026-12-11

`flowcharts/*-v2.drawio` (last saved 2026-10-25) against `rp2040firmware/`. The split redraws the mode chart, so the
mode items are fixed there, not on the old chart.

**Charge chart**

| Chart | Code |
|---|---|
| ANY STATE `HV >= 220` → Disabled | 225 V (changed 2026-12-11), after 3 readings in a row, via its own Fault Overvoltage state, then Disabled |
| Charged to ~50V → wait 5s → "Too slow to charge" | its own Safe Charge Test Done state (own fault reason), then Disabled |
| ANY STATE "(not disabled or current state)" | also skips the fault states, so a fault always reaches Disabled |

**Mode chart: states in the code with no box**
- Shell Off and its ANY STATE box.
- Set Autokick Mode, Set Damp Mode (the chart goes Command Received → Enable Charging).
- Set Charge Mode (the chart has only "de-arm kick / stop PWM"; nothing sets `mode = MODE_CHARGE`).

**Mode chart: code states doing two boxes (against the one-box-one-state rule)**
- Heartbeat Lost = "Disable Charging, discharge" + "De-arm kick and stop PWM".
- Set Idle Mode, from a command = "de-arm kick / stop PWM" + "Set Idle Mode".
- Kick with PW Assigned (autokick and damp) = itself + "de-arm kick / stop PWM".
- "Arm Kick" + "set mode back to MODE_DAMP" in a damp = Damp's Arm Kick state setting the latched `kick_armed = 1`.
- The damp timeout's "de-arm kick / stop PWM" is Damp Done in the code, which also reports the damp.

**Mode chart: arrows that differ**
- Bank too low in a damp: chart Stop PWM → Enable Charging → Charge Hold; code Stop PWM → Recharge for Kick → wait
  for kick → Charge Hold.
- Heartbeat ANY STATE: the code also skips Start BKBM and Shell Off.
- Kick: the arrow is `done == 0`; the GUARD is the PW 100–5000 µs cap. The code caps the PW when it takes the
  AUTOKICK.
- After the 2 s timeout the code also sets `mode = MODE_CHARGE` and sends ARM_EXPIRED.

**Mode chart: drawing mistakes**
- "kick not armed" and "kick armed" are both on the AUTOKICK → Enable Charging arrow; the Renew kick arrow has no
  label.
- Four arrows start at an empty point inside the Breakbeam box (x 870, y 830) and end at both Arm Kicks, the top "De-arm
  kick and stop PWM" and one "de-arm kick / stop PWM". They are leftovers.
- Assign Kick → wait for kick ends in mid-air; Assign Kick sets a flag, it is not a state change.
- The Renew Damp arrow starts on Command Received but is not attached.
