# /* CHANGED: was in mode_sm.py, kick_sm/ and damp_sm/ */
# NEXT STATE LOGIC of the mode machine: which state comes next, and nothing else.
# What each state outputs is in mode_output_logic.py.

import utime
from comms import protocol as P
from state_machines.mode_sm.mode_sm import (
    NOT_READY, IDLE_MODE, CHARGE_MODE,
    DE_ARM_KICK, KICK_READY, WAIT_FOR_SPACING, ARM_KICK, WAIT_FOR_KICK, KICK_CHARGE_HOLD, KICK_WITH_PW_ASSIGNED,
    TIMEOUT,
    DE_ARM_DAMP, DAMP_READY, WAIT_FOR_SPACING_AND_HV, DAMP_CHARGE_HOLD, INITIAL_KICK, WAIT_FOR_SETTLE,
    START_DAMPING_PWM, WAIT, RENEW_DAMP, DAMP_ARM_KICK, HV_DUTY_ADJUSTMENT, STOP_PWM, COIL_OFF_WAIT, DAMP_DONE,
    ARM_EXPIRED)


class ModeNextStateLogic:
    """
    Next state logic of the mode machine.

    Functions:
      1. _next_state_logic: the next state, or None to stay in this one
      2. _next_state_from_any_state: ANY STATE 1 and 2
      3. _which_mode: the Which Mode? diamond
      4. _next_state_on_mode_sheet / _kick_sheet / _damp_sheet: switch (state), one branch per chart state
    """
    def _next_state_logic(self, now_ms, inputs):
        """Pick the next state, highest priority first. None means stay in this state."""
        next_state = self._next_state_from_any_state(inputs)
        if next_state is None:
            # each sheet's states are numbered together, so a range finds the sheet
            if self.state <= CHARGE_MODE:
                next_state = self._next_state_on_mode_sheet(inputs)
            elif self.state <= TIMEOUT:
                next_state = self._next_state_on_kick_sheet(now_ms, inputs)
            else:
                next_state = self._next_state_on_damp_sheet(now_ms, inputs)

        return next_state

    # ==================================================================== next state: ANY STATE boxes
    def _next_state_from_any_state(self, inputs):
        """ANY STATE 1 and 2, both except Not Ready. Box 1 first, so a command never beats a fault."""
        command = inputs.command
        next_state = None

        if self.state == NOT_READY:
            # both boxes skip Not Ready
            next_state = None

        elif inputs.ready == 0:
            # ANY STATE 1
            next_state = NOT_READY

        elif command is not None and command.mode != self.mode:
            # ANY STATE 2: a different mode; a renew stays, Renew Command already latched it
            next_state = self._which_mode(command, inputs)

        else:
            # no ANY STATE box applies, check the state's own arrows
            next_state = None

        return next_state

    def _which_mode(self, command, inputs):
        """Which Mode?: where a new mode goes. None = no state change."""
        next_state = None

        if command.mode == P.MODE_IDLE:
            next_state = IDLE_MODE

        elif command.mode == P.MODE_CHARGE:
            next_state = CHARGE_MODE

        elif command.mode == P.MODE_AUTOKICK and not inputs.pwm_running:
            # Kick Mode Connector
            next_state = DE_ARM_KICK

        elif command.mode == P.MODE_DAMP:
            # Damp Mode Connector
            next_state = DE_ARM_DAMP

        else:
            # an AUTOKICK during the damp's PWM: Renew Command latched it, the damp's Wait arms it
            next_state = None

        return next_state

    # ==================================================================== Mode sheet
    def _next_state_on_mode_sheet(self, inputs):
        """switch (state) on the Mode sheet. Idle and Charge only leave by ANY STATE 1 or 2."""
        next_state = None

        if self.state == NOT_READY:
            if inputs.ready == 1:
                next_state = IDLE_MODE

        return next_state

    # ==================================================================== Kick sheet
    def _next_state_on_kick_sheet(self, now_ms, inputs):
        """switch (state) on the Kick sheet. Only picks the next state."""
        constants = self.constants
        next_state = None

        if self.state == DE_ARM_KICK:
            # next pass
            next_state = KICK_READY

        elif self.state == KICK_READY:
            if self.new_kick_request == 1:
                next_state = WAIT_FOR_SPACING

        elif self.state == WAIT_FOR_SPACING:
            # two pulses too close together add up to one oversized kick
            if inputs.time_since_last_pulse_ms >= constants.KICK_MIN_INTERVAL_MS:
                next_state = ARM_KICK

        elif self.state == ARM_KICK:
            # next pass
            next_state = WAIT_FOR_KICK

        elif self.state == WAIT_FOR_KICK:
            kick_timer = utime.ticks_diff(now_ms, self._kick_timer_start_ms)

            # the ball is assigned; below 100 V the charger tops up first (also the damp's kick)
            if inputs.HV_voltage >= constants.KICK_MIN_HV and self.kick_assigned == 1:
                next_state = KICK_CHARGE_HOLD
            # only a kick the beam never assigned times out, so never the damp's
            elif self.kick_assigned == 0 and kick_timer >= constants.KICK_ARM_TIMEOUT_MS:
                next_state = TIMEOUT

        elif self.state == KICK_CHARGE_HOLD:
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

        return next_state

    # ==================================================================== Damp sheet
    def _next_state_on_damp_sheet(self, now_ms, inputs):
        """switch (state) on the Damp sheet, Wait's arrows in numbered order. Only picks the next state."""
        constants = self.constants
        next_state = None

        # ---- starting a damp
        if self.state == DE_ARM_DAMP:
            # next pass
            next_state = DAMP_READY

        elif self.state == DAMP_READY:
            # only Damp Ready starts a damp, anywhere else a DAMP is a renew
            if self.new_damp_request == 1:
                next_state = WAIT_FOR_SPACING_AND_HV

        elif self.state == WAIT_FOR_SPACING_AND_HV:
            # the hold needs a nearly full bank to last
            spacing_passed = inputs.time_since_last_pulse_ms >= constants.KICK_MIN_INTERVAL_MS
            if spacing_passed and inputs.HV_voltage >= constants.DAMP_MIN_HV:
                next_state = DAMP_CHARGE_HOLD

        elif self.state == DAMP_CHARGE_HOLD:
            # never kick while the charger is running
            if inputs.done_state == 0:
                next_state = INITIAL_KICK

        elif self.state == INITIAL_KICK:
            # next pass
            next_state = WAIT_FOR_SETTLE

        elif self.state == WAIT_FOR_SETTLE:
            # "5 x PW", counted from the end of the Initial Kick as at RoboCup
            settle_time_us = constants.DAMP_SETTLE_PW_MULTIPLE * self.damp_initial_kick_PW

            # the last pulse time is when the pulse started, so take the PW off
            time_since_pulse_end_us = inputs.time_since_last_pulse_us - self.damp_initial_kick_PW
            if time_since_pulse_end_us >= settle_time_us:
                next_state = START_DAMPING_PWM

        elif self.state == START_DAMPING_PWM:
            # next pass
            next_state = WAIT

        # ---- the damp loop
        elif self.state == WAIT:
            kick_timer = utime.ticks_diff(now_ms, self._kick_timer_start_ms)
            damp_timer = utime.ticks_diff(now_ms, self._damp_timer_start_ms)
            hv_adjust_timer = utime.ticks_diff(now_ms, self._hv_adjust_timer_start_ms)

            # (2) waits out the plunger bounce, so a flicker can't assign the kick
            kick_blank_passed = kick_timer >= constants.DAMP_BEAM_BLANK_MS

            # (4) below 30 V the hold doesn't work, so don't keep pulsing the IGBT
            damp_timed_out = damp_timer >= self.damp_timeout_ms
            bank_drained = inputs.HV_voltage <= constants.DAMP_MIN_HOLD_HV

            # (1) a repeat DAMP
            if self.new_damp_request == 1:
                next_state = RENEW_DAMP
            # (2) an AUTOKICK during the damp
            elif self.new_kick_request == 1 and kick_blank_passed:
                next_state = DAMP_ARM_KICK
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

        elif self.state == DAMP_ARM_KICK:
            # next pass
            next_state = WAIT

        elif self.state == HV_DUTY_ADJUSTMENT:
            # next pass
            next_state = WAIT

        # ---- the kick: stop the PWM, then the Kick sheet fires it
        elif self.state == STOP_PWM:
            # next pass
            next_state = COIL_OFF_WAIT

        elif self.state == COIL_OFF_WAIT:
            # the solenoid current must die down before the fire
            if inputs.time_since_last_pulse_ms >= constants.DAMP_COIL_OFF_WAIT_MS:
                # Kick during Damp Connector: the latches must survive, so not De-arm Kick
                next_state = WAIT_FOR_KICK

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

        return next_state
# /* END ========================== */
