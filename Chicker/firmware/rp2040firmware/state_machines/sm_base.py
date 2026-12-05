# Shared parts of the chicker state machines (charge_sm.py, mode_sm.py).
#
# Each machine is written like a C switch (state) { case ...: }, one branch per chart state:
#
#     if state == WAIT_FOR_BAT:
#         if <arrow condition>:
#             return self._go(STARTUP, "battery_ok", now, i)
#     elif state == STARTUP:
#         ...
#
# MicroPython has no switch / match, so the branches are an if / elif chain.
# The chart's ANY STATE boxes are checked before the per-state branches, so they always win.
#
# TRANSITIONS lists every arrow on the chart:
#
#     (from_state, to_state, why, chart_label)
#
#   from_state   the state the arrow leaves, or ANY for an "ANY STATE" box
#   to_state     where the arrow goes
#   why          short key naming the arrow (telemetry, test coverage)
#   chart_label  the text on the arrow, in the chart's own notation (e.g. "chg_ok == 1")
#
# _go() refuses any move not in TRANSITIONS (TransitionError -> main.py safe state).
# This catches a branch that drifted away from the chart.

import utime

ANY = -1   # from_state of an ANY STATE arrow


class TransitionError(Exception):
    pass


class StateMachine:
    def __init__(self, names, transitions, initial, now_ms):
        self.names = names
        self.state = initial
        self.t_state = now_ms            # when the current state was entered
        self.last_why = "init"           # key of the last arrow taken (shown in telemetry)
        self.on_transition = None        # optional hook(sm, frm, to, why), used by the simulator
        # the chart's arrows, so _go can refuse anything else
        allowed = set()
        for frm, to, why, _ in transitions:
            allowed.add((frm, to, why))
        self._allowed = allowed

    # ------------------------------------------------------------------ taking an arrow
    def _go(self, to, why, now_ms, inp=None):
        """Take one arrow. Returns True so a branch can 'return self._go(...)'."""
        frm = self.state
        if (frm, to, why) not in self._allowed and (ANY, to, why) not in self._allowed:
            raise TransitionError("%s: %s -> %s (%s) is not an arrow in TRANSITIONS" % (
                type(self).__name__, self.names[frm], self.names[to], why))
        self.state = to
        self.t_state = now_ms
        self.last_why = why
        self._on_enter(to, now_ms, inp)
        if self.on_transition is not None:
            self.on_transition(self, frm, to, why)
        return True

    def _on_enter(self, state, now_ms, inp):
        """Entry actions for `state`, run once right after an arrow is taken."""
        pass

    # ------------------------------------------------------------------ helpers
    def in_state_ms(self, now_ms):
        """Time spent in the current state (wrap-safe)."""
        return utime.ticks_diff(now_ms, self.t_state)

    elapsed_ms = in_state_ms

    def state_name(self):
        return self.names[self.state]
