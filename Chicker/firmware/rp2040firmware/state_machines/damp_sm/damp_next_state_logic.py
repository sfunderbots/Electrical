# /* NEW ========================== */
# NEXT STATE LOGIC of the damp machine: which state comes next, and nothing else.
# What each state outputs is in damp_output_logic.py.

import utime
from state_machines.damp_sm.damp_sm import (
    DE_ARM_DAMP, ABORT_DAMP, READY, WAIT_FOR_SPACING_AND_HV, CHARGE_HOLD, INITIAL_KICK, WAIT_FOR_SETTLE,
    START_DAMPING_PWM, WAIT, RENEW_DAMP, ARM_KICK, HV_DUTY_ADJUSTMENT, STOP_PWM, COIL_OFF_WAIT, RECHARGE_FOR_KICK,
    KICK_CHARGE_HOLD, KICK_WITH_PW_ASSIGNED, DAMP_DONE, ARM_EXPIRED)


class DampNextStateLogic:
    """
    Next state logic of the damp machine.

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
        """ANY STATE 1 (except Abort Damp, De-arm Damp): disabled -> Abort Damp."""
        next_state = None

        if self.state == ABORT_DAMP or self.state == DE_ARM_DAMP:
            # so a disable aborts once, not every pass on the shared kicker pin
            next_state = None

        elif inputs.damp_enable == 0:
            next_state = ABORT_DAMP

        else:
            # no ANY STATE box applies, check the next function
            next_state = None

        return next_state

    # ==================================================================== next state: each state's own arrows
    def _next_state_from_current_state(self, now_ms, inputs):
        """switch (state): one branch per chart state. Only picks the next state."""
        constants = self.constants
        next_state = None

        # ---- enable and disable
        if self.state == DE_ARM_DAMP:
            if inputs.damp_enable == 1:
                next_state = READY

        elif self.state == ABORT_DAMP:
            # next pass
            next_state = DE_ARM_DAMP

        # ---- starting a damp
        elif self.state == READY:
            # only Ready starts a damp, anywhere else a DAMP is a renew
            if self.new_damp_request == 1:
                next_state = WAIT_FOR_SPACING_AND_HV

        elif self.state == WAIT_FOR_SPACING_AND_HV:
            # the hold needs a nearly full bank to last
            spacing_passed = inputs.time_since_last_pulse_ms >= constants.KICK_MIN_INTERVAL_MS
            if spacing_passed and inputs.HV_voltage >= constants.DAMP_MIN_HV:
                next_state = CHARGE_HOLD

        elif self.state == CHARGE_HOLD:
            # never kick while the charger is running
            if inputs.done_state == 0:
                next_state = INITIAL_KICK

        elif self.state == INITIAL_KICK:
            # next pass
            next_state = WAIT_FOR_SETTLE

        elif self.state == WAIT_FOR_SETTLE:
            # /* CHANGED: was a fixed 4 ms from the pulse start */
            # "5 x PW", counted from the end of the Initial Kick as at RoboCup
            settle_time_us = constants.DAMP_SETTLE_PW_MULTIPLE * self.damp_initial_kick_PW

            # the last pulse time is when the pulse started, so take the PW off
            time_since_pulse_end_us = inputs.time_since_last_pulse_us - self.damp_initial_kick_PW
            if time_since_pulse_end_us >= settle_time_us:
                next_state = START_DAMPING_PWM
            # /* END ========================== */

        elif self.state == START_DAMPING_PWM:
            # next pass
            next_state = WAIT

        # ---- the damp loop
        elif self.state == WAIT:
            kick_blank_timer = utime.ticks_diff(now_ms, self._kick_blank_timer_start_ms)
            damp_timer = utime.ticks_diff(now_ms, self._damp_timer_start_ms)
            hv_adjust_timer = utime.ticks_diff(now_ms, self._hv_adjust_timer_start_ms)

            # (2) waits out the plunger bounce, so a flicker can't assign the kick
            kick_blank_passed = kick_blank_timer >= constants.DAMP_BEAM_BLANK_MS

            # (4) below 30 V the hold doesn't work, so don't keep pulsing the IGBT
            damp_timed_out = damp_timer >= self.damp_timeout_ms
            bank_drained = inputs.HV_voltage <= constants.DAMP_MIN_HOLD_HV

            # (1) a repeat DAMP
            if self.new_damp_request == 1:
                next_state = RENEW_DAMP
            # (2) an AUTOKICK during the damp
            elif self.new_kick_request == 1 and kick_blank_passed:
                next_state = ARM_KICK
            # (3) the ball is assigned, before the timeout: it is already there
            elif self.kick_assigned == 1:
                next_state = STOP_PWM
            # (4)
            elif damp_timed_out or bank_drained:
                next_state = DAMP_DONE
            # (5) the caps drain while damping, so the duty must rise
            elif hv_adjust_timer >= constants.DAMP_ADJUST_PERIOD_MS:
                next_state = HV_DUTY_ADJUSTMENT

        elif self.state == RENEW_DAMP:
            # next pass
            next_state = WAIT

        elif self.state == ARM_KICK:
            # next pass
            next_state = WAIT

        elif self.state == HV_DUTY_ADJUSTMENT:
            # next pass
            next_state = WAIT

        # ---- the kick, the PWM always stops first
        elif self.state == STOP_PWM:
            # next pass
            next_state = COIL_OFF_WAIT

        elif self.state == COIL_OFF_WAIT:
            # the solenoid current must die down before the fire
            coil_off = inputs.time_since_last_pulse_ms >= constants.DAMP_COIL_OFF_WAIT_MS

            # (1) GUARD: kick_PW already capped to 100-5000 us by Renew Command
            if coil_off and inputs.HV_voltage >= constants.KICK_MIN_HV and inputs.done_state == 0:
                next_state = KICK_WITH_PW_ASSIGNED
            # (2) too little charge left to kick, recharge first
            elif coil_off and inputs.HV_voltage < constants.KICK_MIN_HV:
                next_state = RECHARGE_FOR_KICK

        elif self.state == RECHARGE_FOR_KICK:
            if inputs.HV_voltage >= constants.KICK_MIN_HV:
                next_state = KICK_CHARGE_HOLD

        elif self.state == KICK_CHARGE_HOLD:
            # never kick while the charger is running
            # GUARD: kick_PW already capped to 100-5000 us by Renew Command
            if inputs.done_state == 0:
                next_state = KICK_WITH_PW_ASSIGNED

        elif self.state == KICK_WITH_PW_ASSIGNED:
            # next pass
            next_state = DE_ARM_DAMP

        # ---- the damp ends
        elif self.state == DAMP_DONE:
            # (1) every AUTOKICK ends with EV_KICK_FIRED or EV_ARM_EXPIRED
            if self.kick_armed == 1 or self.new_kick_request == 1:
                next_state = ARM_EXPIRED
            # (2)
            elif self.kick_armed == 0 and self.new_kick_request == 0:
                next_state = DE_ARM_DAMP

        elif self.state == ARM_EXPIRED:
            # next pass
            next_state = DE_ARM_DAMP

        else:
            # every state has a branch above, so never used
            next_state = None

        return next_state
# /* END ========================== */
