# Shared parts of the chicker state machines (charge_sm.py, mode_sm/).
#
# Each machine is written like a C switch (state) { case ...: }, one branch per chart state:
#
#     if self.state == WAIT_FOR_BAT:
#         if <arrow condition>:
#             next_state = STARTUP
#     elif self.state == STARTUP:
#         ...
#
# MicroPython has no switch / match, so the branches are an if / elif chain.
# update_state() does it in the three usual steps:
#   1. _next_state_logic()   picks next_state, None means stay in this state
#   2. _change_state()       the only place the state changes
#   3. _output_logic()       sets the outputs from the new state alone
# One arrow at most per loop pass, or the other machine can miss a flag.
# The chart's ANY STATE boxes are checked before the per-state branches, so they always win.

import utime


class StateMachine:
    """
    What the charge and mode machines share.

    Functions:
      1. _change_state: goes to the next state
      2. time_since_state_start: for the chart's "wait ..." arrows
      3. state_name: the current state as text, for telemetry
    """
    def __init__(self, names, initial_state, now_ms):
        self.names = names
        self.state = initial_state
        self.state_start_time = now_ms         # when the current state was entered

    def _change_state(self, next_state, now_ms):
        """Go to the next state, and restart its timer."""
        self.state = next_state
        self.state_start_time = now_ms

    def time_since_state_start(self, now_ms):
        """Milliseconds since this state was entered, for "wait" arrows."""
        # ticks_diff still works when the clock wraps around
        time_since_state_start = utime.ticks_diff(now_ms, self.state_start_time)
        return time_since_state_start

    def state_name(self):
        """The current state as text, for telemetry."""
        return self.names[self.state]
