# Session notes

Where we left off, so the next session starts here.

## 2026-12-22: every scenario on the board, no battery

State at the end of the session: `bench/onboard/scenarios.py` went from 22 to 44 scenarios (uncommitted), run on the
board (COM7, USB only, battery unplugged) at the real timings: **203 checks, 1 failed** (a wrong expectation in the
test, C10 below). Nothing in `rp2040firmware/` changed.

How to run it again, from `Chicker/firmware` (Thonny closed, no backup needed):

```
python bench/upload.py --port COM7
mpremote connect COM7 soft-reset + exec "import sys; sys.path.insert(0, '/onboard'); import scenarios; scenarios.run_all(False)"
```

What the 44 scenarios now cover:

* Every arrow of the mode machine (measured on the board), every state and fault of the charge machine, the safe_chg
  branch included.
* Every power-stage fault, with the read-back faked (a broken line can't be made on the bench): CHARGE and ~DISCHARGE
  read-back, charge + dump together, fire while charging, driver self-test, no pulse / stuck high after a fire,
  pulse / stuck high after a stop, stuck high at rest. Each one: the right EV_FAULT, `power_disabled` latched, the
  real CHARGE, ~DISCHARGE and kicker pins safe, the loop still running and refusing commands (no crash).
* Ready lost mid-action (battery during a hold, shell while armed), sheet switches (CHARGE during a hold, DAMP while
  armed, AUTOKICK from Idle), the kick width cap, reed unplugged, bad value / unused ID / repeat rejects, the old
  0x2AA frame, the battery window and hysteresis, the CAN init fault.

Not covered, on purpose:

* F_CRASH: `main.py`'s crash path never hands back to the test. By hand: Stop in Thonny while `main.py` runs, the
  pins go safe and the code blinks.
* REJ_UNHANDLED: only a broken decoder can reach it.
* The real KICK and CHIP pins: the scope (BOARD-TEST-PLAN step 6).
* The ANY STATE arrows from every state: tested from a few states each.

### Waiting for Henry's yes

**C10, `scenario_autokick_from_idle`** (the one failure). Straight after boot, Idle leaves the charge machine in Wait
for Bat, not Inhibited (it only reaches Inhibited after charging once). Dumping either way, the rest of the scenario
passed. Change:

```python
# before
    bench.wait_until_ready()
    bench.check_state("charge", "Inhibited")
# after
    bench.wait_until_ready()

    # never charged since boot, so Idle leaves it in Wait for Bat (dumping)
    bench.check_state("charge", "WaitForBat")
```

### To draw

**1. `power-stage.png`: check the KICK / CHIP pin against what was commanded, not against the driver** (proposed
2026-12-22, replaces the "pick the code from what is pending" idea, rejected as a bandaid).

Why: every pin check is gated on `driver_idle` (Driver Checks, Not Proven), the driver's own word, which can't be
trusted. A hung driver hides a stuck pin, a glitch pulse at rest goes unseen (at rest only `pin_high` is read), and
a stuck pin after a fire or stop is reported as `F_STUCK_HIGH_AT_REST` (the driver is idle long before the 10 ms
checks; `scenario_stuck_high_after_stop` gets code 16 on the board, `F_STUCK_HIGH_AFTER_STOP` is never sent).
The new checks use only the power stage's own record of what it commanded and the pin (Board Pin Checks, Proven).

**Kick/Chip Action, keep:** Start → `power_disabled?` (True → force safe) → `selftest_ok?` (False →
`F_DRIVER_SELFTEST`). The self-test can only stop the board, never let something through.

**Kick/Chip Action, remove** (everything between `selftest_ok?` True and `action?`):

* `pulse_pending && time since fire_time > 10ms?`, `(pulse_pending = 0)`, `pulse_rise_seen?` →
  `F_NO_PULSE_AFTER_FIRE`, `pulse_fall_seen?` → `F_STUCK_HIGH_AFTER_FIRE` and its `power_disabled = 1`.
* `stop_pending && time since stop_time > 10ms?`, `(stop_pending = 0)`, `pulse_rise_seen?` → `F_PULSE_AFTER_STOP`,
  `pin_high?` → `F_STUCK_HIGH_AFTER_STOP` and their `power_disabled = 1`.
* `driver_idle && pin_high?` → `F_STUCK_HIGH_AT_REST` and its `power_disabled = 1`.

**Kick/Chip Action, in their place,** three checks in this order (each `power_disabled = 1` goes to force safe as now):

```
firing && now > fire_end_time?
   True  -> (firing = 0) -> pulse_rise_seen?
                               False -> event = EV_FAULT (F_NO_PULSE_AFTER_FIRE) -> power_disabled = 1
                               True  -> pulse_rise_reset = 1 -> next check
   False -> next check

holding && now > hold_end_time?
   True  -> (holding = 0) -> pulse_rise_reset = 1 -> next check
   False -> next check

!firing && !holding?                    (nothing commanded, so the pin must be quiet)
   True  -> pin_high?
               True  -> event = EV_FAULT (F_STUCK_HIGH) -> power_disabled = 1
               False -> pulse_rise_seen?
                           True  -> event = EV_FAULT (F_UNEXPECTED_PULSE) -> power_disabled = 1
                           False -> action?
   False -> action?
```

**`action?` branches:**

* fire PW: unchanged up to `{driver} = action`; the last box `(pulse_pending = 1, stop_pending = 0, fire_time = now)`
  becomes `(firing = 1, fire_end_time = now + PW + margin)`.
* start PWM: `(pwm_started = 1)` goes. `charge_on?` as now, then the latch reset → `{driver} = action` →
  `(firing = 1, fire_end_time = now + one PWM period + margin, holding = 1, hold_end_time = now + duration + one
  segment)`. The firing part keeps today's "did the hold start pulsing" check.
* renew PWM (new branch, today it falls into "else"): `{driver} = action` → `(hold_end_time = now + duration + one
  segment)` → End.
* stop PWM: `{driver} = action` → `holding?`: True → `(holding = 0)` → `pulse_rise_reset = 1` → End; False → End.
  This replaces `pwm_started?` and `(pulse_pending = 0, stop_pending = 1, stop_time = now, pwm_started = 0)`. No 10 ms
  wait: the next pass's third check judges the pin. A kick pulse in flight when a stop comes is covered by its firing
  window.
* else (none, set duty): unchanged.

**Pins, Conditions box:** in `chg_allowed`, `kicker_idle && chipper_idle` becomes `!firing && !holding` for both
drivers. A pin left high is already a fault earlier in the same pass, so "pin low" isn't needed there.

**Header and notes:** INPUTS loses `kicker_idle`, `chipper_idle` (Driver Checks keeps the self-tests) and
`pulse_fall_seen` (nothing reads it); OUTPUTS loses `pulse_fall_reset`. The Kick/Chip Action note loses
`driver_idle = kicker_idle / chipper_idle` and says `firing`, `fire_end_time`, `holding`, `hold_end_time` are per
driver. New constants: `margin` (~1 ms, bench number) and `one segment` (25 ms, the PWM segment).

What it gives: one check per fault. A stuck pin is always `F_STUCK_HIGH` (after a fire, a stop or at rest); a pulse
with nothing commanded is always `F_UNEXPECTED_PULSE`, glitches at rest included (not caught today); a hung driver is
caught by what it does to the pin (left high, pulsing by itself) or, dead with the pin low (safe, no energy), at the
next fire as `F_NO_PULSE_AFTER_FIRE`. As fast as today: the next pass after the pulse is due to end.

Once drawn (not before): `power_stage.py`, `power_stage.c`, the fault numbers (12 kept, 14 → `UNEXPECTED_PULSE`,
16 → `STUCK_HIGH`, 13 and 15 retired, team item T-4), and the kicker-pin scenarios (a real high pin for the stuck
cases, a new glitch-at-rest scenario). `loop.py`'s garbage-collection timing still reads `pwm_running`, not a safety
check.

**2. `sensors.png`, the shell box: unplugging the reed drops Ready** (measured 2026-12-22). The reed reads 0 V (on),
1.65 V (off) or 3.3 V (unplugged). Unplugged, the 500 ms average climbs through the 1.2-2.5 V "off" band: on the
board the reading was "off" for 523 ms before "disconnected", and the board went Not Ready (bank dumped, kick
disarmed). Plugging it back in does the same on the way down. A false "off" costs a kick, so it must not happen.
The fix: 3.3 V samples carry no on/off information, so they never enter the average.

* Each 10 ms sample: raw >= 2.5 V counts as a disconnected sample and is left out of the average; under 2.5 V resets
  that count and goes into the average as now.
* 5 disconnected samples in a row = "disconnected"; otherwise the average decides on / off with today's thresholds.
* Unplugged with the shell on: the average stays near 0 V, the reading goes straight from on to disconnected. Plugged
  back in: the average carries on from where it was, nothing restarts, no blip. A loose connector chattering between
  0 V and 3.3 V leaves the average alone.
* No new false "on": a shell taken off while the reed was unplugged reads "off" ~0.65 s after the reconnect, the same
  delay as taking it off normally. Vibration is filtered exactly as now (a bouncing reed only gives 0 V and 1.65 V).
* The 2.5 V and the 5 samples are bench numbers: one shake test before they are final.
* Once drawn: `sensors.py` and the C port, and `scenario_shell_disconnected` turns its "info" line into a check
  (no Not Ready on the way).

### Open, not urgent

* **The three `raise`s in `kicker.py`** (lines 54, 62, 72: clock not whole MHz, kick width, damp frequency) still end in
  F_CRASH. Renew Command caps width and frequency first, so they shouldn't fire. Latching a power-stage fault instead
  is a small chart change, if wanted.
* **Loop headroom.** Slowest pass ~21.5 ms in every scenario (2026-12-14: 14-17 ms), average ~2.65 ms (was ~2.1 ms),
  one pass of 26.3 ms (`scenario_driver_selftest`, no damp running). Inside the 25 ms PWM queue, no underruns, but
  little room: find what grew before a real damp.

## 2026-12-20: fault instead of crash, cancelling a kick during a damp

State at the end of the session: **drawn by Henry and coded** (Python and the C port, uncommitted). C tests:
138 checks, 0 failed, including a new one that fails without C1. Not run on the board.

Coded from the charts:

* `mode-sm.png`, C1: Renew Command's DAMP clears `new_kick_request` (`mode_sm.py`, `mode_sm.c`). C2: the
  `new_kick_request = 0` added to Not Ready, Idle and Charge earlier in the session are back out (chart only).
* `power-stage.png`: `crash_pending` → `power_disabled` (latched until a reboot, to the supervisor). The Crash Check,
  `PowerStageError` and the raise are gone; `run_actions` now clears the event and takes the HV each pass. Force safe
  runs every pass while disabled (`kicker.shutdown()` repeats are harmless: already locked out, pin re-driven low).
* `supervisor.png`: `update_ready` takes `power_disabled`.
* Not on a chart: `loop.py` blinks the fault code with the lit pause for `power_disabled` too; `main.py` only crashes
  on a Python exception (F_CRASH). Comments, `CHANGES-v2.md`, `BOARD-TEST-PLAN.md` (an injected power-stage fault in
  Session 1's safety paths), the C README, the bench profile list and `sim/tests/test_l4_power_stage.py` follow.

Left on the charts:

* `mode-sm.png`: the note under the Kick Mode Connector is answered by C1, remove it.
* `power-stage.png`: the "faulted state not a firmware crash" note is answered, remove it. `power_disabled` is
  missing from the OUTPUTS list (e.g. "1 = a fault, everything forced safe; latched until reboot (to [Supervisor])").

### Also from the 2026-12-20 meeting

* **Rust, probably, merged with our charts.** The team is probably moving the firmware to Rust: Steven Guido has
  `origin/rust-firmware` (last commits 2026-07-12: a built-in bring-up self-test, first hardware PASS, a runtime
  charge ceiling, CHIP gated behind `config::CHIP_INSTALLED`). Not final. Steven's branch doesn't replace ours: the two
  are merged, and the flowcharts stay the design. The state machines come from the charts; what Steven's branch has
  that the charts don't (self-test, charge ceiling, CHIP gate, flashing) is weighed piece by piece and drawn on a
  chart if it stays. Until Rust is final, the C port (`rp2040firmware_c/`) stays in step with the charts but gets no
  new parts. Next: compare Steven's branch with the charts, part by part: what it has that the charts don't, and
  which chart rules it is missing.
* **Kick calibration, TIGERs method.** Henry talked to TIGERs people on Discord. GitHub Copilot drafted
  `to-test/kick-speed-calibration/BALL-CALIBRATION-FIT-PLAN.md` on 2026-12-19 from their 2026 TDP (section 2.3, PDF
  in the same folder, both untracked). It adds a fit of the whole vision track per kick, beside the endpoint-timing
  fit (`kick_calibration_fit.py`). Rewritten by Claude on 2026-12-20 after checking it against the paper: what
  TIGERs do (CMA-ES, average of kept kicks, 2σ drop, diagonal kicks, in-match median of 31), `k_switch` fitted (the
  paper puts it at 0.58–0.71; Rustware's 0.685 is high), and how it merges: **the launch speed comes from the
  track fit**, so it no longer depends on the Pi clocks or the kick offset; "Timing a pass" becomes the check.
  Merge agreed and applied on 2026-12-20 to `AI-SIDE-CHART-PLAN.md`, `KICK-SPEED-TABLE.md`, `BALL-MODEL.md` (list in
  the plan's "What changed where"). The track file already keeps every vision frame of the test.
* **The autoref is out** (decided 2026-12-20, `AUTOREF-KICK-SPEED-NOTES.md`). Andre (TIGERs) on Discord: the TIGERs
  autoref fits the same model with the slow-downs fixed at vision's broadcast numbers, so its `vel` can't calibrate
  them. Andre also said TIGERs fit speed samples (the positions differentiated); our plan fits positions (less
  noise) plus the chicker's fire time as a weighted pull on the launch time, and tries the speed samples on the
  simulator. Still to build: the track fitter and its simulator test.

### 1. Fault instead of crash (reviewers' request)

**Before 2026-12-20.** Any power-stage fault (codes 11-19) set `crash_pending`. The next pass's Crash Check raised
`PowerStageError`, and `main.py` forced every pin safe and blinked the code until a power cycle. Any other Python
exception still does the same with F_CRASH (6). Once crashed, STATUS stops: to the Pi a crashed board looks the same as a
cut CAN wire, and nothing can bring it back mid-match.

**The idea.** Keep the board doing nothing, but keep the loop running. The charge machine's Disabled state is the
pattern: one-way, loop still runs, STATUS still goes out with the fault in byte 3, LED blinks with the lit pause.

* Power stage (done): `crash_pending` became a latched `power_disabled`. Its True branches keep going to Force safe
  every pass, so the pins stay safe without trusting the machines.
* **Not done, not drawn:** `main.py`, F_CRASH (a real code bug): pins forced safe as now, but instead of only
  blinking, a small loop keeps sending STATUS with fault 6 and feeds the watchdog.

**Decided 2026-12-20: `!power_disabled` is in the supervisor's Ready gate** (drawn). Henry's doubt was that the power
stage already refuses everything, so nothing would happen anyway. Why it's in:

* The Pi gets REJ_NOT_READY instead of its commands being accepted and silently doing nothing.
* The mode machine goes to Not Ready (stop PWM, `chg_stop_mode_ctrl = 1` every pass) and STATUS byte 0 shows it.
* Without it the charge machine keeps asking for CHARGE, never gets it, and faults F_CHG_NOT_GRANTED after 1 s.
  STATUS byte 3 keeps the latest fault, so that would hide the power-stage code that started it.

**Undecided: how to get back from a fault.** As built, `power_disabled` only clears on a reboot (power cycle). Recommendation: no automatic clear (these faults are pins not behaving,
and `kicker.shutdown()` is one-way on purpose, only a reboot re-runs its self-test). Options:

* a new reboot frame from the Pi (`machine.reset()`): clean boot, self-tests run again, the Pi decides when
  (recommended);
* stay latched until a power cycle, just without crashing.

### 2. Cancelling a kick asked for during a damp

**Already works.** Something only fires from a state (Kick with PW Assigned, Initial Kick, Start Damping PWM, Renew
Damp), and ANY STATE 1 and 2 are checked before every state's own arrows, every pass. Stop PWM sets
`mode = MODE_AUTOKICK`, so in Stop PWM, Coil Off Wait, Wait for Kick and Kick Charge Hold an IDLE, CHARGE or DAMP
leaves the kick sheet, up to the very pass it would fire. Leftover variables can't fire anything: `armed` is an
output (0 unless the state sets it), and `new_kick_request` / `kick_assigned` are cleared by De-arm Kick or De-arm
Damp before anything reads them.

**The gap (fixed by C1, drawn and coded).** AUTOKICK, then DAMP, while still in the damp (Initial Kick to Wait: `damp_active = 1`,
`mode` still MODE_DAMP). The mode is the same, so ANY STATE 2 doesn't fire; Renew Command sets `new_damp_request = 1`
but leaves `new_kick_request = 1`. Wait takes (1) Renew Damp, then on the next pass with no command (2) Stop PWM, and
the kick fires. The AI changing its mind back to a catch doesn't cancel the kick.

* **C1 (drawn):** Renew Command's MODE_DAMP box adds `new_kick_request = 0`, so the latest command wins.
* **C2 (drawn):** take out the `new_kick_request = 0` added to Not Ready, Idle and Charge, and the note. Harmless,
  but they don't close the gap and nothing reads what they clear: every way into the kick sheet comes with an
  AUTOKICK that sets it to 1 that pass, every way into the damp passes De-arm Damp, which clears it.
* A kick cancelled this way sends no EV_ARM_EXPIRED, the same as one cancelled by IDLE or CHARGE today.

**Answered.** AUTOKICK must not clear `new_damp_request`: Wait's (1) beats (2), so a waiting damp request is always
used up first, and the kick sheet never reads it.

**Declined 2026-12-20.** Merging `new_kick_request` and `new_damp_request` into one `request` (none / kick / damp).
Henry keeps the two booleans.

**Parked.** A table on the mode page of the variables that steer arrows (set by / cleared by / read by):

| Variable | Remembers | Set by | Cleared by | Read by |
|---|---|---|---|---|
| `new_kick_request` | an AUTOKICK not acted on yet | Renew Command (AUTOKICK) | Renew Command (DAMP), Kick with PW Assigned, Timeout, De-arm Damp | Kick Ready, Wait (2), Damp Done |
| `new_damp_request` | a DAMP not acted on yet | Renew Command | Wait for Spacing and HV, Renew Damp | Damp Ready, Wait (1) |
| `kick_assigned` | the beam saw the ball while armed | Assign Kick | De-arm Kick, De-arm Damp | Wait for Kick |
| `damp_active` | the damp has started: an AUTOKICK is a kick, not a switch | Initial Kick | Stop PWM, Damp Done, Not Ready, Idle, Charge | Which Mode? |
| `mode` | the mode the Pi last switched to | Not Ready, Idle, Charge, De-arm Kick, De-arm Damp, Stop PWM | (only overwritten) | ANY STATE 2 |

The other variables can't decide whether the kicker fires: the settings (PW, damp settings) set how hard or how
long, the timers only feed arrows already drawn, and `kick_fired_pending`, `kick_fire_time`, `hv_before/after_kick`
and `hv_before/after_damp` only fill in events.
