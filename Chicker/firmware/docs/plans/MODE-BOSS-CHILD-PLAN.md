# Mode machine split: Supervisor, Mode (boss), Kick, Damp

Status 2026-12-12: **design agreed with Henry. Not drawn, not built.** Charts come first (one page per machine in
the mode `.drawio`), then the code, reviewed element by element as before. **Draw from `../chart-checklists/`**: every
box, output and arrow of every page. Where this plan and a checklist differ, the checklist is right.

## Why

The mode machine has about 30 states doing three jobs on one chart: keeping the board safe (battery, heartbeat,
shell, Locked), following the Pi's commands, and running each kick and damp. The split gives each job its own
machine and its own chart page, so each chart fits on a page and every state sets every output.

## What goes where

```
Supervisor        board + CAN link
  │  ready ─────────────────────────────────────────────▶ Charge machine
  └─ ready, commands ─▶ Mode (boss)                     ▲
                          ├─ kick_enable, kick_request_id ─▶ Kick machine ─ chg_hold_kick_ctrl ─┤
                          ├─ damp_enable, damp_request_id ─▶ Damp machine ─ chg_hold_damp_ctrl ─┤
                          └─ chg_stop_mode_ctrl ────────────────────────────────────────────────┘
```

Commands go down: supervisor → boss → kick / damp machine. Messages for the Pi go up through the supervisor.

| Machine | Owns | Does not own |
|---|---|---|
| **Supervisor** (new) | Safety: battery, heartbeat, shell, Locked → `ready`. The CAN link: every frame in, every message out. Break-beam and shell readings. | Modes, kicks, damps |
| **Mode (boss)** | Which mode the Pi asked for. Which of Kick / Damp is switched on. Whether the Pi wants charging (`chg_stop_mode_ctrl`). | Safety, CAN, the steps of a kick or damp |
| **Kick** | Every step of an AUTOKICK, its charge hold, its renews | Choosing the mode |
| **Damp** | Every step of a damp, the kick during a damp, its charge hold, its renews | Choosing the mode |
| **Charge** | The charger and the dump, as now | — |

Every machine sets **every one of its outputs in every state**, and writes only its own outputs.

**Run order:** every loop pass runs supervisor → boss → kick → damp → charge. A stop going down reaches every machine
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
                                            Ready     → hand to the boss (one per loop pass, in order)
```

| Frame | Goes to |
|---|---|
| `CMD_MODE` (MODE_IDLE, MODE_CHG) | Boss: the arrow into Idle Mode / Charge Mode |
| `CMD_KICK` (AUTOKICK + PW) | Boss: the arrow into Autokick Mode, or Pass Kick Request |
| `CMD_DAMP` (DAMP + settings) | Boss: the arrow into Damp Mode, or Pass Damp Request |
| `CMD_HEARTBEAT` | Supervisor: restarts the heartbeat timer |
| `CMD_SHELL_CHECK` | Supervisor: shell checked or not. Accepted in every state, so the Pi can always leave Shell Off |

A command rejected while not Ready is not saved. When the board is Ready again the boss starts in Idle Mode and the Pi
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
stays with the kick and damp machines**: the interrupt hands `beam_on` to both, and only the armed one sets `kick
assigned`. The kick is assigned inside the interrupt, as now.

### Messages to the Pi

There is one CAN transmitter. The supervisor's CAN code sends what the machines queued every loop pass, and STATUS
every 50 ms (`STATUS_PERIOD_MS`). Each machine decides its own messages:

| Machine | Message |
|---|---|
| Supervisor | break-beam: STATUS `FL_BEAM` |
| Supervisor | shell: STATUS `FL_SHELL`; `EV_SHELL` on every change, on SHELL_CHECK, and when the heartbeat returns |
| Supervisor | heartbeat: `EV_COMMS_LOST`; STATUS `FL_HEARTBEAT_OK` |
| Boss | which mode: the STATUS state byte |
| Kick | `EV_KICK_FIRED`, `EV_ARM_EXPIRED`; STATUS `FL_ARMED` |
| Damp | `EV_DAMP_DONE` |
| Charge | `EV_FAULT`; STATUS `FL_CHARGING`, `FL_DISCHARGING`, the fault byte |

## Mode (boss)

No Command Received box and no Wait for Message box. Each mode the Pi can send is a state, the boss stays in it until
the Pi sends a different one, and the commands are the arrows:

```
                ┌─ MODE_IDLE ──────────────────▶ Idle Mode
any mode state ─┼─ MODE_CHG ───────────────────▶ Charge Mode
(ANY STATE box) ├─ MODE_AUTOKICK, !pwm_running ─▶ Pass Kick Request ──▶ Autokick Mode
                ├─ MODE_AUTOKICK, pwm_running ──▶ Pass Kick to Damp ──▶ Damp Mode
                └─ MODE_DAMP ──────────────────▶ Pass Damp Request ──▶ Damp Mode
ready == 0 (any state) ──▶ Not Ready ── ready == 1 ──▶ Idle Mode
```

- The request counters change **only** in the three Pass boxes. Every AUTOKICK / DAMP goes through one, so the first
  request and every renew are counted the same way, exactly once. (Adding on entry to Autokick Mode would count a
  renew twice, because Pass Kick Request returns to Autokick Mode.)
- `pwm_running` comes from the kicker driver and is only true while the damp machine holds the ball.
- Dumping because the Pi asked is Idle Mode, a state like the others.

**Outputs, every state:**

| Boss state | `chg_stop_mode_ctrl` | `kick_enable` | `damp_enable` | Counter |
|---|---|---|---|---|
| Not Ready | 1 (stop + dump) | 0 | 0 | — |
| Idle Mode | 1 (stop + dump) | 0 | 0 | — |
| Charge Mode | 0 (charging wanted) | 0 | 0 | — |
| Pass Kick Request | 0 | 1 | 0 | `kick_request_id` + 1 |
| Autokick Mode | 0 | 1 | 0 | — |
| Pass Damp Request | 0 | 0 | 1 | `damp_request_id` + 1 |
| Damp Mode | 0 | 0 | 1 | — |
| Pass Kick to Damp | 0 | 0 | 1 | `damp_kick_request_id` + 1 |

The boss gets no "done" back. It stays in Autokick Mode / Damp Mode until a different mode arrives; the kick or damp
machine going back to Ready means "nothing armed, charging".

## How the boss talks to Kick and Damp

Henry's requirements: **renews keep working**, and **after a kick the kick machine takes the next request at once
and never loses one.** A start / done handshake loses a request that arrives while the machine waits in Done, so it
is not used. Two signals are used instead:

- **Enable:** `kick_enable = 1` only in Autokick Mode and Pass Kick Request; `damp_enable = 1` only in the three Damp
  states. Kick and Damp each have one ANY STATE box: `enable == 0` → **Cancel** (de-arm, stop PWM, hold = 0) → Ready.
  This covers IDLE / CHG commands, a switch to the other machine, and Not Ready.
- **Request counter:** the boss adds 1 to `kick_request_id` for every AUTOKICK and stores the newest PW with it. The
  kick machine stores `kick_taken_id`, the last one it acted on. New request = the two differ. Each counter has one
  author, nothing is ever cleared, and a request stays new until the kick machine takes it, whatever state it is in.
  Damp works the same with `damp_request_id` and `damp_kick_request_id`.

The kick and damp machines check "new request" **before** their own arrows, as the code does now.

## Kick machine

**States:** Ready, Take Kick Request, Wait for Spacing, Arm Kick, Wait for Kick, Renew Kick, Charge Hold, Kick with
PW Assigned, Kick Timed Out, Cancel, Abort (decision 1). Full list: `../chart-checklists/3-kick.md`.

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
Hold, Kick after Recharge, Damp Done, Cancel, Abort (decision 1). One state per chart box. Full list:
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

Three layers, one owner each:

| Layer | Owner | Signal | Effect |
|---|---|---|---|
| Safe? | Supervisor | `ready` | 0 = stop and dump |
| Wanted? | Boss | `chg_stop_mode_ctrl` | 1 = stop and dump |
| Right now? | Kick / Damp | `chg_hold_kick_ctrl`, `chg_hold_damp_ctrl` | 1 = stop, keep the caps charged |

- The charge machine charges only when `ready == 1`, `chg_stop_mode_ctrl == 0`, and both holds are 0.
- `ready` goes **straight** to the charge machine, so a safety stop never depends on the boss.
- A hold only stops the charger. It never starts charging and never dumps (the veto rule of `chg_hold_mode_ctrl`).
- Charging goes on and off inside a kick or damp, so the machine running it owns its hold, and each of its states
  sets it. This replaces `chg_hold_mode_ctrl` (decided 2026-12-12; the boss writing one hold flag for both was
  rejected because its output would then follow another machine instead of its own state).

**Damp:**

| Damp state | `chg_hold_damp_ctrl` |
|---|---|
| Ready, Wait for Spacing and HV, Recharge for Kick, Damp Done, Cancel | 0: charging |
| Charge Hold, Initial Kick, Start Damping PWM, Wait, HV Adjustment, Set Duty, Renew Damp, Arm Kick in Damp, Stop PWM, Kick Charge Hold, Kick with PW Assigned | 1: held |

**Kick:**

| Kick state | `chg_hold_kick_ctrl` |
|---|---|
| Ready, Wait for Spacing, Arm Kick, Wait for Kick, Renew Kick, Kick Timed Out, Cancel | 0: charging |
| Charge Hold, Kick with PW Assigned | 1: held |

**Charge chart changes:**
- the hold arrow reads `chg_hold_kick_ctrl` and `chg_hold_damp_ctrl` (in place of `chg_hold_mode_ctrl`);
- the Inhibited arrow becomes `ready == 0 || chg_stop_mode_ctrl == 1`;
- Wait for Bat → Startup also needs `ready == 1`, so the charger does not start before the Pi is there.

## Not decided yet (my recommendation for each)

1. **Cut the kick pulse or let it finish, when stopped.** Today battery loss, shell off and Locked cut a pulse in
   flight; an IDLE / CHG command and a lost heartbeat let it finish. `enable = 0` can't tell these apart.
   **Recommendation:** a supervisor output `abort_kicker = 1` in Wait for Bat, Shell Off and Locked, read directly
   by Kick and Damp: `abort_kicker == 1` → **Abort** (cut the pulse, de-arm, hold = 0) → Ready; `enable == 0` →
   Cancel (stop PWM, a pulse finishes). Safety comes straight from the supervisor, like `ready`.
2. **The mode after the 2 s arm timeout.** Today it becomes MODE_CHG. **Recommendation:** the boss stays in Autokick
   Mode. The kick machine back in Ready already means "charging, nothing armed", EV_ARM_EXPIRED tells the Pi, and a
   kick machine changing the boss's state would send a signal up instead of down.
3. **The STATUS state byte** (STATUS is already the full 8 CAN bytes). **Recommendation:** number every machine's
   states in its own range in one byte (supervisor 0–15, boss 16–31, kick 32–63, damp 64–95) and report the active
   one: the supervisor's state when not Ready, else the running kick / damp state, else the boss's. The Pi reads the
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
