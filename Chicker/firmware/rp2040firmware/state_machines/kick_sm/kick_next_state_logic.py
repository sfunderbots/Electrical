# /* NEW ========================== */
# NEXT STATE LOGIC of the kick machine: which state comes next, and nothing else.
# What each state outputs is in kick_output_logic.py.

import utime
from state_machines.kick_sm.kick_sm import (
    DE_ARM_KICK, READY, WAIT_FOR_SPACING, ARM_KICK, WAIT_FOR_KICK, CHARGE_HOLD, KICK_WITH_PW_ASSIGNED, TIMEOUT,
    ABORT_KICK)


class KickNextStateLogic:
    """
    Next state logic of the kick machine.

    Functions:
      1. _next_state_logic: the next state, or None to stay in this one
      2. _next_state_from_any_state: ANY STATE 1
      3. _next_state_from_current_state: switch (state), one branch per chart state, arrows in numbered order
    """
    def _next_state_logic(self, now_ms, inputs):
        """Pick the next state, highest priority first. None means stay in this state."""
        next_state = self._next_state_from_any_state(inputs)
        if next_state is None:
            next_state = self._next_state_from_current_state(now_ms, inputs)

        return next_state

    # ==================================================================== next state: ANY STATE box
    def _next_state_from_any_state(self, inputs):
        """ANY STATE 1 (except Abort Kick, De-arm Kick): disabled -> Abort Kick."""
        next_state = None

        if self.state == ABORT_KICK or self.state == DE_ARM_KICK:
            # so a disable aborts once, not every pass on the shared kicker pin
            next_state = None

        elif inputs.kick_enable == 0:
            next_state = ABORT_KICK

        else:
            # no ANY STATE box applies, check the next function
            next_state = None

        return next_state

    # ==================================================================== next state: each state's own arrows
    def _next_state_from_current_state(self, now_ms, inputs):
        """switch (state): one branch per chart state. Only picks the next state."""
        constants = self.constants
        next_state = None

        if self.state == DE_ARM_KICK:
            if inputs.kick_enable == 1:
                next_state = READY

        elif self.state == READY:
            if self.new_request == 1:
                next_state = WAIT_FOR_SPACING

        elif self.state == WAIT_FOR_SPACING:
            # two pulses too close together add up to one oversized kick
            if inputs.time_since_last_pulse_ms >= constants.KICK_MIN_INTERVAL_MS:
                next_state = ARM_KICK

        elif self.state == ARM_KICK:
            # next pass
            next_state = WAIT_FOR_KICK

        elif self.state == WAIT_FOR_KICK:
            kick_timeout = utime.ticks_diff(now_ms, self._kick_timeout_start_ms)

            # (1) the ball is assigned, wait for the HV if it is low
            if inputs.HV_voltage >= constants.KICK_MIN_HV and self.kick_assigned == 1:
                next_state = CHARGE_HOLD
            # (2) only a kick the beam never assigned times out
            elif kick_timeout >= constants.KICK_ARM_TIMEOUT_MS and self.kick_assigned == 0:
                next_state = TIMEOUT

        elif self.state == CHARGE_HOLD:
            # never kick while the charger is running
            # GUARD: PW already capped to 100-5000 us by Renew Command
            if inputs.done_state == 0:
                next_state = KICK_WITH_PW_ASSIGNED

        elif self.state == KICK_WITH_PW_ASSIGNED:
            # next pass
            next_state = DE_ARM_KICK

        elif self.state == TIMEOUT:
            # next pass
            next_state = DE_ARM_KICK

        elif self.state == ABORT_KICK:
            # next pass
            next_state = DE_ARM_KICK

        else:
            # every state has a branch above, so never used
            next_state = None

        return next_state
# /* END ========================== */
