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
- **Pages 3–6:** rewritten tonight in the page-2 format (diagram, every output per state, numbered arrows,
  "Why it works" notes, **Open** items). Not drawn yet.

## Bridge in the code (temporary)

The old mode machine still runs. app.py feeds it chg_ok / heartbeat_ok / shell_off from the supervisor's values,
pops commands from `supervisor.commands`, and rejects any the old machine refuses. Mode, Kick and Damp must be built
together (they share `command`, the enables and the holds), then the bridge goes.

**The simulator is broken** (old protocol, old names, `app.hb_gaps`). Plan step 5. Don't run it.

## Open decisions for Henry

1. **Next step:** draw pages 3 and 4 first (recommended), or build Mode + Kick + Damp now from the checklists.
2. ~~Page 4 Open 1 / 2~~ **Decided 2026-12-13:** Initial Kick → Wait for Settle, Stop PWM → Wait After Stop (in
   4-damp.md). Waits are timed from the action, so the split adds no delay.
3. **Page 5 Open 1 / 2:** `EV_FAULT` from the fault states instead of Disabled; cycle counter stays code-only.
4. **Page 6 Open 1:** Heartbeat / Shell events from a "state changed?" report flowchart instead of on entry.
5. Older ones still open: keep or drop the heartbeat seq diagnostics (hbgap); drop HV fields from events (old C2);
   a Boot flowchart and a Kicker driver page; decision 3 (STATUS byte 0 numbering); Pi-side protocol change for
   Matthew; simulator update.

Why the wait states are fine: a waiting state only checks a timer each pass (about every 1 ms), so the rest of the
board keeps running. Waiting *inside* a state with a sleep would freeze CAN, the charger and the sensors.
