# Mode machine split: Supervisor, Mode, Kick, Damp

Status 2026-12-12: **design agreed with Henry. Not drawn, not built.** Charts come first (one page per machine in
the mode `.drawio`), then the code, reviewed element by element as before. **Draw from `../chart-checklists/`**: every
box, output and arrow of every page. Where this plan and a checklist differ, the checklist is right.

## Why

The mode machine has about 30 states doing three jobs on one chart: keeping the board safe (battery, heartbeat,
shell, Locked), following the Pi's commands, and running each kick and damp. The split gives each job its own
machine and its own chart page, so each chart fits on a page and every state sets every output.

## What goes where

```
[ ] = state machine   text on an arrow = the signal

[Supervisor]      board + CAN link
     │
     │  ready, abort_kicker, commands
     ▼
  [Mode] ◀──────────────────────────────────────────────────────────────────────────────────────┐
     │                                                                                          │
     ├── chg_stop_mode_ctrl, chg_hold_mode_ctrl ─────────────────▶ [Charge]                     │
     │                                                                                          │
     ├── kick_enable, kick_request_id, abort_kicker_mode_ctrl ───▶ [Kick] ── kick_wants_hold ───┤
     │                                                                                          │
     └── damp_enable, damp_request_id, abort_kicker_mode_ctrl ───▶ [Damp] ── damp_wants_hold ───┘
```

Commands go down one chain: supervisor → mode → charge / kick / damp. **Only the mode machine talks to Charge, Kick
and Damp** (decided 2026-12-12): the supervisor's `ready` and `abort_kicker` go to the mode machine only, which
passes them down in the same loop pass. Kick and Damp ask the mode machine to hold the charger. Messages for the Pi
go up through the supervisor.

| Machine | Owns | Does not own |
|---|---|---|
| **Supervisor** (new) | Safety: battery, heartbeat, shell, Locked → `ready`, `abort_kicker` (to the mode machine). The CAN link: every frame in, every message out. Break-beam and shell readings. | Modes, kicks, damps, the charger |
| **Mode** | Which mode the Pi asked for. Which of Kick / Damp is switched on. Whether charging is wanted (`chg_stop_mode_ctrl`). The charge hold (`chg_hold_mode_ctrl`), when Kick or Damp asks. Passing the supervisor's safety stop down (Not Ready, Abort Kicker). | Deciding what is safe, CAN, the steps of a kick or damp |
| **Kick** | Every step of an AUTOKICK, when it needs a hold (`kick_wants_hold`), its renews | Choosing the mode, the charger |
| **Damp** | Every step of a damp, the kick during a damp, when it needs a hold (`damp_wants_hold`), its renews | Choosing the mode, the charger |
| **Charge** | The charger and the dump, as now | — |

Every machine sets **every one of its outputs in every state**, and writes only its own outputs.

**Run order:** every loop pass runs supervisor → mode → kick → damp → charge. A stop going down reaches every machine
in the same pass, so a battery-loss abort is as fast as now.

## Supervisor

**States:** Wait for Bat, Start BKBM, Ready, Heartbeat Lost, Shell Off, Locked. `ready = 1` only in Ready.

### CAN Receive (a flowchart on the supervisor's page, not states)

Every frame from the Pi, heartbeat included, goes through this path. It runs to the end for each frame. Today it is
app.py's `_poll_can` / `inject_frame`.

```
CAN frame arrives (up to 8 per loop pass)
  └─ valid? (ID, length, PW in range: protocol.decode)
       ├─ no  → reject, tell the Pi (EV_CMD_REJECTED), nothing changes (nothing is de-armed)
       └─ yes → restart the heartbeat timer (any good frame does this)
                 then by kind:
                   CMD_HEARTBEAT          → nothing more (counts missed sequence numbers)
                   CMD_SHELL_CHECK        → set "shell checked?"
                   CMD_MODE / KICK / DAMP → not Ready → reject (NOT_READY, or FAULTED when Locked)
                                            Ready     → hand to the mode machine (one per loop pass, in order)
```

| Frame | Goes to |
|---|---|
| `CMD_MODE` (MODE_IDLE, MODE_CHG) | Mode: the arrow into Idle Mode / Charge Mode |
| `CMD_KICK` (AUTOKICK + PW) | Mode: the arrow into Autokick Mode, or Pass Kick Request |
| `CMD_DAMP` (DAMP + settings) | Mode: the arrow into Damp Mode, or Pass Damp Request |
| `CMD_HEARTBEAT` | Supervisor: restarts the heartbeat timer |
| `CMD_SHELL_CHECK` | Supervisor: shell checked or not. Accepted in every state, so the Pi can always leave Shell Off |

A command rejected while not Ready is not saved. When the board is Ready again the mode machine starts in Idle Mode and the Pi
sends its mode again.

### Heartbeat

The heartbeat is an input, not a state. Any good frame restarts the timer; `heartbeat_ok` = a frame within
`HEARTBEAT_TIMEOUT_MS` (5 s). A heartbeat state would pull the board out of Autokick Mode five times a second.

- Start BKBM → `heartbeat_ok == 1` → Ready
- Ready → `heartbeat_ok == 0` → Heartbeat Lost → Start BKBM

If the bus dies, a cable comes loose or the Pi crashes, no frames arrive, and after 5 s the board dumps.

### Shell

- Shell off → Shell Off straight away, without the Pi. `ready = 0`, so the board dumps. Shell properly on again →
  Start BKBM.
- The Pi decides only **whether the shell is checked** (`CMD_SHELL_CHECK`, e.g. for testing). That choice lasts until
  the board reboots. A lost heartbeat does not undo it: the board dumps anyway, and when the Pi is back it is told the
  check is off (EV_SHELL, c = 0). Built 2026-12-12 (app.py).
- The dump stays on the board because the heartbeat proves the Pi is alive, not that its code acts on a shell-off
  message, and one lost CAN frame would otherwise mean no dump.

### Break-beam

The supervisor reads the beam (the interrupt, `beam_on`, the LED): it is board status, like the shell. **Assign Kick
stays with the kick and damp machines**: the same beam interrupt runs it on both, and only the armed one sets `kick
assigned`. The kick is assigned inside the interrupt, as now. The beam is hardware that Kick and Damp read directly,
so the supervisor still sends them nothing.

### Messages to the Pi

There is one CAN transmitter. The supervisor's CAN code sends what the machines queued every loop pass, and STATUS
every 50 ms (`STATUS_PERIOD_MS`). Each machine decides its own messages:

| Machine | Message |
|---|---|
| Supervisor | break-beam: STATUS `FL_BEAM` |
| Supervisor | shell: STATUS `FL_SHELL`; `EV_SHELL` on every change, on SHELL_CHECK, and when the heartbeat returns |
| Supervisor | heartbeat: `EV_COMMS_LOST`; STATUS `FL_HEARTBEAT_OK` |
| Mode | which mode: the STATUS state byte |
| Kick | `EV_KICK_FIRED`, `EV_ARM_EXPIRED`; STATUS `FL_ARMED` |
| Damp | `EV_DAMP_DONE` |
| Charge | `EV_FAULT`; STATUS `FL_CHARGING`, `FL_DISCHARGING`, the fault byte |

## Mode

No Command Received box and no Wait for Message box. Each mode the Pi can send is a state, the mode machine stays in it until
the Pi sends a different one, and the commands are the arrows:

```
                ┌─ MODE_IDLE ──────────────────▶ Idle Mode
any mode state ─┼─ MODE_CHG ───────────────────▶ Charge Mode
(ANY STATE box) ├─ MODE_AUTOKICK, !pwm_running ─▶ Pass Kick Request ──▶ Autokick Mode
                ├─ MODE_AUTOKICK, pwm_running ──▶ Pass Kick to Damp ──▶ Damp Mode / Damp Hold
                └─ MODE_DAMP ──────────────────▶ Pass Damp Request ──▶ Damp Mode / Damp Hold
abort_kicker == 1 (any state) ──▶ Abort Kicker ── abort_kicker == 0 ──▶ Not Ready
ready == 0 (any state) ──▶ Not Ready ── ready == 1 ──▶ Idle Mode
Autokick Mode ── kick_wants_hold == 1 ──▶ Autokick Hold ── kick_wants_hold == 0 ──▶ Autokick Mode
Damp Mode ──── damp_wants_hold == 1 ──▶ Damp Hold ───── damp_wants_hold == 0 ──▶ Damp Mode
```

- The request counters change **only** in the three Pass boxes. Every AUTOKICK / DAMP goes through one, so the first
  request and every renew are counted the same way, exactly once. (Adding on entry to Autokick Mode would count a
  renew twice, because Pass Kick Request returns to Autokick Mode.)
- `pwm_running` comes from the kicker driver and is only true while the damp machine holds the ball.
- Dumping because the Pi asked is Idle Mode, a state like the others.

**Outputs, every state:**

| Mode state | `chg_stop_mode_ctrl` | `chg_hold_mode_ctrl` | `kick_enable` | `damp_enable` | `abort_kicker_mode_ctrl` | Counter |
|---|---|---|---|---|---|---|
| Abort Kicker | 1 (stop + dump) | 0 | 0 | 0 | 1 (cut the pulse) | — |
| Not Ready | 1 (stop + dump) | 0 | 0 | 0 | 0 | — |
| Idle Mode | 1 (stop + dump) | 0 | 0 | 0 | 0 | — |
| Charge Mode | 0 (charging wanted) | 0 | 0 | 0 | 0 | — |
| Pass Kick Request | 0 | 0 | 1 | 0 | 0 | `kick_request_id` + 1 |
| Autokick Mode | 0 | 0 | 1 | 0 | 0 | — |
| Autokick Hold | 0 | 1 (held) | 1 | 0 | 0 | — |
| Pass Damp Request | 0 | 1 (held) | 0 | 1 | 0 | `damp_request_id` + 1 |
| Damp Mode | 0 | 0 | 0 | 1 | 0 | — |
| Damp Hold | 0 | 1 (held) | 0 | 1 | 0 | — |
| Pass Kick to Damp | 0 | 1 (held) | 0 | 1 | 0 | `damp_kick_request_id` + 1 |

Abort Kicker (battery gone, shell off, Locked) cuts a pulse in flight; Not Ready (heartbeat lost, waiting for the
Pi) lets it finish. Both stop and dump the charger, in the same loop pass as the supervisor's stop.

The mode machine gets no "done" back. It stays in Autokick Mode / Damp Mode until a different mode arrives; the kick or damp
machine going back to Ready means "nothing armed, charging".

## How the mode machine talks to Kick and Damp

Henry's requirements: **renews keep working**, and **after a kick the kick machine takes the next request at once
and never loses one.** A start / done handshake loses a request that arrives while the machine waits in Done, so it
is not used. Two signals are used instead:

- **Enable:** `kick_enable = 1` only in Autokick Mode and Pass Kick Request; `damp_enable = 1` only in the three Damp
  states. Kick and Damp each have one ANY STATE box: `enable == 0` → **Cancel** (de-arm, stop PWM, wants hold = 0) → Ready.
  This covers IDLE / CHG commands, a switch to the other machine, and Not Ready.
- **Request counter:** the mode machine adds 1 to `kick_request_id` for every AUTOKICK and stores the newest PW with it. The
  kick machine stores `kick_taken_id`, the last one it acted on. New request = the two differ. Each counter has one
  author, nothing is ever cleared, and a request stays new until the kick machine takes it, whatever state it is in.
  Damp works the same with `damp_request_id` and `damp_kick_request_id`.

The kick and damp machines check "new request" **before** their own arrows, as the code does now.

## Kick machine

**States:** Ready, Take Kick Request, Wait for Spacing, Arm Kick, Wait for Kick, Renew Kick, Charge Hold, Kick with
PW Assigned, Kick Timed Out, Cancel, Abort. Full list: `../chart-checklists/3-kick.md`.

| In state | New request | Goes to |
|---|---|---|
| Ready (nothing armed, e.g. just after a kick) | a new kick | Take Kick Request → Wait for Spacing → Arm Kick → Wait for Kick |
| Wait for Spacing (not armed yet) | newest PW, 2 s timer restarts | Take Kick Request → Wait for Spacing |
| Wait for Kick, Charge Hold (armed) | renew (element 23) | Renew Kick → Wait for Kick |

- Take Kick Request (`armed = 0`) and Renew Kick (`armed = 1`) are two boxes, so each sets `armed` the same way
  every time.
- The 500 ms spacing counts from the last pulse of **any** machine; the kicker driver keeps that time.
- **After a kick:** Kick with PW Assigned → Ready. No Done state. A request that arrived during the fire is taken on
  the next pass. The 500 ms spacing (`KICK_MIN_INTERVAL_MS`) gates the **arm**, so back-to-back requests never make
  an oversized kick (KCK-2).
- **A repeat AUTOKICK in the same pass as the fire** is taken first, as a renew: one kick with the newest PW, a few ms
  later. Never a second kick. Same as today.
- Wait for Kick → 2 s with no ball → Kick Timed Out (de-arm, EV_ARM_EXPIRED) → Ready.

## Damp machine

**States:** Ready, Take Damp Request, Wait for Spacing and HV, Charge Hold, Initial Kick, Start Damping PWM, Wait,
HV Adjustment, Set Duty, Renew Damp, Arm Kick in Damp, Kick with PW Assigned, Stop PWM, Recharge for Kick, Kick Charge
Hold, Kick after Recharge, Damp Done, Cancel, Abort. One state per chart box. Full list:
`../chart-checklists/4-damp.md`.

- Kick with PW Assigned (replaces the running PWM) and Kick after Recharge (PWM already off) are two boxes, because
  they send different kicker actions.
- In the damp machine `armed` is a latched flag, like `kick_assigned`: set by Arm Kick in Damp, cleared by every box
  leaving the hold, untouched by the loop boxes, so a queued kick survives the duty updates and renews.

- DAMP while the PWM runs → Renew Damp → Wait (element 17).
- DAMP while in Ready (the last damp ended) → a full new damp with an Initial Kick.
- AUTOKICK while holding → Arm Kick in Damp → Wait; the beam assigns the kick, Wait → Kick with PW Assigned → Ready
  (elements 18–20).
- Wait → timeout or `DAMP_MAX_TOTAL_MS` → Damp Done (stop PWM, de-arm, EV_DAMP_DONE) → Ready.
- Bank too low for the assigned kick: Stop PWM → 50 ms → Recharge for Kick → `HV >= 100` → Kick Charge Hold → Kick
  after Recharge → Ready.

## Who switches the charger

Only the mode machine talks to the charge machine, with two flags:

| Flag | Set to 1 by the mode state | Effect |
|---|---|---|
| `chg_stop_mode_ctrl` | Idle Mode (the Pi asked), Not Ready and Abort Kicker (the supervisor's safety stop) | 1 = stop and dump |
| `chg_hold_mode_ctrl` | Autokick Hold, Damp Hold, the two damp Pass boxes (Kick / Damp asked) | 1 = stop, keep the caps charged |

- The charge machine charges only when `chg_stop_mode_ctrl == 0` and `chg_hold_mode_ctrl == 0`.
- The supervisor's safety stop (`ready == 0`, `abort_kicker == 1`) reaches the charge machine through the mode
  machine's Not Ready / Abort Kicker in the **same loop pass** (run order supervisor → mode → … → charge), so it is
  as fast as a direct line. Decided 2026-12-12: no supervisor line straight to Charge, Kick or Damp.
- A hold only stops the charger. It never starts charging and never dumps (the veto rule of `chg_hold_mode_ctrl`).
- Charging goes on and off inside a kick or damp. The kick / damp machine asks with `kick_wants_hold` /
  `damp_wants_hold`, set in each of its states; the mode machine holds in its own **Autokick Hold** / **Damp Hold** box, so
  its outputs still follow its own state. Decided 2026-12-12: Kick and Damp no longer write a charge flag (they did
  in an earlier version of this plan), so only one machine controls charging.
- **Delay:** the mode machine runs before Kick and Damp, so it sees a request one loop pass late. The charger is still on in
  that pass, so no HV is lost; the time between the charger stopping and the kick is one pass, as before. Every fire
  GUARD waits for `CHARGE low`, so a kick never fires before the hold is real.
- Pass Damp Request and Pass Kick to Damp hold (1), so a renew during a damp never drops the hold. Pass Kick Request
  does not (0): a renew in the kick's Charge Hold drops the kick's own request anyway (about three passes; New
  Charge holds CHARGE low for 50 ms, so the charger can't start).

**Damp:**

| Damp state | `damp_wants_hold` |
|---|---|
| Ready, Wait for Spacing and HV, Recharge for Kick, Damp Done, Cancel | 0: charging |
| Charge Hold, Initial Kick, Start Damping PWM, Wait, HV Adjustment, Set Duty, Renew Damp, Arm Kick in Damp, Stop PWM, Kick Charge Hold, Kick with PW Assigned | 1: hold |

**Kick:**

| Kick state | `kick_wants_hold` |
|---|---|
| Ready, Wait for Spacing, Arm Kick, Wait for Kick, Renew Kick, Kick Timed Out, Cancel | 0: charging |
| Charge Hold, Kick with PW Assigned | 1: hold |

**Charge chart changes:**
- the hold arrow keeps `chg_hold_mode_ctrl` (now written by the mode machine only);
- no new input: the Inhibited arrow stays `chg_stop_mode_ctrl == 1`. The charger can't start before the Pi is there,
  because the mode machine sits in Not Ready (`chg_stop_mode_ctrl = 1`) until then;
- `chg_ok == 1` is dropped from the start / restart labels, because `chg_stop_mode_ctrl == 0` already means a battery
  (details: `../chart-checklists/5-charge.md`).

## Not decided yet (my recommendation for each)

1. **Cut the kick pulse or let it finish, when stopped. Decided 2026-12-12.** Today battery loss, shell off and
   Locked cut a pulse in flight; an IDLE / CHG command and a lost heartbeat let it finish. `enable = 0` can't tell
   these apart. The supervisor sets `abort_kicker = 1` in Wait for Bat, Shell Off and Locked, **to the mode machine
   only**. The mode machine goes to **Abort Kicker** and sets `abort_kicker_mode_ctrl = 1`; Kick and Damp read that:
   → **Abort** (cut the pulse, de-arm, wants hold = 0) → Ready. `enable == 0` → Cancel (stop PWM, a pulse finishes).
   Same loop pass as a direct line, and it keeps the one chain.
2. **The mode after the 2 s arm timeout.** Today it becomes MODE_CHG. **Recommendation:** the mode machine stays in Autokick
   Mode. The kick machine back in Ready already means "charging, nothing armed", EV_ARM_EXPIRED tells the Pi, and a
   kick machine changing the mode machine's mode would send a command up instead of down (a hold request only moves the
   mode machine between Autokick Mode and Autokick Hold).
3. **The STATUS state byte** (STATUS is already the full 8 CAN bytes). **Recommendation:** number every machine's
   states in its own range in one byte (supervisor 0–15, mode 16–31, kick 32–63, damp 64–95) and report the active
   one: the supervisor's state when not Ready, else the running kick / damp state, else the mode machine's. The Pi reads the
   range to know the machine. Needs a Pi-side change.
4. **A break-beam event (`EV_BEAM`) on every change.** **Recommendation:** no. The kick is assigned on the board, not
   by the Pi, so the 20 Hz STATUS flag is fast enough for the Pi's decisions, and a flickering beam would flood the
   bus.

## Order of work

1. **Charts:** one page per machine in the mode `.drawio` (Supervisor with CAN Receive, Mode, Kick, Damp), using the
   existing boxes. Map the review docs' element numbers to the new boxes in a table here.
2. **Supervisor:** takes the five ANY STATE paths, Heartbeat Lost, Shell Off and Locked out of the mode machine.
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
- Set Charge Mode (the chart has only "de-arm kick / stop PWM"; nothing sets `mode = MODE_CHG`).

**Mode chart: code states doing two boxes (against the one-box-one-state rule)**
- Heartbeat Lost = "Disable Charging, discharge" + "De-arm kick and stop PWM".
- Set Idle Mode, from a command = "de-arm kick / stop PWM" + "Set Idle Mode".
- Kick with PW Assigned (autokick and damp) = itself + "de-arm kick / stop PWM".
- Arm Kick in Damp = "Arm Kick" + "set mode back to MODE_DAMP" (the second does nothing).
- The damp timeout's "de-arm kick / stop PWM" is Damp Done in the code, which also reports the damp.

**Mode chart: arrows that differ**
- Bank too low in a damp: chart Stop PWM → Enable Charging → Charge Hold; code Stop PWM → Recharge for Kick → wait
  for kick → Charge Hold.
- Heartbeat ANY STATE: the code also skips Start BKBM and Shell Off.
- Kick GUARD: the chart lists PW 100–5000 µs; the code checks PW at decode, and its GUARD is "charger off and kicker
  free".
- After the 2 s timeout the code also sets `mode = MODE_CHG` and sends ARM_EXPIRED.

**Mode chart: drawing mistakes**
- "kick not armed" and "kick armed" are both on the AUTOKICK → Enable Charging arrow; the Renew kick arrow has no
  label.
- Four arrows start at an empty point inside the Breakbeam box (x 870, y 830) and end at both Arm Kicks, the top "De-arm
  kick and stop PWM" and one "de-arm kick / stop PWM". They are leftovers.
- Assign Kick → wait for kick ends in mid-air; Assign Kick sets a flag, it is not a state change.
- The Renew Damp arrow starts on Command Received but is not attached.
