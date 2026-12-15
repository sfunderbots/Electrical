# /* CHANGED: was in mode_sm.py, kick_sm/ and damp_sm/ */
# OUTPUT LOGIC of the mode machine: what each state outputs, and nothing else.
# Which state comes next is in mode_next_state_logic.py.

import utime
from comms import protocol as P
from hardware.kicker import (damp_duty, NO_KICKER_ACTION, ACT_FIRE_PW, ACT_START_PWM, ACT_RENEW_PWM, ACT_SET_DUTY,
                             ACT_STOP_PWM)
from state_machines.mode_sm.mode_sm import (
    NOT_READY, IDLE_MODE, CHARGE_MODE,
    DE_ARM_KICK, KICK_READY, WAIT_FOR_SPACING, ARM_KICK, WAIT_FOR_KICK, KICK_CHARGE_HOLD, KICK_WITH_PW_ASSIGNED,
    TIMEOUT,
    DE_ARM_DAMP, DAMP_READY, WAIT_FOR_SPACING_AND_HV, DAMP_CHARGE_HOLD, INITIAL_KICK, WAIT_FOR_SETTLE,
    START_DAMPING_PWM, WAIT, RENEW_DAMP, DAMP_ARM_KICK, HV_DUTY_ADJUSTMENT, STOP_PWM, COIL_OFF_WAIT, DAMP_DONE,
    ARM_EXPIRED)

# The driver runs the PWM this much longer than the damp timeout, so Wait's timeout ends a normal damp
PWM_EXTRA_SEGMENTS = 2

# stop_pwm() does nothing unless the PWM runs, so a kick pulse in flight finishes
STOP_PWM_ACTION = (ACT_STOP_PWM,)


class ModeOutputLogic:
    """
    Output logic of the mode machine.

    Functions:
      1. _output_logic: the chart's defaults, then the sheet's switch (state)
      2. _outputs_on_mode_sheet / _kick_sheet / _damp_sheet: every output that isn't the default
      3. _damp_duration_us: how long the driver may run the PWM on its own
      4. _damp_done_event: EV_DAMP_DONE, sent by Stop PWM and Damp Done
    """
    def _output_logic(self, now_ms, inputs):
        """Outputs are 0 / none unless the state says otherwise (chart note). armed is set by each state."""
        self.chg_stop_mode_ctrl = 0
        self.chg_hold_mode_ctrl = 0
        self.kicker_action = NO_KICKER_ACTION
        self.event = None

        # each sheet's states are numbered together, so a range finds the sheet
        if self.state <= CHARGE_MODE:
            self._outputs_on_mode_sheet()
        elif self.state <= TIMEOUT:
            self._outputs_on_kick_sheet(inputs)
        else:
            self._outputs_on_damp_sheet(now_ms, inputs)

    # ==================================================================== Mode sheet
    def _outputs_on_mode_sheet(self):
        """switch (state) on the Mode sheet. Each stops the damping PWM, which replaces the old Aborts."""
        if self.state == NOT_READY:
            # how the supervisor's stop reaches Charge and the kicker
            self.armed = 0
            self.chg_stop_mode_ctrl = 1
            self.kicker_action = STOP_PWM_ACTION
            self.mode = None

        elif self.state == IDLE_MODE:
            self.armed = 0
            self.chg_stop_mode_ctrl = 1
            self.kicker_action = STOP_PWM_ACTION
            self.mode = P.MODE_IDLE

        elif self.state == CHARGE_MODE:
            self.armed = 0
            self.kicker_action = STOP_PWM_ACTION
            self.mode = P.MODE_CHARGE

    # ==================================================================== Kick sheet
    def _outputs_on_kick_sheet(self, inputs):
        """switch (state) on the Kick sheet. armed is always written first."""
        if self.state == DE_ARM_KICK:
            # armed first, or the beam interrupt could assign in between
            self.armed = 0

            # new_kick_request is kept, so Kick Ready starts it
            self.kick_assigned = 0
            self.mode = P.MODE_AUTOKICK

        elif self.state == KICK_READY:
            self.armed = 0

        elif self.state == WAIT_FOR_SPACING:
            self.armed = 0

        elif self.state == ARM_KICK:
            # the beam may assign from now
            self.armed = 1

        elif self.state == WAIT_FOR_KICK:
            self.armed = 1

        elif self.state == KICK_CHARGE_HOLD:
            self.armed = 1

            # CHARGE must be low before a pulse
            self.chg_hold_mode_ctrl = 1

        elif self.state == KICK_WITH_PW_ASSIGNED:
            # armed through the fire, De-arm Kick drops it
            self.armed = 1
            self.chg_hold_mode_ctrl = 1
            self.kicker_action = (ACT_FIRE_PW, self.kick_PW)

            # voltages are sent in tenths of a volt
            HV_tenths = int(inputs.HV_voltage * 10)
            self.event = (P.EV_KICK_FIRED, self.kick_PW, HV_tenths, 0)

            # one AUTOKICK = one kick, an AUTOKICK this pass was only a renew
            self.new_kick_request = 0

        elif self.state == TIMEOUT:
            self.armed = 0

            # b = 1: it was armed, no ball came
            self.event = (P.EV_ARM_EXPIRED, self.kick_PW, 1, 0)

            # a late ball must not be kicked
            self.new_kick_request = 0

    # ==================================================================== Damp sheet
    def _outputs_on_damp_sheet(self, now_ms, inputs):
        """switch (state) on the Damp sheet. armed is always written first."""
        constants = self.constants

        # ---- starting a damp
        if self.state == DE_ARM_DAMP:
            # armed first, or the beam interrupt could assign in between
            self.armed = 0

            # every damp starts clean; new_damp_request is the DAMP that brought it here
            self.kick_assigned = 0
            self.new_kick_request = 0
            self.kick_armed = 0
            self.mode = P.MODE_DAMP

        elif self.state == DAMP_READY:
            self.armed = 0

        elif self.state == WAIT_FOR_SPACING_AND_HV:
            self.armed = 0

            # the damp is starting, so this DAMP isn't taken again as a renew
            self.new_damp_request = 0

        elif self.state == DAMP_CHARGE_HOLD:
            self.armed = 0

            # CHARGE must be low before a pulse
            self.chg_hold_mode_ctrl = 1

        elif self.state == INITIAL_KICK:
            self.armed = 0
            self.chg_hold_mode_ctrl = 1

            # throws the plunger out to meet the ball
            self.kicker_action = (ACT_FIRE_PW, self.damp_initial_kick_PW)

        elif self.state == WAIT_FOR_SETTLE:
            self.armed = 0
            self.chg_hold_mode_ctrl = 1

        elif self.state == START_DAMPING_PWM:
            # Code-only, not on the chart: start HV and time for the duty formula and EV_DAMP_DONE
            self._pwm_start_HV_voltage = inputs.HV_voltage
            self._pwm_start_time_ms = now_ms
            held_time_ms = 0

            # duty from the command, corrected for the bank voltage
            self.adjusted_duty, _ = damp_duty(constants, self.damp_duty_percent, self._pwm_start_HV_voltage,
                                              inputs.HV_voltage, held_time_ms)
            damp_duration_us = self._damp_duration_us()
            self.armed = 0
            self.chg_hold_mode_ctrl = 1
            self.kicker_action = (ACT_START_PWM, self.damp_freq, self.adjusted_duty, damp_duration_us)

            # the wait before the PWM must not use up the timeout
            self._damp_timer_start_ms = now_ms

        # ---- the damp loop
        elif self.state == WAIT:
            # a kick asked for stays armed through the loop
            self.armed = self.kick_armed

            # the PWM keeps running
            self.chg_hold_mode_ctrl = 1

        elif self.state == RENEW_DAMP:
            damp_duration_us = self._damp_duration_us()
            self.armed = self.kick_armed
            self.chg_hold_mode_ctrl = 1

            # no new Initial Kick, Renew Command already took the settings and restarted damp_timer
            self.kicker_action = (ACT_RENEW_PWM, damp_duration_us)
            self.new_damp_request = 0

        elif self.state == DAMP_ARM_KICK:
            # the beam may assign the kick from now
            self.armed = 1
            self.chg_hold_mode_ctrl = 1

            # latched until De-arm Damp, so it survives the duty updates and renews
            self.kick_armed = 1
            self.new_kick_request = 0

        elif self.state == HV_DUTY_ADJUSTMENT:
            held_time_ms = utime.ticks_diff(now_ms, self._pwm_start_time_ms)

            # the caps drain while damping, so the duty must rise
            self.adjusted_duty, _ = damp_duty(constants, self.damp_duty_percent, self._pwm_start_HV_voltage,
                                              inputs.HV_voltage, held_time_ms)
            self.armed = self.kick_armed
            self.chg_hold_mode_ctrl = 1

            # the driver uses it from the next 25 ms segment
            self.kicker_action = (ACT_SET_DUTY, self.adjusted_duty)
            self._hv_adjust_timer_start_ms = now_ms

        # ---- the kick: stop the PWM, then the Kick sheet fires it
        elif self.state == STOP_PWM:
            # the kick stays assigned
            self.armed = 1
            self.chg_hold_mode_ctrl = 1
            self.kicker_action = STOP_PWM_ACTION
            self.event = self._damp_done_event(now_ms, inputs)

            # the damp is committed to the kick, so AUTOKICK repeats are renews from here
            self.mode = P.MODE_AUTOKICK

        elif self.state == COIL_OFF_WAIT:
            self.armed = 1
            self.chg_hold_mode_ctrl = 1

        # ---- the damp ends
        elif self.state == DAMP_DONE:
            self.armed = 0
            self.kicker_action = STOP_PWM_ACTION
            self.event = self._damp_done_event(now_ms, inputs)

        elif self.state == ARM_EXPIRED:
            self.armed = 0

            # b = kick_armed: 1 = armed, no ball; 0 = asked, the damp ended inside the 100 ms
            self.event = (P.EV_ARM_EXPIRED, self.kick_PW, self.kick_armed, 0)

    # ==================================================================== used by two states each
    def _damp_duration_us(self):
        """How long the driver may run the PWM on its own (us). Start Damping PWM and Renew Damp."""
        extra_time_ms = PWM_EXTRA_SEGMENTS * self.constants.DAMP_SEGMENT_MS
        damp_duration_us = (self.damp_timeout_ms + extra_time_ms) * 1000
        return damp_duration_us

    def _damp_done_event(self, now_ms, inputs):
        """EV_DAMP_DONE: how long the PWM held, HV at its start and now. Stop PWM and Damp Done."""
        held_time_ms = utime.ticks_diff(now_ms, self._pwm_start_time_ms)

        # voltages are sent in tenths of a volt
        HV_start_tenths = int(self._pwm_start_HV_voltage * 10)
        HV_end_tenths = int(inputs.HV_voltage * 10)
        damp_done_event = (P.EV_DAMP_DONE, held_time_ms, HV_start_tenths, HV_end_tenths)
        return damp_done_event
# /* END ========================== */
