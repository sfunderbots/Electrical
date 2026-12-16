# Session notes 2026-12-13 (where we left off)

Nothing here is committed. Branch `chicker-fw-v2-sim`.

## Done

- **Page 1 Supervisor:** drawn, checked, all boxes ticked. Built in `rp2040firmware/supervisor.py` and wired into
  app.py (CAN Receive, Send Reject Event, CAN Send, 4-byte STATUS, flags, fault latch).
- **Page 2 Mode:** drawn (`flowcharts/mode-sm.drawio`), checked, all boxes ticked. **Not built yet.**
  - 5 states: Not Ready, Idle, Charge, Autokick, Damp. ANY STATE 1 `ready == 0` → Not Ready; ANY STATE 2
    `command` → ◇ Which Mode? (AUTOKICK → ◇ pwm_running? Yes → Damp, No → Autokick).
  - Outputs held for the whole state. `command` is passed through (`command = command`) in Autokick and Damp,
    `none` elsewhere. It is one-pass, so each command still reaches Kick/Damp once.
- **Page 3 Kick:** drawn (`flowcharts/kick-sm.drawio`), checked, all boxes ticked. **Not built yet** (the old
  mode machine still does the kick). States: Ready, Wait for Spacing, Arm Kick, Wait for Kick, Charge Hold, Kick
  with PW Assigned, Timeout, Abort Kick, De-arm Kick (start state). Flowcharts: Renew Command, Assign Kick.
- **Page 4 Damp:** drawn (`flowcharts/damp-sm.drawio`, `damp-sm.png`), checked, all boxes ticked. **Not built yet.**
  19 states; the kick in a damp waits for the beam (Arm Kick sets the latched `kick_armed`, 100 ms bounce wait on
  Wait (2)); one kick path (Stop PWM first, for safety); damp ends on timeout or HV <= 30 V. Fallback without the
  beam: `4-damp-kick-now.md` (not synced with page 4's variable cuts yet).
- **Page 5 Charge (decided 2026-12-13):** stays on `battery_ok` (`ready` not sent to Charge). Battery branch kept (its 2 s wait before charging is a safety
  feature, not the debounce). Outputs renamed `charge_req` / `discharge_req`: requests, the power stage drives the
  pins (code renamed too).
- **Battery thresholds (decided 2026-12-13):** on 14.4 V / off 14.0 V (3.6 / 3.5 V per cell), were 14.7 / 14.3 V.
  Changed in `constants.py`, page 6, the battery sim test. The charge chart's legend still says 14.7 / 14.3.
- **Pages 5–6:** rewritten in the page-2 format, not drawn yet. Page 5 (Charge) is next.

## Decided 2026-12-13 (applied to docs and code)

- Kick PW and damp settings are capped, not rejected: protocol.py no longer rejects them, the mode machine caps
  them when it takes the command (`_capped`). The supervisor's diamond is now "Valid ID, length?".
- Every fire waits only for `done == 0` (an arrow, not a GUARD). Kick's GUARD is the PW 100–5000 µs cap.
- Removed (not on the charts): CHARGE-low and kicker-idle fire checks, app.py's CHARGE refusal, the kicker's
  idle / pwm_running refusal in fire() and start_pwm(), `_pwm_periods_allowed`.
- Kept on purpose: kicker.py range checks, dry fire, heartbeat diagnostics, catch boost / duty modes / power cap.
- Chart style: outputs in ▱ data boxes, variables in (brackets), names with underscores.

## Bridge in the code (temporary)

The old mode machine still runs. app.py feeds it chg_ok / heartbeat_ok / shell_off from the supervisor's values,
pops commands from `supervisor.commands`, and rejects any the old machine refuses. Mode, Kick and Damp must be built
together (they share `command`, the enables and the holds), then the bridge goes.

**The simulator is broken** (old protocol, old names, `app.hb_gaps`). Plan step 5. Don't run it.
Tests that now expect the wrong thing: test_l1_sensors_protocol.py lines 81–84 and test_l6_modes.py line 224
(expect REJ_OUT_OF_RANGE, which nothing sends now). mode-sm.png needs re-exporting (legend text changed).

## Open decisions for Henry

1. **Next step:** review page 4 (Damp) against Henry's chart, then build Mode + Kick + Damp together.
   Damp review to-do: rename `_kick_guard_ok` (it checks the arrow, not the GUARD). **Decided:** one "fire PW" action: every damp kick stops the PWM first, both HV cases share Kick Charge Hold →
   Kick with PW Assigned (Kick after Recharge gone; kicker.fire_replacing_pwm unused once built);
   Damp's max hold (6 s) is replaced by `HV <= 30 V` on Wait's timeout arrow: don't keep pulsing the IGBT on a
   drained bank, tell the Pi (EV_DAMP_DONE, then EV_ARM_EXPIRED if a kick waited) and let it try again (value to
   bench-test; DAMP_MAX_TOTAL_MS unused once built), so the "start the PWM with 6 s" option below has nothing to bound it: Renew Damp's renew PWM stays unless
   we pick another bound. Renew Damp vs starting the PWM with 6 s (then renew is the Renew Command box only, and the endings clear
   `new_damp_request`); the cross-clears in Henry's Renew Command boxes; an else branch and the caps on it.
   Page 4 now has Abort Damp → De-arm Damp (as Kick); not in the code yet, build it with Damp. Take Damp Request
   is gone, and so are the restart arrows: only Ready starts a damp, any other DAMP is a renew (a restart would
   break the renew). **A kick during a damp waits for the beam:** the AUTOKICK sets new_kick_request, Wait → Arm Kick
   sets the latched (kick_armed) = 1 (one state, like kick_assigned) and loop states output armed = kick_armed;
   De-arm Damp clears it and kick_assigned; Damp Done → Arm Expired if kick_armed.
   **Assumption (DMP-5):** the Pi sends that AUTOKICK only when the robot wants to kick and the ball has pushed the
   plunger back in, so the beam works. Fallback without the beam: archive/chart-checklists/4-damp-kick-now.md.
   **Build:** a constant DAMP_KICK_WAITS_FOR_BEAM (1 = beam, page 4; 0 = fire when asked) so both can be tried.
   **Beam blank:** the AUTOKICK restarts kick_blank_timer (no kick renew in a damp); Wait → Arm Kick needs
   kick_blank_timer >= DAMP_BEAM_BLANK_MS, against plunger bounce; Assign Kick is the same as Kick's. Start at 100 ms (the chart shows the value), tune on the bench.
   **Fewer variables (as Kick):** Wait for Settle and Coil Off Wait use `time since last pulse`; damp_timer restarts
   only in Renew Command; HV Adjustment + Set Duty = HV Duty Adjustment; De-arm Damp clears new_damp_request (not the
   endings). **Build:** the kicker driver's last pulse time must cover the PWM (today only kicks set
   `_prev_kick_time`); keep start HV and start time in the code for the duty formula and the EV_DAMP_DONE payload.
   **Pi-side note (for Matthew):** during a damp, send AUTOKICK only once the ball has hit the plunger, and only
   once (renew the damp with DAMP, not AUTOKICK);
   EV_ARM_EXPIRED's new b field: 1 = armed, no ball; 0 = asked, never armed (the damp ended inside the 100 ms).
   **Build:** add b to EV_ARM_EXPIRED in comms/protocol.py and the Pi decoder.
2. ~~Page 4 Open 1 / 2~~ **Decided 2026-12-13:** Initial Kick → Wait for Settle, Stop PWM → Coil Off Wait (in
   4-damp.md). Waits are timed from the action, so the split adds no delay.
3. **Page 5 Open 1 / 2:** `EV_FAULT` from the fault states instead of Disabled; cycle counter stays code-only.
4. **Page 6 Open 1:** Heartbeat / Shell events from a "state changed?" report flowchart instead of on entry.
5. Older ones still open: keep or drop the heartbeat seq diagnostics (hbgap); drop HV fields from events (old C2);
   a Boot flowchart and a Kicker driver page; decision 3 (STATUS byte 0 numbering); Pi-side protocol change for
   Matthew; simulator update.

Why the wait states are fine: a waiting state only checks a timer each pass (about every 1 ms), so the rest of the
board keeps running. Waiting *inside* a state with a sleep would freeze CAN, the charger and the sensors.
